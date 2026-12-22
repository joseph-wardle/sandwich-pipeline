from __future__ import annotations

import logging
import re
import typing
from collections.abc import Mapping, Sequence
from typing import Any, cast
from random import randint

from Qt import QtCore, QtGui, QtWidgets
from pipe.core.util.paths import get_repo_root

"""Adapted/updated from 2024 (Accomplice) / 2022 (Cenote) pipelines"""

log = logging.getLogger(__name__)

ItemSource = Sequence[str] | Mapping[str, Sequence[str]]


def set_tab_available(
    tabs: QtWidgets.QTabWidget,
    index: int,
    *,
    available: bool,
    tooltip: str,
    reason: str,
) -> None:
    """Enable or disable a tab, and say why in its tooltip when it is disabled."""
    tabs.setTabEnabled(index, available)
    tabs.tabBar().setTabToolTip(index, tooltip if available else reason)


class ButtonPair:
    buttons: QtWidgets.QDialogButtonBox

    def _init_buttons(
        self,
        has_cancel_button: bool,
        ok_name: str = "OK",
        cancel_name: str = "Cancel",
    ) -> None:
        button_list = QtWidgets.QDialogButtonBox.StandardButtons(
            QtWidgets.QDialogButtonBox.Ok
        )
        if has_cancel_button:
            button_list |= QtWidgets.QDialogButtonBox.Cancel
        self.buttons = QtWidgets.QDialogButtonBox(button_list)

        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setText(ok_name)

        if has_cancel_button:
            self.buttons.button(QtWidgets.QDialogButtonBox.Cancel).setText(cancel_name)


class DialogButtons(ButtonPair):
    # stubs for attributes that will be on class this is inherited by
    buttons: QtWidgets.QDialogButtonBox
    accept: typing.Callable[..., None]
    reject: typing.Callable[..., None]

    def _init_buttons(
        self, has_cancel_button: bool, *args: object
    ) -> None:  # ty:ignore[incompatible-method-override]
        super_init_buttons = cast(Any, super(DialogButtons, self)._init_buttons)
        super_init_buttons(has_cancel_button, *args)

        self.buttons.accepted.connect(self.accept)
        if has_cancel_button:
            self.buttons.rejected.connect(self.reject)


_COLUMN = 0
_VALUE_ROLE = QtCore.Qt.UserRole
_FILTER_ROLE = QtCore.Qt.UserRole + 1

_MATCH_EVERYTHING = re.compile("")


def _is_group(item: QtWidgets.QTreeWidgetItem) -> bool:
    return item.data(_COLUMN, _VALUE_ROLE) is None


def _leaf_item(text: str) -> QtWidgets.QTreeWidgetItem:
    item = QtWidgets.QTreeWidgetItem([text])
    item.setData(_COLUMN, _VALUE_ROLE, text)
    item.setData(_COLUMN, _FILTER_ROLE, text)
    return item


def _group_item(label: str, items: Sequence[str]) -> QtWidgets.QTreeWidgetItem:
    group = QtWidgets.QTreeWidgetItem([f"{label}  ({len(items)})"])
    group.setData(_COLUMN, _FILTER_ROLE, label)
    font = group.font(_COLUMN)
    font.setBold(True)
    group.setFont(_COLUMN, font)
    for text in items:
        group.addChild(_leaf_item(text))
    return group


def _first_visible_row(
    tree: QtWidgets.QTreeWidget,
) -> QtWidgets.QTreeWidgetItem | None:
    for index in range(tree.topLevelItemCount()):
        top = tree.topLevelItem(index)
        if not top.isHidden():
            return top
    return None


