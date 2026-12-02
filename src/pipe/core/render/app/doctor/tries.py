"""Failed tries as rows, and the Tractor log of the one chosen, for the Farm
Doctor's side panes.

Choosing a row reads its task's whole log, which holds every try, and scrolls
to that try, shaded, with its error lines in red.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from collections.abc import Callable
from pathlib import Path

from Qt import QtCore, QtGui, QtWidgets

from pipe.core import tractor
from pipe.core.farm_doctor.blades import BladeHealth, Failure
from pipe.core.farm_doctor.checkup import Problem
from pipe.core.render.app import background, theme, widgets
from pipe.core.render.app.doctor import words

_DATA_ROLE = QtCore.Qt.UserRole
# Logs read in the last minute are shown again without asking Tractor.
_CACHE_SECONDS = 60.0
_TRY_SHADE = QtGui.QColor(theme.INFO_FILL)
_ERROR_SHADE = QtGui.QColor(theme.DANGER_FILL)
_ERROR_LINE = re.compile(r"error|fatal|segmentation|killed|traceback", re.IGNORECASE)
# Characters a log's file name shouldn't hold.
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")
# The setting for the folder logs were last saved to.
_LOG_FOLDER_KEY = "doctor/log_folder"


@dataclass(frozen=True)
class TryRow:
    """One failed try, as a row: what it shows, and how to find its log."""

    cells: tuple[str, ...]
    owner: str
    jid: int
    tid: int
    title: str
    # The try's key, such as "J18230/T71/C68.3", or "" when it isn't known.
    key: str
    machine: str
    # When it ended, in seconds since the epoch.
    when: float = 0.0
    color: str | None = None


class TriesPanel(QtWidgets.QSplitter):
    """Rows of failed tries over the log of the one chosen."""

    _rows: QtWidgets.QTreeWidget
    _heading: QtWidgets.QLabel
    _log: QtWidgets.QPlainTextEdit
    # Each task's log and when it was read, by (job, task).
    _logs: dict[tuple[int, int], tuple[float, str]]

    def __init__(
        self, headers: list[str], parent: QtWidgets.QWidget | None = None
    ) -> None:
        super().__init__(QtCore.Qt.Vertical, parent)
        self._logs = {}
        self._rows = widgets.table(headers)
        self._rows.setToolTip("Click a try to read its log below")
        self._rows.currentItemChanged.connect(lambda *_: self._chosen())

        self._heading = QtWidgets.QLabel("Click a try above to read its log.")
        self._heading.setEnabled(False)
        self._log = QtWidgets.QPlainTextEdit()
        self._log.setObjectName(theme.LOG)
        self._log.setReadOnly(True)
        self._log.setLineWrapMode(QtWidgets.QPlainTextEdit.NoWrap)
        self._log.setFont(QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.FixedFont))
        reader = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(reader)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.addWidget(self._heading)
        layout.addWidget(self._log, 1)

        self.addWidget(self._rows)
        self.addWidget(reader)
        self.setSizes([200, 360])

    def set_rows(self, rows: list[TryRow]) -> None:
        """Show `rows`, keeping the chosen try chosen if it is still there."""
        current = self._rows.currentItem()
        chosen: TryRow | None = current.data(0, _DATA_ROLE) if current else None
        self._rows.blockSignals(True)
        self._rows.clear()
        again = None
        for row in rows:
            item = widgets.SortableItem(list(row.cells))
            item.setData(0, _DATA_ROLE, row)
            # Its first column shows only the time; sort by the whole date.
            item.setData(0, widgets.SORT_ROLE, row.when)
            if row.color:
                for column in range(item.columnCount()):
                    item.setForeground(column, QtGui.QBrush(QtGui.QColor(row.color)))
            self._rows.addTopLevelItem(item)
            if chosen is not None and _same(row, chosen):
                again = item
        if again is not None:
            self._rows.setCurrentItem(again)
        self._rows.blockSignals(False)
        for column in range(self._rows.columnCount()):
            self._rows.resizeColumnToContents(column)
        if again is None:
            self._heading.setText(
                "Click a try above to read its log." if rows else "No failed tries."
            )
            self._log.clear()

    def _chosen(self) -> None:
        item = self._rows.currentItem()
        if item is None:
            return
        row: TryRow = item.data(0, _DATA_ROLE)
        cached = self._logs.get((row.jid, row.tid))
        if cached and time.time() - cached[0] < _CACHE_SECONDS:
            self._show(row, cached[1])
            return
        self._heading.setText(f"Reading the log of {row.title}…")
        background.run(
            lambda: tractor.task_log(row.owner, row.jid, row.tid, row.title),
            lambda text: self._read(row, text),
            lambda exc: self._heading.setText(str(exc)),
        )

    def _read(self, row: TryRow, text: str) -> None:
        self._logs[(row.jid, row.tid)] = (time.time(), text)
        item = self._rows.currentItem()
        if item is not None and _same(item.data(0, _DATA_ROLE), row):
            self._show(row, text)

    def _show(self, row: TryRow, text: str) -> None:
        number = row.key.rpartition(".")[2] if row.key else ""
        where = f", try {number} on {row.machine}" if number else ""
        self._heading.setText(f"Job {row.jid}, {row.title}{where}")
        self._heading.setEnabled(True)
        self._log.setPlainText(text)
        start, end = _try_span(text, row.key)
        self._shade(start, end)
        cursor = self._log.textCursor()
        cursor.setPosition(start if start >= 0 else len(text))
        self._log.setTextCursor(cursor)
        # The try's header at the top of the view, rather than its bottom edge.
        self._log.verticalScrollBar().setValue(self._log.verticalScrollBar().maximum())
        self._log.ensureCursorVisible()

    def _shade(self, start: int, end: int) -> None:
        """Shade the chosen try, and every error line of the log."""
        selections = []
        if start >= 0:
            span = QtWidgets.QTextEdit.ExtraSelection()
            span.format.setBackground(_TRY_SHADE)
            span.format.setProperty(QtGui.QTextFormat.FullWidthSelection, True)
            span.cursor = QtGui.QTextCursor(self._log.document())
            span.cursor.setPosition(start)
            span.cursor.setPosition(end, QtGui.QTextCursor.KeepAnchor)
            selections.append(span)
        block = self._log.document().begin()
        while block.isValid():
            if _ERROR_LINE.search(block.text()):
                line = QtWidgets.QTextEdit.ExtraSelection()
                line.format.setBackground(_ERROR_SHADE)
                line.format.setProperty(QtGui.QTextFormat.FullWidthSelection, True)
                line.cursor = QtGui.QTextCursor(block)
                selections.append(line)
            block = block.next()
        self._log.setExtraSelections(selections)


def _try_span(text: str, key: str) -> tuple[int, int]:
    """Where the try `key` starts and ends in `text`, or (-1, -1) if it isn't there."""
    if not key:
        return -1, -1
    start = text.find(f"/{key}/")
    if start < 0:
        return -1, -1
    start = text.rfind("\n", 0, start) + 1
    after = tractor.ATTEMPT_HEADER.search(text, start + 1)
    return start, after.start() if after else len(text)


