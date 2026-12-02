"""The Farm Doctor's Activity tab: every retry, from the doctor's journal."""

from __future__ import annotations

import time

from Qt import QtGui, QtWidgets

from pipe.core.farm_doctor.records import RETRIED, JournalEntry, Paths
from pipe.core.render.app import theme, widgets
from pipe.core.render.app.doctor import words

_RESULT, _STEERED = 2, 7


class ActivityPane(QtWidgets.QWidget):
    def __init__(self, paths: Paths, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._table = widgets.table(
            ["When", "By", "Result", "Job", "Task", "Artist", "Problem", "Steered to"]
        )
        hint = QtWidgets.QLabel("Every retry, newest first.")
        hint.setToolTip(f"From the Farm Doctor's journal, {paths.journal}")
        hint.setEnabled(False)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(self._table, 1)
        layout.addWidget(hint)

    def show_journal(self, journal: list[JournalEntry]) -> None:
        self._table.clear()
        for entry in reversed(journal):
            self._table.addTopLevelItem(_row(entry))
        widgets.fit_columns(self._table)


def _row(entry: JournalEntry) -> QtWidgets.QTreeWidgetItem:
    steered = [s.after for s in entry.services]
    result = entry.result
    item = widgets.SortableItem(
        [
            time.strftime("%b %d %H:%M", time.localtime(entry.when)),
            words.who(entry.by),
            words.result_words(result),
            f"{entry.jid}  {entry.job}",
            entry.task,
            entry.owner,
            words.journal_cause(entry.cause),
            words.kept_off(" ".join(steered)),
        ]
    )
    item.setData(0, widgets.SORT_ROLE, entry.when)
    if result == RETRIED:
        color = theme.SUCCESS
    elif result.startswith("failed"):
        color = theme.DANGER_COLOR
    else:
        color = theme.DIM_TEXT
    item.setForeground(_RESULT, QtGui.QBrush(QtGui.QColor(color)))
    item.setToolTip(_RESULT, result)
    if steered:
        item.setToolTip(_STEERED, "; ".join(steered))
    return item