def _apply_filter(
    row: QtWidgets.QTreeWidgetItem, pattern: typing.Pattern[str]
) -> QtWidgets.QTreeWidgetItem | None:
    """Hide the rows that do not match; return the first leaf that survives."""
    matched = bool(pattern.match(str(row.data(_COLUMN, _FILTER_ROLE)).lower()))

    if not _is_group(row):
        row.setHidden(not matched)
        return row if matched else None

    first: QtWidgets.QTreeWidgetItem | None = None
    for index in range(row.childCount()):
        hit = _apply_filter(row.child(index), _MATCH_EVERYTHING if matched else pattern)
        if first is None:
            first = hit
    row.setHidden(first is None)
    return first


class _ListNavigationEventFilter(QtCore.QObject):
    """Keyboard glue between the filter field and the item tree."""

    def __init__(
        self,
        parent: QtCore.QObject,
        list_widget: QtWidgets.QTreeWidget,
        accept: typing.Callable[..., None],
        get_selected_item: typing.Callable[[], str | None],
    ) -> None:
        super().__init__(parent)
        self._list_widget = list_widget
        self._accept = accept
        self._get_selected_item = get_selected_item

    def eventFilter(self, watched: QtCore.QObject, event: QtCore.QEvent) -> bool:
        if event.type() == QtCore.QEvent.KeyPress:
            key_event = cast(QtGui.QKeyEvent, event)

            if (
                key_event.key() == QtCore.Qt.Key_Down
                and watched is not self._list_widget
            ):
                self._list_widget.setFocus()
                first = _first_visible_row(self._list_widget)
                # Qt parks an unselected current item on the first row, so
                # forwarding the keypress there would skip straight past it.
                if not self._list_widget.selectedItems() and first is not None:
                    self._list_widget.setCurrentItem(first)
                else:
                    QtWidgets.QApplication.sendEvent(self._list_widget, event)
                return True

            if key_event.key() in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter):
                current = self._list_widget.currentItem()
                if current is not None and _is_group(current):
                    current.setExpanded(not current.isExpanded())
                    return True
                if self._get_selected_item() is not None:
                    self._accept()
                    return True

        return super().eventFilter(watched, event)


