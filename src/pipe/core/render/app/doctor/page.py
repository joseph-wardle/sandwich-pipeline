"""The Farm Doctor page: why tasks fail, which machines fail them, and what
the doctor has retried.

It runs the doctor's checks (`pipe.core.farm_doctor`) itself, so it shows the
farm whether or not the headless doctor is running, and reads that doctor's
status and journal from its files.
"""

from __future__ import annotations

import time
from typing import Any

from Qt import QtCore, QtWidgets

from pipe.core.farm_doctor import records, windows
from pipe.core.farm_doctor.blades import History
from pipe.core.farm_doctor.checkup import Checkup, Doctor
from pipe.core.render.app import background, icons, widgets
from pipe.core.render.app.doctor import words
from pipe.core.render.app.doctor.activity import ActivityPane
from pipe.core.render.app.doctor.machines import MachinesPane
from pipe.core.render.app.doctor.problems import ProblemsPane

# Each read takes a log per errored task, so less often than other pages.
_REFRESH_MS = 60_000
_RUN_COMMAND = "python -m pipe.core.farm_doctor schedule --act"
# What a refresh reads: the farm, the doctor's status and journal, the machines
# in Windows, and those taken off the farm from the Machines tab.
_Found = tuple[
    Checkup,
    dict[str, Any] | None,
    list[records.JournalEntry],
    set[str],
    dict[str, dict[str, Any]],
]


class DoctorPage(QtWidgets.QWidget):
    """`open_job` carries a shot's code and a job id, to show on its Farm tab."""

    open_job = QtCore.Signal(str, int)

    def __init__(
        self, admin: bool = False, parent: QtWidgets.QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self._paths = records.default_paths()
        # Every job, so the page can show what a doctor looking after them all
        # sees; "Only production jobs" narrows it.
        self._doctor = Doctor(
            History(self._paths.history), paths=self._paths, all_jobs=True
        )
        self._busy = False
        # A refresh was asked for during a read, which may predate what changed.
        self._again = False
        # What a right-click on a job did, shown once with the list that reflects it.
        self._note = ""

        title = widgets.PageHeading(
            "stethoscope",
            "Farm Doctor",
            "Why tasks failed, and which ones a retry will fix",
        )
        summary = QtWidgets.QLabel()
        summary.setStyleSheet("font-size: 13pt;")
        self._doctor_status = widgets.Banner()
        self._status = QtWidgets.QLabel()
        self._status.setEnabled(False)
        refresh = widgets.button(
            "Refresh", "refresh", "Read Tractor's logs again now", clicked=self.refresh
        )
        self._problems = ProblemsPane(self._doctor, self._paths)
        self._problems.summary.connect(summary.setText)
        self._problems.open_job.connect(self.open_job)
        self._problems.job_changed.connect(self._job_changed)
        self._machines = MachinesPane(self._paths, admin)
        self._machines.changed.connect(self.refresh)
        self._activity = ActivityPane(self._paths)
        for pane in (self._problems, self._machines):
            pane.message.connect(self._say)

        header = QtWidgets.QHBoxLayout()
        header.addWidget(title)
        header.addStretch(1)
        header.addWidget(summary)
        status_bar = QtWidgets.QHBoxLayout()
        status_bar.addWidget(self._doctor_status, 1)
        status_bar.addWidget(self._status)
        status_bar.addWidget(refresh)
        tabs = QtWidgets.QTabWidget()
        tabs.setDocumentMode(True)
        tabs.setIconSize(widgets.ICON_SIZE)
        tabs.addTab(self._problems, icons.get("circle-alert"), "Problems")
        tabs.addTab(self._machines, icons.get("cpu"), "Machines")
        tabs.addTab(self._activity, icons.get("history"), "Activity")
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 10)
        layout.setSpacing(10)
        layout.addLayout(header)
        layout.addLayout(status_bar)
        layout.addWidget(tabs, 1)

        self._refresher = widgets.Refresher(self, self.refresh, _REFRESH_MS)
        self._problems.retried.connect(self._refresher.soon)

    def refresh(self) -> None:
        if self._busy:
            self._again = True
            return
        self._busy, self._again = True, False
        self._say("Reading Tractor's logs…")
        background.run(self._read_all, self._read, self._failed)

    def _read_all(self) -> _Found:
        """On a pool thread: the farm, the headless doctor's files, which
        machines are running Windows, and which were taken off the farm here."""
        checkup = self._doctor.check()
        return (
            checkup,
            records.read_status(self._paths),
            records.read_journal(self._paths),
            windows.running_windows([health.blade for health in checkup.blades]),
            records.read_nimbied(self._paths),
        )

    def _read(self, found: _Found) -> None:
        self._busy = False
        if self._again:
            self.refresh()
            return
        checkup, status, journal, in_windows, nimbied = found
        self._show_doctor_status(status)
        if status is not None and records.is_running(status):
            self._problems.follow_scope(bool(status.get("all_jobs")))
        self._problems.show_checkup(checkup)
        self._machines.show_checkup(checkup, in_windows, nimbied, status)
        self._activity.show_journal(journal)
        unreadable = len(checkup.problems)
        note, self._note = self._note, ""
        self._say(
            (f"{note} · " if note else "")
            + f"updated {time.strftime('%H:%M:%S')}"
            + (f" · {unreadable} logs unreadable" if unreadable else "")
        )

    def _failed(self, exc: Exception) -> None:
        self._busy = False
        if self._again:
            self.refresh()
        else:
            self._say(str(exc))

    def _say(self, text: str) -> None:
        self._status.setText(text)
        # The label is narrow; a saved log's full path is worth seeing.
        self._status.setToolTip(text)

    def _job_changed(self, note: str) -> None:
        self._note = note
        self.refresh()

    def _show_doctor_status(self, status: dict[str, Any] | None) -> None:
        host = str((status or {}).get("host", "")).split(".")[0]
        healthy = False
        if status is None:
            text = (
                "Automatic retries are off, so failed tasks wait until someone retries "
                "them."
            )
        elif status.get("stopped"):
            text = (
                f"Automatic retries stopped at {words.clock(status['stopped'])}, so failed "
                "tasks wait until someone retries them."
            )
        elif not records.is_running(status):
            text = (
                f"Automatic retries last checked the farm at "
                f"{words.clock(status.get('checked'))}, so they may have stopped."
            )
        elif not status.get("acting"):
            text = (
                "Automatic retries are only watching: they note what they would retry, "
                f"but don't. Last checked at {words.clock(status.get('checked'))}."
            )
        else:
            healthy = not status.get("error")
            text = (
                "Automatic retries are on: failed tasks that can work are retried, "
                "on machines that haven't failed them. Last checked at "
                f"{words.clock(status.get('checked'))}."
            )
            if status.get("error"):
                text += f" The last check failed: {status['error']}"
        self._doctor_status.setText(text)
        self._doctor_status.set_kind(widgets.INFO if healthy else widgets.WARNING)
        self._doctor_status.setToolTip(
            f"The Farm Doctor runs on {host}, {status.get('login')}."
            if status and host
            else f"A TD starts them with {_RUN_COMMAND}"
        )
