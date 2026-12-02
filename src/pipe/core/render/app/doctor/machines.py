"""The Farm Doctor's Machines tab: every farm machine's health, what failed on
it, and where it is. A right-click gives it a fresh start, hyperfocuses on it,
or takes it off the farm."""

from __future__ import annotations

import html
import time
from collections import Counter
from typing import Any

from Qt import QtCore, QtGui, QtWidgets

from pipe.core.farm_doctor.blades import (
    LOW_DISK_GB,
    SILENT_SECONDS,
    WINDOW_SECONDS,
    BladeHealth,
    Failure,
)
from pipe.core.farm_doctor.checkup import Checkup
from pipe.core.farm_doctor.diagnose import LOST
from pipe.core.farm_doctor.records import Paths
from pipe.core.render.app import background, theme, widgets
from pipe.core.render.app.doctor import labs, words
from pipe.core.render.app.doctor.lab_map import LabMapWindow
from pipe.core.render.app.doctor.lost import LostReport, read_lost, why_lost
from pipe.core.render.app.doctor.machine_menu import MachineMenu
from pipe.core.render.app.doctor.tries import (
    TriesPanel,
    download_logs,
    log_request,
    machine_tries,
)

_DATA_ROLE = QtCore.Qt.UserRole
# Columns that are colored or carry tooltips.
_OS_COLUMN, _RENDERING_COLUMN, _FAILED_COLUMN = 3, 6, 8
_LINUX, _WINDOWS = "Linux", "Windows"
_SYSTEM_COLORS = {_LINUX: theme.SUCCESS, _WINDOWS: theme.INFO}
_SYSTEM_TIPS = {
    _LINUX: "On Linux, so it can take farm work unless someone is using it",
    _WINDOWS: "Running Windows, so it takes no farm work until it's back on Linux",
}
# How far back a machine's failed tries are listed, as the artist chooses.
_SPAN_KEY = "doctor/tries_span"
_SPANS = (
    ("Last hour", 3600),
    ("Last 24 hours", 24 * 3600),
    ("Last week", 7 * 24 * 3600),
    ("Last month", 31 * 24 * 3600),
)
_DEFAULT_SPAN = 1
# How far back failures count against a machine, in words.
_WINDOW = f"{WINDOW_SECONDS // 3600} hours"