class DialogFilteredList:
    """A filter field over a list of rows, optionally bucketed into groups."""

    # `QDialog.accept`, on the dialog this mixin is mixed into.
    accept: typing.Callable[[], None]

    filtered_list: QtWidgets.QVBoxLayout
    _filter_field: QtWidgets.QLineEdit
    _list_label: QtWidgets.QLabel
    _list_widget: QtWidgets.QTreeWidget
    # Groups the artist had opened before they started typing, restored when
    # they clear the filter. `None` while no filter is active.
    _expanded_before_filter: set[int] | None

    def _init_filtered_list(
        self,
        items: ItemSource,
        list_label: str | None = None,
        include_filter_field: bool | None = True,
    ) -> None:
        self.filtered_list = QtWidgets.QVBoxLayout()
        self._expanded_before_filter = None

        if list_label is not None:
            assert isinstance(list_label, str)
            self._list_label = QtWidgets.QLabel(list_label)
            self.filtered_list.addWidget(self._list_label)

        # Built before the tree so it leads the tab order and takes focus when
        # the dialog opens: an artist can start typing without clicking first.
        if include_filter_field:
            self._filter_field = QtWidgets.QLineEdit()
            self._filter_field.setPlaceholderText("Type here to filter...")
            self.filtered_list.addWidget(self._filter_field)

        self._list_widget = QtWidgets.QTreeWidget()
        self._list_widget.setHeaderHidden(True)
        self._list_widget.setUniformRowHeights(True)
        self._list_widget.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self._populate_items(items)
        self._list_widget.itemDoubleClicked.connect(self._on_item_activated)
        self.filtered_list.addWidget(self._list_widget)

        if include_filter_field:
            self._filter_field.textChanged.connect(self._filter_items)
            self._filter_event_filter = _ListNavigationEventFilter(
                self._filter_field,
                self._list_widget,
                self._accept_selection,
                self.get_selected_item,
            )
            self._filter_field.installEventFilter(self._filter_event_filter)
            self._list_widget.installEventFilter(self._filter_event_filter)

    def _populate_items(self, items: ItemSource) -> None:
        """Fill the tree. Groups start collapsed; a flat sequence has none."""
        self._list_widget.clear()
        if isinstance(items, Mapping):
            groups = cast("Mapping[str, Sequence[str]]", items)
            for label, group_items in groups.items():
                # A header with nothing under it is not a group; rendering it
                # would also make it vanish the moment the artist starts typing.
                if group_items:
                    self._list_widget.addTopLevelItem(_group_item(label, group_items))
            return
        for text in items:
            self._list_widget.addTopLevelItem(_leaf_item(text))

    def _accept_selection(self) -> None:
        """Accept the picked row."""
        self.accept()

    def _on_item_activated(self, item: QtWidgets.QTreeWidgetItem) -> None:
        if _is_group(item):
            item.setExpanded(not item.isExpanded())
            return
        self._accept_selection()

    def _filter_items(self) -> None:
        filter_text = self._filter_field.text().lower()
        tokens = re.findall(r"\d+|[^\d\s]+", filter_text)
        pattern = re.compile(
            ".*".join(["", *(re.escape(token) for token in tokens), ""])
        )
        filtering = bool(filter_text.strip())
        tree = self._list_widget

        if filtering and self._expanded_before_filter is None:
            self._expanded_before_filter = {
                index
                for index in range(tree.topLevelItemCount())
                if tree.topLevelItem(index).isExpanded()
            }
        restore = self._expanded_before_filter or set()

        first_match: QtWidgets.QTreeWidgetItem | None = None
        for index in range(tree.topLevelItemCount()):
            top = tree.topLevelItem(index)
            match = _apply_filter(top, pattern)
            # A match inside a collapsed group is invisible, so open the group
            # while the artist types and hand their own layout back after.
            top.setExpanded(match is not None if filtering else index in restore)
            if first_match is None:
                first_match = match

        if not filtering:
            self._expanded_before_filter = None

        # Selecting a row the artist cannot see would arm the accept button
        # against an invisible pick, so only follow a match that is on screen.
        parent = first_match.parent() if first_match is not None else None
        if first_match is not None and (parent is None or parent.isExpanded()):
            tree.setCurrentItem(first_match)
        else:
            tree.clearSelection()

    def get_selected_item(self) -> str | None:
        """The selected row's value, or `None` when a group header is selected."""
        selected_items = self._list_widget.selectedItems()
        if not selected_items:
            return None
        return cast("str | None", selected_items[0].data(_COLUMN, _VALUE_ROLE))


FLASHBANG_DIR = get_repo_root() / "resources/flashbang"


class MessageDialog(QtWidgets.QDialog, DialogButtons):
    def __init__(
        self,
        parent: QtWidgets.QWidget | None,
        message: str,
        title: str = "Message",
        /,
        has_cancel_button: bool = False,
        include_flashbang: bool = False,
    ) -> None:
        super(MessageDialog, self).__init__(parent)
        self._init_buttons(has_cancel_button)

        self.setParent(parent)
        self.setWindowTitle(title)
        self.setWindowFlags(self.windowFlags() | QtCore.Qt.WindowStaysOnTopHint)

        layout = QtWidgets.QVBoxLayout(self)

        label = QtWidgets.QLabel(message)
        layout.addWidget(label)

        layout.addWidget(self.buttons)

        if include_flashbang and FLASHBANG_DIR.exists():
            # Check the folder for a list of all the images there
            images = [im for im in FLASHBANG_DIR.iterdir() if im.is_file()]

            # Pick a random image from the folder
            image = images[randint(0, len(images) - 1)]

            # Add the image to the window
            image_label = QtWidgets.QLabel()
            pixmap = QtGui.QPixmap(image.__str__())
            image_label.setPixmap(pixmap)
            # From chat: scale image to fit
            image_label.setScaledContents(True)
            image_label.setFixedSize(2000, 1500)
            layout.addWidget(image_label)

        self.setLayout(layout)


