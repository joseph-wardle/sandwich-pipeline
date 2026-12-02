"""A Tractor job's status in a word or two, coloured alike on every page that lists jobs."""

from __future__ import annotations

from Qt import QtGui, QtWidgets

from pipe.core.render.app import theme
from pipe.core.tractor import ERROR, PAUSED, RENDERING, WAITING, Job

DONE = "Done"
COLORS = {
    ERROR: theme.DANGER_COLOR,
    PAUSED: theme.WARNING,
    RENDERING: theme.INFO,
    WAITING: theme.TEXT,
    DONE: theme.DIM_TEXT,
}
_TIPS = {
    ERROR: "Some of its tasks failed",
    PAUSED: "Paused: Tractor starts none of its tasks until it is resumed",
    RENDERING: "Rendering now",
    WAITING: "Waiting for a free machine",
    DONE: "Every task finished",
}


def words(job: Job) -> list[str]:
    """Its errors, if any, then where it is: 'Error', 'Rendering' for a job
    that failed some tasks and renders others."""
    found = [ERROR] if job.errors else []
    if job.is_paused:
        found.append(PAUSED)
    elif job.active:
        found.append(RENDERING)
    elif job.is_finished:
        found.append(DONE)
    else:
        found.append(WAITING)
    return found


def text(job: Job) -> str:
    return " · ".join(words(job))


def show(item: QtWidgets.QTreeWidgetItem, column: int, job: Job) -> None:
    """Write the job's status into `item`'s `column`, coloured by its first word."""
    found = words(job)
    item.setText(column, " · ".join(found))
    item.setForeground(column, QtGui.QBrush(QtGui.QColor(COLORS[found[0]])))
    item.setToolTip(column, ". ".join(_TIPS[word] for word in found) + ".")