class MachinesPane(QtWidgets.QWidget):
    """`message` says what happened; `changed` follows a fresh start,
    hyperfocus or nimby, which the next read of the farm shows."""

    message = QtCore.Signal(str)
    changed = QtCore.Signal()

    def __init__(
        self, paths: Paths, admin: bool, parent: QtWidgets.QWidget | None = None
    ) -> None:
        """Anyone may give a machine a fresh start, hyperfocus on it or take it
        off the farm; those not `admin` are warned it changes everyone's retries.
        Tractor decides, by the artist's own login, who may nimby."""
        super().__init__(parent)
        self._machine_menu = MachineMenu(self, paths, admin)
        self._machine_menu.message.connect(self.message)
        self._machine_menu.changed.connect(self.changed)
        self._checkup: Checkup | None = None
        # The machines running Windows, and those taken off the farm from here.
        self._windows: set[str] = set()
        self._nimbied: dict[str, dict[str, Any]] = {}
        # The running doctor's last status, if any.
        self._status: dict[str, Any] | None = None
        # What the logs say about each machine's lost tasks, with the failures
        # it was read for: read once, as it takes a log per task.
        self._lost_reports: dict[str, tuple[frozenset[str], LostReport]] = {}
        # The machines and lost tasks whose logs are being read now.
        self._reading_lost: set[tuple[str, frozenset[str]]] = set()
        self._lab_map: LabMapWindow | None = None

        self._table = widgets.table(
            [
                "Machine",
                "Lab",
                "Status",
                "OS",
                "Free memory",
                "Free disk",
                "Rendering",
                "Finished",
                "Failed",
                "Notes",
                "GPU",
            ]
        )
        self._table.currentItemChanged.connect(lambda *_: self._chosen())
        self._table.itemDoubleClicked.connect(lambda item, _: self._map(item))
        self._table.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self._table.customContextMenuRequested.connect(self._menu)
        self._troubled = QtWidgets.QCheckBox("Only machines with problems")
        self._troubled.toggled.connect(lambda _: self._fill())
        self._in_windows = QtWidgets.QCheckBox("Only machines in Windows")
        self._in_windows.toggled.connect(lambda _: self._fill())
        self._detail = QtWidgets.QTextBrowser()
        self._detail.setPlaceholderText("Choose a machine to see what failed on it.")
        self._tries = TriesPanel(["Ended", "Job", "Task", "Problem"])
        self._span = QtWidgets.QComboBox()
        self._span.setToolTip(
            "How far back to list the machine's failed tries and download their "
            "logs. Tries from before a fresh start are listed too, in grey."
        )
        for label, seconds in _SPANS:
            self._span.addItem(label, seconds)
        self._span.setCurrentIndex(_saved_span())
        self._span.currentIndexChanged.connect(self._span_chosen)
        self._download = widgets.button(
            "Download Logs",
            "download",
            "Save the Tractor logs of the tasks that failed on this machine to a "
            "folder you choose",
            clicked=self._download_logs,
        )
        self._download.setEnabled(False)
        hint = QtWidgets.QLabel(
            f"Failed counts tasks from the last {_WINDOW} that failed because of the "
            "machine itself, such as running out of memory or crashing. Machines in "
            "red failed tasks from several jobs, so retries avoid them. Double-click "
            "a machine to see where it is on its lab's map; right-click it for a "
            "fresh start or hyperfocus."
        )
        hint.setWordWrap(True)
        hint.setEnabled(False)

        bar = QtWidgets.QHBoxLayout()
        bar.addWidget(self._troubled)
        bar.addWidget(self._in_windows)
        bar.addStretch(1)
        bar.addWidget(QtWidgets.QLabel("Failed tries from"))
        bar.addWidget(self._span)
        bar.addWidget(self._download)
        side = QtWidgets.QSplitter(QtCore.Qt.Vertical)
        side.addWidget(self._detail)
        side.addWidget(self._tries)
        side.setSizes([300, 460])
        split = QtWidgets.QSplitter()
        split.addWidget(self._table)
        split.addWidget(side)
        split.setSizes([680, 600])
        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(bar)
        layout.addWidget(split, 1)
        layout.addWidget(hint)

    def show_checkup(
        self,
        checkup: Checkup,
        windows: set[str],
        nimbied: dict[str, dict[str, Any]],
        status: dict[str, Any] | None,
    ) -> None:
        self._checkup, self._windows = checkup, windows
        self._nimbied, self._status = nimbied, status
        self._fill()

    def _fill(self) -> None:
        current = self._table.currentItem()
        chosen = current.text(0) if current is not None else None
        self._table.blockSignals(True)
        self._table.clear()
        healths = self._checkup.blades if self._checkup else ()
        rows = sorted(
            healths,
            key=lambda h: (
                not h.is_suspect,
                -len(h.failures),
                not h.problems,
                h.blade.name,
            ),
        )
        for health in rows:
            if self._troubled.isChecked() and not health.problems:
                continue
            if self._in_windows.isChecked() and health.blade.name not in self._windows:
                continue
            item = self._row(health)
            self._table.addTopLevelItem(item)
            if health.blade.name == chosen:
                self._table.setCurrentItem(item)
        self._table.blockSignals(False)
        widgets.fit_columns(self._table)
        self._chosen()

    def _row(self, health: BladeHealth) -> QtWidgets.QTreeWidgetItem:
        blade = health.blade
        rendering = self._rendering(blade.name)
        system = _system(health, self._windows)
        failed = _failed_note(health)
        item = widgets.SortableItem(
            [
                blade.name,
                labs.lab_of(blade.name),
                _blade_state(health, rendering),
                system,
                f"{blade.free_memory_gb:.0f} GB",
                f"{blade.free_disk_gb:.0f} GB",
                str(rendering or ""),
                str(health.passed or ""),
                str(len(health.failures) or ""),
                "; ".join(self._notes(health) + ([failed] if failed else [])),
                blade.gpu.split(",")[0],
            ]
        )
        if health.is_suspect:
            for column in range(item.columnCount()):
                item.setForeground(
                    column, QtGui.QBrush(QtGui.QColor(theme.DANGER_COLOR))
                )
            item.setToolTip(
                0, "Flagged: it failed tasks from several jobs, so retries avoid it"
            )
        if color := _SYSTEM_COLORS.get(system):
            item.setForeground(_OS_COLUMN, QtGui.QBrush(QtGui.QColor(color)))
            item.setToolTip(_OS_COLUMN, _SYSTEM_TIPS[system])
        if health.failures:
            item.setToolTip(_FAILED_COLUMN, _failure_list(health))
        if blade.running != rendering:
            item.setToolTip(
                _RENDERING_COLUMN,
                f"Tractor's dashboard shows {blade.running} here, but "
                f"{widgets.count(rendering, 'task')} of any job is running: it still "
                "counts commands it lost track of.",
            )
        if self._focus_until(blade.name):
            item.setForeground(0, QtGui.QBrush(QtGui.QColor(theme.INFO)))
        item.setData(0, _DATA_ROLE, health)
        return item

    def _chosen(self) -> None:
        health = self._current()
        failures = self._span_failures(health) if health else []
        self._download.setEnabled(bool(failures))
        if health is None:
            self._detail.clear()
            self._tries.set_rows([])
            return
        self._tries.set_rows(machine_tries(health, failures))
        lost = _lost(health)
        cached = self._lost_reports.get(health.blade.name)
        report = cached[1] if cached and cached[0] == lost else None
        self._show_detail(health, report)
        reading = (health.blade.name, lost)
        if lost and report is None and reading not in self._reading_lost:
            self._reading_lost.add(reading)
            background.run(
                lambda: read_lost(health),
                lambda found: self._lost_read(reading, found),
                lambda exc: self._lost_failed(reading, exc),
            )

    def _lost_read(
        self, reading: tuple[str, frozenset[str]], report: LostReport
    ) -> None:
        self._reading_lost.discard(reading)
        name, lost = reading
        self._lost_reports[name] = (lost, report)
        # The farm may have been read again meanwhile; show its newer health.
        current = self._current()
        if current is not None and (current.blade.name, _lost(current)) == reading:
            self._show_detail(current, report)

    def _lost_failed(self, reading: tuple[str, frozenset[str]], exc: Exception) -> None:
        self._reading_lost.discard(reading)
        self.message.emit(str(exc))

    def _show_detail(self, health: BladeHealth, report: LostReport | None) -> None:
        name = health.blade.name
        self._detail.setHtml(
            _describe(
                health,
                report,
                self._notes(health),
                name in self._windows,
                self._rendering(name),
            )
        )

    def _current(self) -> BladeHealth | None:
        item = self._table.currentItem()
        return item.data(0, _DATA_ROLE) if item else None

    def _map(self, item: QtWidgets.QTreeWidgetItem) -> None:
        """Open the lab map at the double-clicked machine's desk."""
        if self._lab_map is None:
            self._lab_map = LabMapWindow(self)
        self._lab_map.show_machine(item.text(0))
        self._lab_map.show()
        self._lab_map.raise_()
        self._lab_map.activateWindow()

    def _notes(self, health: BladeHealth) -> list[str]:
        """What to know about the machine, its failures aside."""
        blade = health.blade
        notes = []
        if self._is_taken_off_here(health):
            taken = self._nimbied[blade.name]
            notes.append(
                f"Taken off the farm by {taken.get('by')} at "
                f"{words.clock(float(taken.get('when', 0)))}"
            )
        if focus_until := self._focus_until(blade.name):
            notes.append(
                f"Hyperfocus until {words.clock(focus_until)}: retries go here first"
            )
        if (offline := _offline_for(health)) is not None:
            notes.append(f"Offline for {words.ago(offline)}")
        if blade.free_disk_gb < LOW_DISK_GB:
            notes.append(f"Only {blade.free_disk_gb:.0f} GB of disk space free")
        if _is_fresh(health):
            when = time.strftime("%b %d %H:%M", time.localtime(health.cleared))
            notes.append(f"Fresh start {when}; only failures since count")
        return notes

    def _is_taken_off_here(self, health: BladeHealth) -> bool:
        """Whether the machine was taken off the farm from the Machines tab,
        and isn't just in use."""
        nimby = health.blade.nimby
        return (
            health.blade.name in self._nimbied
            and bool(nimby)
            and not nimby.startswith("/local/")
        )

    def _focus_until(self, machine: str) -> float | None:
        """When `machine`'s hyperfocus ends, or None if it's not in one."""
        return self._checkup.focused.get(machine) if self._checkup else None

    def _rendering(self, machine: str) -> int:
        """How many tasks are really running on `machine`."""
        return self._checkup.rendering.get(machine, 0) if self._checkup else 0

    def _span_failures(self, health: BladeHealth) -> list[Failure]:
        """The failures the machine was blamed for within the chosen span,
        whether or not they still count against it, oldest first."""
        if self._checkup is None:
            return []
        since = time.time() - int(self._span.currentData())
        return [
            f
            for f in self._checkup.history
            if f.blade == health.blade.name and f.blames_blade and f.when >= since
        ]

    def _span_chosen(self) -> None:
        widgets.settings().setValue(_SPAN_KEY, self._span.currentIndex())
        self._chosen()

    def _download_logs(self) -> None:
        health = self._current()
        if health is None:
            return
        wanted = [
            request
            for failure in self._span_failures(health)
            if (request := log_request(failure))
        ]
        name = health.blade.name
        download_logs(
            self,
            wanted,
            name,
            f"Tractor logs of the tasks that failed on {name}",
            self.message.emit,
        )

    # ---- the right-click menu ----------------------------------------------

    def _menu(self, position: QtCore.QPoint) -> None:
        item = self._table.itemAt(position)
        if item is None:
            return
        self._table.setCurrentItem(item)
        health: BladeHealth = item.data(0, _DATA_ROLE)
        menu = QtWidgets.QMenu(self)
        menu.setToolTipsVisible(True)
        view = menu.addAction("View on Map")
        view.triggered.connect(lambda: self._map(item))
        menu.addSeparator()
        self._machine_menu.add_actions(
            menu,
            health,
            bool(self._focus_until(health.blade.name)),
            self._is_taken_off_here(health),
            self._status,
        )
        menu.exec_(self._table.viewport().mapToGlobal(position))