class MessageDialogCustomButtons(QtWidgets.QDialog, DialogButtons):
    def __init__(
        self,
        parent: QtWidgets.QWidget | None,
        message: str,
        title: str = "Message",
        /,
        has_cancel_button: bool = False,
        ok_name: str = "",
        cancel_name: str = "",
    ) -> None:
        super(MessageDialogCustomButtons, self).__init__(parent)
        self._init_buttons(has_cancel_button, ok_name, cancel_name)

        self.setParent(parent)
        self.setWindowTitle(title)
        self.setWindowFlags(self.windowFlags() | QtCore.Qt.WindowStaysOnTopHint)

        layout = QtWidgets.QVBoxLayout(self)

        label = QtWidgets.QLabel(message)
        layout.addWidget(label)

        layout.addWidget(self.buttons)

        self.setLayout(layout)


class FilteredListDialog(QtWidgets.QDialog, DialogButtons, DialogFilteredList):
    filter_field: QtWidgets.QLineEdit
    list_label: QtWidgets.QLabel
    list_widget: QtWidgets.QTreeWidget
    _layout: QtWidgets.QBoxLayout
    # True once the artist pressed New… instead of picking a row.
    wants_new: bool = False

    def __init__(
        self,
        parent: QtWidgets.QWidget | None,
        items: ItemSource,
        title: str = "Filtered List",
        list_label: str | None = None,
        include_filter_field: bool | None = True,
        accept_button_name: str = "OK",
        reject_button_name: str = "Cancel",
    ) -> None:
        super(FilteredListDialog, self).__init__(parent)

        self._init_buttons(True, accept_button_name, reject_button_name)
        self._init_filtered_list(items, list_label, include_filter_field)

        self.setParent(parent)
        self.setWindowTitle(title)
        self.setWindowFlags(self.windowFlags() | QtCore.Qt.WindowStaysOnTopHint)

        self.resize(500, 600)

        self._layout = QtWidgets.QVBoxLayout(self)
        self._layout.addLayout(self.filtered_list)
        self._layout.addWidget(self.buttons)

        self._list_widget.itemSelectionChanged.connect(self._refresh_accept)
        self._list_widget.itemSelectionChanged.connect(self._on_item_selected)
        # Nothing is picked yet. `_refresh_accept` is deliberately not called
        # here: a subclass's `_can_accept` may read widgets its own `__init__`
        # has not built yet, so subclasses refresh once they are ready.
        self._set_accept_enabled(False)

        if include_filter_field:
            self._filter_field.setFocus()

    def add_new_button(self) -> None:
        """Offer New…, which accepts the dialog with `wants_new` set."""
        button = self.buttons.addButton("New…", QtWidgets.QDialogButtonBox.ActionRole)
        button.clicked.connect(self._accept_new)

    def _accept_new(self) -> None:
        self.wants_new = True
        self.accept()

    def _can_accept(self) -> bool:
        """Whether the accept button should be live."""
        return self.get_selected_item() is not None

    def _refresh_accept(self) -> None:
        self._set_accept_enabled(self._can_accept())

    def _set_accept_enabled(self, enabled: bool) -> None:
        button = self.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        if button is not None:
            button.setEnabled(enabled)

    def _on_item_selected(self):
        """Called when the selection changes in the list widget. Override based on need"""
        return


# class DialogFactory:
#     main_window: Type["QtWidgets.QWidget"]

#     def __init__(self, main_window: Type["QtWidgets.QWidget"]):
#         self.main_window = main_window

#     def message(
#         self,
#         msg: str = " ",
#         details: str | None = None,
#         title: str | None = "Message",
#     ) -> None:
#         """Reports a message"""
#         log.info(msg)