def _same(a: TryRow, b: TryRow) -> bool:
    return (a.jid, a.tid, a.key) == (b.jid, b.tid, b.key)


# A failed attempt's key, such as "J18230/T71/C68.3": its job and task.
ATTEMPT_KEY = re.compile(r"^J(\d+)/T(\d+)/")


@dataclass(frozen=True)
class LogRequest:
    """A task whose Tractor log to download."""

    owner: str
    jid: int
    tid: int
    title: str


def save_logs(
    target: Path, wanted: list[LogRequest], title: str
) -> tuple[int, list[str]]:
    """Write every task's Tractor log into the one text file `target`, each
    under a heading naming its job and task. Returns how many were saved and
    why the rest weren't.

    Raises:
        FarmError: The file couldn't be written.
    """
    rule = "#" * 80
    parts = [f"{title}\nDownloaded {time.strftime('%Y-%m-%d %H:%M')}\n"]
    saved, problems = 0, []
    for request in wanted:
        try:
            text = tractor.task_log(
                request.owner, request.jid, request.tid, request.title
            )
        except tractor.FarmError as exc:
            problems.append(str(exc))
            continue
        parts.append(
            f"\n{rule}\n# Job {request.jid}, task {request.tid}: {request.title} "
            f"({request.owner})\n{rule}\n\n{text.rstrip()}\n"
        )
        saved += 1
    try:
        target.write_text("".join(parts), encoding="utf-8")
    except OSError as exc:
        raise tractor.FarmError(f"Could not write {target} ({exc}).") from exc
    return saved, problems


