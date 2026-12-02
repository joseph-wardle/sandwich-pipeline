"""The Parameters tab's heading: the shot's name, its Render status and
unsaved mark, its render hip, and Houdini's notes about it."""

from __future__ import annotations

from collections.abc import Sequence

from Qt import QtCore, QtWidgets

from pipe.core.render.app import theme, widgets
from pipe.core.render.protocol import Note

_TITLE_INSET = 16


class ShotHeader(QtWidgets.QWidget):
    """`status_pill` sits beside the shot's name."""

    def __init__(self, status_pill: QtWidgets.QWidget) -> None:
        super().__init__()
        self._banners: list[widgets.Banner] = []
        self._heading = QtWidgets.QLabel()
        self._heading.setStyleSheet("QLabel { font-size: 20pt; font-weight: 700; }")
        self._unsaved = widgets.Chip("Unsaved changes", theme.WARNING)
        self._unsaved.setToolTip("Save (Ctrl+S) or Send keeps them in the render hip")
        self._unsaved.hide()
        self._hip_icon = widgets.icon_label("file", theme.DIM_TEXT, 14)
        self._hip = QtWidgets.QLabel()
        self._hip.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self._hip.setWordWrap(True)
        self._hip.setStyleSheet(f"QLabel {{ color: {theme.DIM_TEXT}; }}")
        self._notes = QtWidgets.QWidget()
        self._notes_layout = QtWidgets.QVBoxLayout(self._notes)
        self._notes_layout.setContentsMargins(_TITLE_INSET, 2, _TITLE_INSET, 2)
        self._notes_layout.setSpacing(6)
        # Off the window's edge, so the shot reads as a title over the panels.
        title_row = QtWidgets.QHBoxLayout()
        title_row.setContentsMargins(_TITLE_INSET, 10, _TITLE_INSET, 0)
        title_row.setSpacing(12)
        title_row.addWidget(self._heading)
        title_row.addWidget(status_pill, 0, QtCore.Qt.AlignVCenter)
        title_row.addWidget(self._unsaved, 0, QtCore.Qt.AlignVCenter)
        title_row.addStretch(1)
        hip_row = QtWidgets.QHBoxLayout()
        hip_row.setContentsMargins(_TITLE_INSET, 0, _TITLE_INSET, 6)
        hip_row.setSpacing(6)
        hip_row.addWidget(self._hip_icon, 0, QtCore.Qt.AlignTop)
        hip_row.addWidget(self._hip, 1)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addLayout(title_row)
        layout.addLayout(hip_row)
        layout.addWidget(self._notes)

    def set_title(self, text: str) -> None:
        self._heading.setText(text)

    def set_unsaved(self, unsaved: bool) -> None:
        self._unsaved.setVisible(unsaved)

    def set_hip(self, text: str) -> None:
        self._hip.setText(text)
        self._hip.setVisible(bool(text))
        self._hip_icon.setVisible(bool(text))

    def set_notes(self, notes: Sequence[Note]) -> None:
        """Show each of Houdini's notes as its own banner."""
        for banner in self._banners:
            # Out of the layout now; deleted once the event loop is free.
            banner.hide()
            banner.deleteLater()
        self._banners = []
        for note in notes:
            kind = widgets.INFO if note.changed else widgets.WARNING
            self._banners.append(widgets.Banner(note.text, kind))
            self._notes_layout.addWidget(self._banners[-1])
        self._notes.setVisible(bool(notes))