#         msgBox = QtWidgets.QMessageBox()
#         msgBox.setText(msgBox.tr(msg))
#         if title == "Warning":
#             msgBox.setIcon(QtWidgets.QMessageBox.Warning)
#         elif title == "Error":
#             msgBox.setIcon(QtWidgets.QMessageBox.Critical)
#         else:
#             msgBox.setIcon(QtWidgets.QMessageBox.Information)
#         msgBox.setWindowTitle(title)
#         msgBox.addButton(QtWidgets.QMessageBox.Ok)

#         if details is not None:
#             msgBox.setDetailedText(str(details))

#         msgBox.exec_()

#     def error(
#         self, errMsg: str, details: str | None = None, title: str | None = "Error"
#     ) -> None:
#         """Reports a critical error"""
#         self.message(errMsg, details=details, title=title)

#     def warning(
#         self,
#         warnMsg: str,
#         details: str | None = None,
#         title: str | None = "Warning",
#     ) -> None:
#         """Reports a non-critical warning"""
#         self.message(warnMsg, details=details, title=title)

#     def info(self, infoMsg: str, title: str | None = "Info") -> None:
#         """Reports an informational message"""
#         self.message(msg=infoMsg, title=title)

#     def yes_or_no(
#         self,
#         question: str,
#         details: str | None = None,
#         title: str | None = "Question",
#     ) -> bool:
#         """Asks a question that can be resolved with a yes or no
#         returns True if yes, otherwise False"""
#         msgBox = QtWidgets.QMessageBox()
#         msgBox.setText(msgBox.tr(question))
#         msgBox.setWindowTitle(title)
#         if title == "Question":
#             msgBox.setIcon(QtWidgets.QMessageBox.Question)
#         else:
#             msgBox.setIcon(QtWidgets.QMessageBox.Warning)
#         noButton = msgBox.addButton(QtWidgets.QMessageBox.No)
#         yesButton = msgBox.addButton(QtWidgets.QMessageBox.Yes)

#         if details is not None:
#             msgBox.setDetailedText(details)

#         msgBox.exec_()

#         if msgBox.clickedButton() == yesButton:
#             return True
#         elif msgBox.clickedButton() == noButton:
#             return False

#     def input(
#         self, label: str, title: str | None = "Input", text: str | None = None
#     ) -> str | None:
#         """
#         Allows the user to respond with a text input
#         If the okay button is pressed it returns the inputed text, otherwise None
#         """
#         dialog = QtWidgets.QInputDialog()
#         text = dialog.getText(None, title, label, text=text)

#         if text[1]:
#             return text[0]
#         else:
#             return None

#     def choose_file(
#         self,
#         dir: str = str(get_src_path()),
#         filter: str = "All Files (*)",
#         caption=None,
#         parent=None,
#     ) -> Path:
#         """
#         Allows the user to select a file location
#         """
#         if parent is None:
#             parent = self.main_window

#         fileName, _ = QtWidgets.QFileDialog.getOpenFileName(
#             parent, caption, dir, filter
#         )
#         return Path(fileName).resolve()

#     def


# class HoudiniInput(QtWidgets.QDialog):
#     '''
#     submitted is a class variable that must be instantiated outside of __init__
#     in order for the Signal to be created correctly.
#     Have to use this instead of input in houdini to avoid black text on black bar
#     '''
#     submitted = QtCore.Signal(list)

#     def __init__(self, parent=None, title="Enter info", info="", width=350, height=75):
#         super(HoudiniInput, self).__init__(parent)

#         self.info = info
#         if parent:
#             self.parent = parent
#         self.setWindowTitle(title)
#         self.setObjectName('HoudiniInput')
#         self.resize(width, height)
#         self.initializeVBox()
#         self.setLayout(self.vbox)
#         self.show()

#     def initializeVBox(self):
#         self.vbox = QtWidgets.QVBoxLayout()
#         # QApplication.setActiveWindow()
#         self.initializeInfoText()
#         self.initializeTextBar()
#         self.initializeSubmitButton()