def _describe(
    health: BladeHealth,
    report: LostReport | None,
    notes: list[str],
    in_windows: bool,
    rendering: int,
) -> str:
    """A machine's health and what failed on it, as HTML for the detail pane.
    `report` says what its lost tasks' logs show, None while they're read.
    `rendering` is how many tasks really run on it."""
    blade = health.blade
    flagged = (
        f"<p><b style='color:{theme.DANGER_COLOR}'>Flagged:</b> it failed tasks from "
        f"{widgets.count(health.jobs, 'job')}, so retries avoid it.</p>"
        if health.is_suspect
        else ""
    )
    reported = (
        f"{words.ago(time.time() - blade.heartbeat)} ago"
        if blade.heartbeat
        else "never"
    )
    specs = (
        f"{html.escape(labs.lab_of(blade.name))} · {html.escape(blade.profile)} · "
        f"{blade.cpus} CPUs · "
        f"{html.escape(blade.gpu.split(',')[0] or 'no GPU')}<br>"
        f"{blade.free_memory_gb:.0f} GB memory and {blade.free_disk_gb:.0f} GB disk "
        f"free · rendering {rendering} · last reported {reported}"
    )
    listed = "".join(f"<li>{html.escape(n)}</li>" for n in notes)
    head = (
        f"<h3>{html.escape(blade.name)} — {html.escape(_blade_state(health, rendering))}"
        f"{' · in Windows' if in_windows else ''}</h3>"
        f"{flagged}<p>{specs}</p>" + (f"<ul>{listed}</ul>" if listed else "")
    )
    if not health.failures:
        since = (
            "since its fresh start" if _is_fresh(health) else f"in the last {_WINDOW}"
        )
        return head + (
            f"<p>Nothing has failed here because of the machine {since}. Earlier "
            "failed tries are listed below, by the time chosen above.</p>"
        )
    tallied = " · ".join(
        f"{html.escape(label)} ×{n}" for label, n in _by_label(health).items()
    )
    owners = {f.jid: f.owner for f in reversed(health.failures)}
    hit = "".join(
        f"<li>Job {jid} ({html.escape(owners[jid])}): {widgets.count(n, 'task')}</li>"
        for jid, n in Counter(f.jid for f in health.failures).most_common()
    )
    lines = Counter(words.machine_evidence(f) for f in health.failures)
    logged = "".join(
        f"<li><code>{html.escape(line)}</code>" + (f" ×{n}" if n > 1 else "") + "</li>"
        for line, n in lines.most_common(6)
    )
    return head + (
        f"<p><b>Failed here in the last {_WINDOW}</b> "
        f"({widgets.count(len(health.failures), 'task')}): {tallied}</p>"
        f"<p><b>Jobs hit:</b></p><ul>{hit}</ul>"
        f"{why_lost(health, report)}"
        f"<p><b>From the logs:</b></p><ul>{logged}</ul>"
        "<p>Its failed tasks are listed below, latest first: click one to read "
        "its log.</p>"
    )


