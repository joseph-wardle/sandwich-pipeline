"""The pieces of a parm form: Houdini's parm kinds, the widgets that show
them, and a parm's value as the text in its field."""

from __future__ import annotations

from typing import Any

from Qt import QtCore, QtGui, QtWidgets

from pipe.core.render.app import icons, theme
from pipe.core.render.app.widgets import ChangeDot
from pipe.core.render.protocol import EXPRESSION, LANGUAGE

# Houdini's parm template and folder type names.
FOLDER = "Folder"
TOGGLE = "Toggle"
MENU = "Menu"
STRING = "String"
INT = "Int"
FLOAT = "Float"
LABEL = "Label"
SEPARATOR = "Separator"
TABS = ("Tabs", "RadioButtons")
COLLAPSIBLE = "Collapsible"
MULTIPARMS = ("MultiparmBlock", "ScrollingMultiparmBlock", "TabbedMultiparmBlock")
HSCRIPT = "Hscript"
# Multiparm children name their instance with this, e.g. `lpename_#`.
INSTANCE_TOKEN = "#"
_EXPRESSION_STYLE = f"QLineEdit {{ background-color: {theme.SUCCESS_FILL}; }}"


class PathEdit(QtWidgets.QLineEdit):
    """A prim path field. Prims dragged from the scene graph are added after
    the paths already in it, rather than into the middle of one."""

    # Qt names the parameter arg__1, which an override must match.
    def dropEvent(self, arg__1: QtGui.QDropEvent) -> None:  # noqa: N802 (Qt's name)
        event = arg__1
        dropped = event.mimeData().text().split()
        if not dropped:
            return
        present = self.text().split()
        self.setText(" ".join(present + [p for p in dropped if p not in present]))
        event.acceptProposedAction()
        self.setModified(True)
        self.editingFinished.emit()


class Section(QtWidgets.QWidget):
    """A collapsible folder: an arrow, an optional header toggle, and its parms."""

    expandedChanged = QtCore.Signal(bool)

    # The header, which a right-click on reverts the section.
    bar: QtWidgets.QFrame
    _arrow: QtWidgets.QToolButton
    _header: QtWidgets.QHBoxLayout
    _body: QtWidgets.QWidget | None
    _dot: ChangeDot

    def __init__(self, title: str, expanded: bool) -> None:
        super().__init__()
        self._body = None
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.setSpacing(0)

        self.bar = bar = QtWidgets.QFrame()
        bar.setObjectName("sectionBar")
        bar.setStyleSheet(
            f"#sectionBar {{ background-color: {theme.RAISED}; border: 1px solid {theme.BORDER};"
            " border-radius: 6px; }"
        )
        self._header = QtWidgets.QHBoxLayout(bar)
        self._header.setContentsMargins(4, 2, 4, 2)
        self._arrow = QtWidgets.QToolButton()
        self._arrow.setText(title)
        self._arrow.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        self._arrow.setAutoRaise(True)
        self._arrow.setCheckable(True)
        self._arrow.setChecked(expanded)
        self._arrow.setStyleSheet(
            "QToolButton { font-weight: 600; border: none; background: transparent;"
            " padding: 3px 4px; }"
        )
        self._arrow.setCursor(QtCore.Qt.PointingHandCursor)
        self._arrow.toggled.connect(self._expand)
        self._dot = ChangeDot()
        self._header.addWidget(self._dot)
        self._header.addWidget(self._arrow)
        self._header.addStretch(1)
        layout.addWidget(bar)
        self._set_arrow(expanded)

    def add_toggle(self) -> QtWidgets.QCheckBox:
        box = QtWidgets.QCheckBox()
        # After the dot, before the title.
        self._header.insertWidget(1, box)
        return box

    def set_changed(self, changed: bool) -> None:
        self._dot.set_changed(changed)

    def set_body(self, body: QtWidgets.QWidget) -> None:
        self._body = body
        body.setContentsMargins(16, 0, 0, 0)
        self.layout().addWidget(body)
        body.setVisible(self._arrow.isChecked())

    def _expand(self, expanded: bool) -> None:
        self._set_arrow(expanded)
        if self._body is not None:
            self._body.setVisible(expanded)
        self.expandedChanged.emit(expanded)

    def _set_arrow(self, expanded: bool) -> None:
        self._arrow.setIcon(
            icons.get("chevron-down" if expanded else "chevron-right", theme.DIM_TEXT)
        )


def shown(value: Any) -> str:
    if isinstance(value, dict):
        return str(value[EXPRESSION])
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, float):
        return f"{value:.10g}"
    return str(value)


def parsed(text: str, kind: str, old: Any) -> Any:
    """`text` as the parm's value: a number, else an HScript expression."""
    if kind == STRING:
        return text
    text = text.strip()
    if not text:
        return old
    try:
        number = float(text)
    except ValueError:
        return {EXPRESSION: text, LANGUAGE: HSCRIPT}
    return int(round(number)) if kind == INT else number


def show_expression(
    edit: QtWidgets.QLineEdit, value: Any, result: Any, tooltip: str
) -> None:
    """Green for an expression, which a Python one makes read-only."""
    is_expression = isinstance(value, dict)
    is_python = is_expression and value[LANGUAGE] != HSCRIPT
    edit.setStyleSheet(_EXPRESSION_STYLE if is_expression else "")
    edit.setReadOnly(is_python)
    if is_python:
        edit.setToolTip("A Python expression drives this. Change it in Houdini.")
    elif is_expression:
        edit.setToolTip(
            f"{shown(value)} = {shown(result)}\nType a value to replace the expression."
        )
    else:
        edit.setToolTip(tooltip)