#     def initializeInfoText(self):
#         info_text = QtWidgets.QLabel()
#         info_text.setText(self.info)
#         self.vbox.addWidget(info_text)

#     def initializeTextBar(self):
#         hbox = QtWidgets.QHBoxLayout()
#         self.text_input = QtWidgets.QLineEdit()
#         self.text_input.setStyleSheet(
#             "color: white; selection-color: black; selection-background-color: white;")
#         self.text_input.textEdited.connect(self.textEdited)
#         self.text_input.setFocus()
#         hbox.addWidget(self.text_input)
#         self.vbox.addLayout(hbox)

#     def initializeSubmitButton(self):
#         # Create the button widget
#         self.button = QtWidgets.QPushButton("Confirm")
#         self.button.setDefault(True)
#         self.button.setSizePolicy(
#             QtWidgets.QSizePolicy.MinimumExpanding, QtWidgets.QSizePolicy.Minimum)
#         self.button.clicked.connect(self.submit)
#         self.button.setEnabled(False)
#         self.vbox.addWidget(self.button)

#     def textEdited(self, newText):
#         if len(newText) > 0:
#             self.button.setEnabled(True)
#             self.button.setDefault(True)
#         else:
#             self.button.setEnabled(False)

#         self.values = newText

#     def setButtonIcon(self, frame):
#         '''Get the current state of the loading indicator gif as an icon'''
#         icon = QtGui.QIcon(self.movie.currentPixmap())
#         self.button.setIcon(icon)

#     def submit(self):
#         '''
#             Send the selected values to a function set up in the calling class and
#             close the window. Use connect() on submitted to set up the receiving func.
#         '''
#         print('comment input: ' + self.values + '\n')
#         self.button.setText("Loading...")
#         icon_path = str(get_src_path() / "lib/icon/loading.gif")
#         self.movie = QtGui.QMovie(icon_path)
#         self.movie.frameChanged.connect(self.setButtonIcon)
#         if not self.movie.loopCount() == -1:
#             self.movie.finished().connect(self.movie.start())
#         self.movie.start()
#         self.button.setEnabled(False)
#         self.submitted.emit(self.values)
#         self.close()


class VersionWindow(QtWidgets.QMainWindow):
    """
    I don't think this was ever used.
    """

    def __init__(self, parent):  # =hou.qt.mainWindow()):
        super(VersionWindow, self).__init__(parent)
        # you're going to have to set the parent explicitly when you call this function
        # because importing hou raises an error when this runs in maya

        # Function to build the UI
        # Create main widget
        main_widget = QtWidgets.QWidget(self)
        self.setCentralWidget(main_widget)

        # Initialize the layout
        global_layout = QtWidgets.QVBoxLayout()
        layout = QtWidgets.QFormLayout()
        main_widget.setLayout(global_layout)

        # Create Controls - Display Current Version
        self.current_version_label = QtWidgets.QLabel()
        self.current_version_label.setMinimumWidth(300)
        # Create Controls - Display Library Path
        self.current_path_label = QtWidgets.QLabel()
        # Create Controls - Display Divider
        line = QtWidgets.QFrame()
        line.setFrameStyle(QtWidgets.QFrame.HLine | QtWidgets.QFrame.Sunken)
        # Create Controls - Major version int editor
        self.major_version = QtWidgets.QSpinBox()
        # Create Controls - Minor version int editor
        self.minor_version = QtWidgets.QSpinBox()
        # Create Controls - custom spin box that supports a zero padded syntax for integers (001 instead of 1)
        self.revision_version = PaddedSpinBox()
        # Create Controls - Create New Version button
        self.set_version = QtWidgets.QPushButton("Create New Version")

        # Add controls to layout and set label
        layout.addRow("Current Version:", self.current_version_label)
        layout.addRow("Library Path:", self.current_path_label)
        layout.addRow(line)
        layout.addRow("Major Version:", self.major_version)
        layout.addRow("Minor Version:", self.minor_version)
        layout.addRow("Revision Version:", self.revision_version)

        # Global layout setting
        global_layout.addLayout(layout)
        global_layout.addWidget(self.set_version)