def _lost(health: BladeHealth) -> frozenset[str]:
    """The machine's failures that were tasks lost with it."""
    return frozenset(f.key for f in health.failures if f.cause == LOST.key)


def _failed_note(health: BladeHealth) -> str:
    """What failed on the machine, counted by kind, for the Notes column."""
    if not health.failures:
        return ""
    listed = ", ".join(
        f"{label.lower()} ×{n}" for label, n in _by_label(health).items()
    )
    return (
        f"Failed {widgets.count(len(health.failures), 'task')} from "
        f"{widgets.count(health.jobs, 'job')}: {listed}"
    )


def _by_label(health: BladeHealth) -> Counter[str]:
    """How many of the machine's failures there were of each kind."""
    return Counter(words.cause_label(f.cause) for f in health.failures)


def _failure_list(health: BladeHealth) -> str:
    return "\n".join(
        f"{words.clock(f.when)}  J{f.jid} {f.task}: {words.cause_label(f.cause)}"
        for f in reversed(health.failures[-15:])
    )


def _system(health: BladeHealth, running_windows: set[str]) -> str:
    """Which system the machine is in: Windows, Linux, or unknown while offline."""
    if health.blade.name in running_windows:
        return _WINDOWS
    return "—" if _offline_for(health) is not None else _LINUX


def _blade_state(health: BladeHealth, rendering: int) -> str:
    blade = health.blade
    if _offline_for(health) is not None:
        return "Offline"
    if blade.nimby.startswith("/local/"):
        return "In Use (Nimby)"
    if blade.nimby:
        return "Off the farm (Nimby)"
    return "Rendering" if rendering else "Available"


def _offline_for(health: BladeHealth) -> float | None:
    """How long the machine has been silent, or None while it reports in."""
    heartbeat = health.blade.heartbeat
    silent = time.time() - heartbeat if heartbeat is not None else 0.0
    return silent if silent > SILENT_SECONDS else None


def _is_fresh(health: BladeHealth) -> bool:
    """Whether the machine's fresh start still shapes which failures count."""
    return bool(health.cleared and time.time() - health.cleared < WINDOW_SECONDS)


def _saved_span() -> int:
    try:
        index = int(widgets.settings().value(_SPAN_KEY, _DEFAULT_SPAN))
    except (TypeError, ValueError):
        return _DEFAULT_SPAN
    return index if 0 <= index < len(_SPANS) else _DEFAULT_SPAN