def download_logs(
    parent: QtWidgets.QWidget,
    wanted: list[LogRequest],
    name: str,
    title: str,
    say: Callable[[str], None],
) -> None:
    """Ask where to save, then write every task's Tractor log into one text
    file, offered as `name` and today's date. `say` reports how it went."""
    wanted = list(dict.fromkeys(wanted))
    if not wanted:
        return
    settings = widgets.settings()
    folder = Path(str(settings.value(_LOG_FOLDER_KEY, "") or Path.home()))
    suggested = folder / f"{_UNSAFE.sub('_', name)}_{time.strftime('%Y-%m-%d')}.txt"
    chosen, _ = QtWidgets.QFileDialog.getSaveFileName(
        parent,
        f"Save {widgets.count(len(wanted), 'Tractor log')} as",
        str(suggested),
        "Text files (*.txt);;All files (*)",
    )
    if not chosen:
        return
    target = Path(chosen)
    settings.setValue(_LOG_FOLDER_KEY, str(target.parent))
    say(f"Downloading {widgets.count(len(wanted), 'log')}…")

    def saved(found: tuple[int, list[str]]) -> None:
        count, problems = found
        text = f"Saved {widgets.count(count, 'log')} to {target}."
        if problems:
            text += f" {len(problems)} couldn't be read: {problems[0]}"
        say(text)

    background.run(
        lambda: save_logs(target, wanted, title), saved, lambda exc: say(str(exc))
    )


def problem_tries(problem: Problem) -> list[TryRow]:
    """Every failed try of the problem's tasks, latest first."""
    rows: list[tuple[float, TryRow]] = []
    for plan in problem.plans:
        d = plan.diagnosis
        for f in d.findings:
            rows.append(
                (
                    f.attempt.ended or f.attempt.started,
                    TryRow(
                        cells=(
                            words.clock(f.attempt.ended or f.attempt.started),
                            d.task.title,
                            str(f.attempt.number or ""),
                            f.attempt.blade,
                            words.cause_label(f.cause.key),
                        ),
                        owner=d.job.owner,
                        jid=d.job.jid,
                        tid=d.task.tid,
                        title=d.task.title,
                        key=f.attempt.key if f.attempt.number else "",
                        machine=f.attempt.blade,
                        when=f.attempt.ended or f.attempt.started,
                    ),
                )
            )
    return [row for _, row in sorted(rows, key=lambda r: r[0], reverse=True)]


def machine_tries(health: BladeHealth, failures: list[Failure]) -> list[TryRow]:
    """The tries in `failures`, latest first; those from before the machine's
    fresh start in grey."""
    rows = []
    for f in reversed(failures):
        match = ATTEMPT_KEY.match(f.key)
        if match is None:
            continue
        before = health.cleared is not None and f.when < health.cleared
        problem = words.failure_label(f) + (" (before fresh start)" if before else "")
        rows.append(
            TryRow(
                cells=(words.when(f.when), str(f.jid), f.task, problem),
                owner=f.owner,
                jid=int(match[1]),
                tid=int(match[2]),
                title=f.task,
                key=f.key,
                machine=health.blade.name,
                when=f.when,
                color=theme.DISABLED_TEXT if before else None,
            )
        )
    return rows