# PySide2 UI - custom QSpinBox that supports a zero padded syntax
# Subclass PySide2.QtWidgets.QSpinBox
class PaddedSpinBox(QtWidgets.QSpinBox):
    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super(PaddedSpinBox, self).__init__(parent)

    # Custom format of the actual value returned from the text.
    # Matched with `re`, not QRegExp: Qt.py maps QRegExp onto Qt6's
    # QRegularExpression, which has neither exactMatch() nor cap().
    def valueFromText(self, text: str) -> int:
        match = re.fullmatch(r"(\d+)(\s*[xX]\s*\d+)?", text)
        return int(match.group(1)) if match else 0

    # Custom format of the text displayed from the value
    def textFromValue(self, val: int) -> str:
        return str(val).zfill(3)


# def large_input(label, title='Input', text=None):
#     '''
#     Allows the user to respond with a larger text input
#     If the okay button is pressed it returns the inputed text, otherwise None
#     '''

#     dialog = QtWidgets.QTextEdit()
#     # dialog.setCancelButtonText("Skip")toPlainText
#     text = dialog.toPlainText(None, title, label, text=text)

#     if text[1]:
#         return text[0]
#     else:
#         return None


class CheckboxSelect(QtWidgets.QDialog):
    submitted = QtCore.Signal(list)

    def __init__(
        self,
        text: str,
        options: list[str],
        title: str = "",
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        """Creates check box options based on the given list of strings"""
        """returns a list of booleans, each one correstponding to its respective option"""
        super(CheckboxSelect, self).__init__(parent=parent)

        # window = QtWidgets.QDialog(parent=parent)
        # self.setWindowTitle(title)

        self._layout = QtWidgets.QVBoxLayout()

        label = QtWidgets.QLabel()
        label.setText(text)
        self._layout.addWidget(label)

        self.boxes = []

        for option in options:
            print(option)
            newBox = QtWidgets.QCheckBox()
            newBox.setText(option)
            newBox.setChecked(True)
            self.boxes.append(newBox)
            self._layout.addWidget(newBox)

        self.initializeSubmitButton()

        self.setLayout(self._layout)
        self.show()

    def initializeSubmitButton(self) -> None:
        self.button = QtWidgets.QPushButton("Accept")
        self.button.setSizePolicy(
            QtWidgets.QSizePolicy.MinimumExpanding, QtWidgets.QSizePolicy.Minimum
        )
        self.button.clicked.connect(self.submit)
        self._layout.addWidget(self.button)

    def submit(self) -> None:
        values = []
        for box in self.boxes:
            values.append(box.isChecked())
        self.submitted.emit(values)
        self.close()


# class ShotSelectDialog(QtWidgets.QDialog):
#     """A dialog that allows the user to select a shot. The selected shot can be
#     accessed with the selectedShot() method"""

#     def __init__(self):
#         super(ShotSelectDialog, self).__init__()

#         self.env = env()
#         self.baseDir = os.path.abspath(os.path.join(self.env.project_dir, os.pardir, "Editing", "Animation"))

#         self.sequences = self.gettyping.Sequences()
#         self.shots = []

#         self.setupUI()

#     def setupUI(self):
#         self.setWindowTitle("Choose a shot")
#         self.setWindowFlags(QtCore.Qt.WindowStaysOnTopHint)
#         self.setFixedSize(325, 200)

#         self.setLayout(QtWidgets.QVBoxLayout())
#         self.mainLayout = self.layout()

#         self.searchBar = QtWidgets.QLineEdit()
#         self.searchBar.setPlaceholderText("Search")
#         self.searchBar.textChanged.connect(self.search)
#         self.mainLayout.addWidget(self.searchBar)

#         # LISTS
#         self.listLayout = QtWidgets.QHBoxLayout()
#         self.mainLayout.addLayout(self.listLayout)

#         self.sequenceLayout = QtWidgets.QVBoxLayout()
#         self.listLayout.addLayout(self.sequenceLayout)

#         self.sequenceLabel = QtWidgets.QLabel("typing.Sequences")
#         self.sequenceLabel.setAlignment(QtCore.Qt.AlignCenter)
#         self.sequenceLayout.addWidget(self.sequenceLabel)

#         self.sequenceListWidget = QtWidgets.QListWidget()
#         self.sequenceListWidget.setFixedWidth(150)
#         self.sequenceListWidget.addItems(self.sequences)
#         self.sequenceLayout.addWidget(self.sequenceListWidget)

#         self.shotLayout = QtWidgets.QVBoxLayout()
#         self.listLayout.addLayout(self.shotLayout)

#         self.shotLabel = QtWidgets.QLabel("Shots")
#         self.shotLabel.setAlignment(QtCore.Qt.AlignCenter)
#         self.shotLayout.addWidget(self.shotLabel)

#         self.shotListWidget = QtWidgets.QListWidget()
#         self.shotListWidget.setFixedWidth(150)
#         self.shotListWidget.addItems(self.shots)
#         self.shotLayout.addWidget(self.shotListWidget)

#         self.sequenceListWidget.itemClicked.connect(self.updateUI)

#         # BUTTONS
#         self.buttonLayout = QtWidgets.QHBoxLayout()
#         self.mainLayout.addLayout(self.buttonLayout)

#         self.exportButton = QtWidgets.QPushButton("OK")
#         self.exportButton.clicked.connect(self.close)
#         self.exportButton.clicked.connect(self.accept)
#         self.buttonLayout.addWidget(self.exportButton)

#         self.cancelButton = QtWidgets.QPushButton("Cancel")
#         self.buttonLayout.addWidget(self.cancelButton)

#         self.cancelButton.clicked.connect(self.close)
#         self.cancelButton.clicked.connect(self.reject)

#     def updateUI(self):
#         self.shotListWidget.clear()
#         self.shotListWidget.addItems(self.getShots())

#     def search(self):
#         search = self.searchBar.text()
#         self.sequenceListWidget.clear()
#         self.shotListWidget.clear()
#         if search == "":
#             self.sequenceListWidget.addItems(self.sequences)
#             self.shotListWidget.addItems(self.shots)
#         else:
#             self.sequenceListWidget.addItems([s for s in self.sequences if search in s])
#             self.shotListWidget.addItems([s for s in self.getAllShots() if search in s])

#     def gettyping.Sequences(self):
#         """Returns an alphabetically sorted list of sequences in the project.
#         @return: list of sequences"""

#         sequences = [d for d in os.listdir(self.baseDir) if d.startswith(("SEQ"))]
#         sequences.sort()
#         return sequences

#     def getShots(self):
#         """Returns a list of shots in the current sequence. Returns an empty list if no sequence is selected.
#         @return: list of shots"""

#         if self.sequenceListWidget.currentItem() is None:
#             return []

#         currenttyping.Sequence = self.sequenceListWidget.currentItem().text()[-1]
#         # shots = os.listdir(os.path.join(self.baseDir, currenttyping.Sequence))
#         shots = os.listdir(self.env.get_shot_dir())
#         shots = [shot for shot in shots if shot.startswith(currenttyping.Sequence)]
#         shots.sort()
#         return shots

#     def getAllShots(self):
#         shots = os.listdir(self.env.get_shot_dir())
#         shots.sort()
#         return shots

#     def selectedShot(self):
#         """Returns the currently selected shot, or None if no shot is selected."""

#         if self.shotListWidget.currentItem() is None:
#             return None

#         currentShot = self.shotListWidget.currentItem().text()
#         return currentShot
