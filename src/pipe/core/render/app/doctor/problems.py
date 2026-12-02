"""The Farm Doctor's Problems tab: the errored tasks by job and by how they
failed, why, and what comes next. Retry Selected retries the chosen tasks here
and now, with the window's Tractor login."""

from __future__ import annotations

import getpass
import html
from typing import Any

from Qt import QtCore, QtGui, QtWidgets

from pipe.core.farm_doctor.checkup import Checkup, Doctor, Problem, Settings, group
from pipe.core.farm_doctor.policy import Action, Plan
from pipe.core.farm_doctor.records import Paths
from pipe.core.render.app import background, job_status, theme, widgets
from pipe.core.render.app.doctor import words
from pipe.core.render.app.doctor.tries import (
    LogRequest,
    TriesPanel,
    download_logs,
    problem_tries,
)
from pipe.core.render.app.job_menu import JobMenu
from pipe.core.render.app.login import shared_login
from pipe.core.tractor import LoginRefused

_DATA_ROLE = QtCore.Qt.UserRole
# A row's (job, how it failed), and a job's several ways of failing.
_KEY_ROLE = QtCore.Qt.UserRole + 1
_KINDS_ROLE = QtCore.Qt.UserRole + 2
# Columns that rows fill in after building them.
_STATUS, _PROBLEM, _NEXT = 2, 5, 6
_ACTION_COLORS = {
    Action.HOLD: theme.DANGER_COLOR,
    Action.WAIT: theme.DIM_TEXT,
    Action.RETRY: theme.SUCCESS,
}


class ProblemsPane(QtWidgets.QWidget):
    """`message` says what happened; `summary` counts what needs a fix and
    what will be retried; `job_changed` follows a right-click on a job, with
    what it did; `retried` follows Retry Selected; `open_job` carries a shot's
    code and a job id, to show on its Farm tab."""

    message = QtCore.Signal(str)
    summary = QtCore.Signal(str)
    job_changed = QtCore.Signal(str)
    retried = QtCore.Signal()
    open_job = QtCore.Signal(str, int)

    def __init__(
        self, doctor: Doctor, paths: Paths, parent: QtWidgets.QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self._doctor, self._paths = doctor, paths
        self._user = getpass.getuser()
        self._login = shared_login()
        self._checkup: Checkup | None = None
        self._scope_chosen = False

        self._table = widgets.table(
            [
                "Job",
                "Shot",
                "Status",
                "Artist",
                "Tasks",
                "Problem",
                "Next step",
                "Tries",
                "Machines",
            ]
        )
        self._table.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        # A job's several ways of failing open beneath it.
        self._table.setRootIsDecorated(True)
        self._table.itemSelectionChanged.connect(self._chosen)
        self._table.itemDoubleClicked.connect(lambda *_: self._open_job())
        # Pause, Change Priority and Archive the chosen jobs, as on the Overview.
        job_menu = JobMenu(self, self._login)
        job_menu.attach(
            self._table, lambda items: [item.data(0, _DATA_ROLE).job for item in items]
        )
        job_menu.message.connect(self.message)
        job_menu.changed.connect(self.job_changed)
        self._detail = QtWidgets.QTextBrowser()
        self._detail.setPlaceholderText("Choose a problem to see why its tasks failed.")
        self._mine = QtWidgets.QCheckBox("Only mine")
        self._mine.toggled.connect(lambda _: self._fill())
        self._production = QtWidgets.QCheckBox("Only production jobs")
        self._production.setToolTip(
            "Only the Sandwich production's jobs, not class or test jobs. Starts "
            "the same as the automatic retries."
        )
        self._production.setChecked(True)
        self._production.toggled.connect(lambda _: self._fill())
        self._production.clicked.connect(self._choose_scope)
        self._download = widgets.button(
            "Download Logs",
            "download",
            "Save the selected tasks' Tractor logs to a folder you choose",
            clicked=self._download_logs,
        )
        self._open = widgets.button(
            "Open on Farm Tab",
            "external",
            "Show the job on its shot's Farm tab (or double-click it)",
            clicked=self._open_job,
        )
        self._retry = widgets.button(
            "Retry Selected",
            "retry",
            "Retry the selected tasks now, as the automatic retries would: kept off "
            "the machines that failed them and those flagged in red, and on one with "
            "more free memory if they ran out",
            theme.PRIMARY,
            self._retry_selected,
        )
        self._tries = TriesPanel(["Ended", "Task", "Try", "Machine", "Problem"])

        bar = QtWidgets.QHBoxLayout()
        bar.addWidget(self._mine)
        bar.addWidget(self._production)
        bar.addStretch(1)
        bar.addWidget(self._download)
        bar.addWidget(self._open)
        bar.addWidget(self._retry)
        side = QtWidgets.QSplitter(QtCore.Qt.Vertical)
        side.addWidget(self._detail)
        side.addWidget(self._tries)
        side.setSizes([300, 460])
        split = QtWidgets.QSplitter()
        split.addWidget(self._table)
        split.addWidget(side)
        split.setSizes([640, 640])
        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(bar)
        layout.addWidget(split, 1)
        self._enable()

    def show_checkup(self, checkup: Checkup) -> None:
        self._checkup = checkup
        self._fill()

    def follow_scope(self, all_jobs: bool) -> None:
        """Show the jobs the running doctor looks after, until the artist
        chooses otherwise."""
        if self._scope_chosen:
            return
        self._production.blockSignals(True)
        self._production.setChecked(not all_jobs)
        self._production.blockSignals(False)

    def _choose_scope(self) -> None:
        self._scope_chosen = True

    def _plans(self) -> list[Plan]:
        if self._checkup is None:
            return []
        plans = self._checkup.plans()
        if self._mine.isChecked():
            plans = [p for p in plans if p.diagnosis.job.owner == self._user]
        if self._production.isChecked():
            plans = [p for p in plans if p.diagnosis.job.sandwich]
        return plans

    def _fill(self) -> None:
        chosen = {_item_key(item) for item in self._table.selectedItems()}
        expanded = {
            _item_key(self._table.topLevelItem(i))
            for i in range(self._table.topLevelItemCount())
            if self._table.topLevelItem(i).isExpanded()
        }
        self._table.blockSignals(True)
        self._table.clear()
        problems = group(self._plans())
        # One row per job; a job whose tasks failed in several ways lists each
        # way in rows beneath it, worst first.
        by_job: dict[int, list[Problem]] = {}
        for problem in problems:
            by_job.setdefault(problem.job.jid, []).append(problem)
        for found in by_job.values():
            kinds = _by_kind(found)
            if len(kinds) == 1:
                item = _row(kinds[0], kinds[0].job.title)
            else:
                merged = Problem(
                    kinds[0].job, tuple(plan for kind in kinds for plan in kind.plans)
                )
                item = _row(merged, kinds[0].job.title)
                more = widgets.count(len(kinds) - 1, "more problem")
                item.setText(_PROBLEM, f"{item.text(_PROBLEM)} + {more}")
                item.setData(0, _KINDS_ROLE, kinds)
                for kind in kinds:
                    item.addChild(_row(kind, ""))
            self._table.addTopLevelItem(item)
            item.setExpanded(_item_key(item) in expanded)
            for row in (item, *(item.child(i) for i in range(item.childCount()))):
                row.setSelected(_item_key(row) in chosen)
        self._table.blockSignals(False)
        for column in range(self._table.columnCount()):
            self._table.resizeColumnToContents(column)
        held = sum(len(p.plans) for p in problems if p.first.action is Action.HOLD)
        retrying = sum(len(p.plans) for p in problems) - held
        self.summary.emit(
            f"<span style='color:{theme.DANGER_COLOR}'>{held} need a fix</span> · "
            f"<span style='color:{theme.SUCCESS}'>{retrying} will be retried</span>"
        )
        self._chosen()

    def _chosen(self) -> None:
        problems = self._selected()
        items = self._table.selectedItems()
        kinds: list[Problem] | None = items[0].data(0, _KINDS_ROLE) if items else None
        if kinds:
            self._detail.setHtml("<hr>".join(_describe(kind) for kind in kinds))
        else:
            self._detail.setHtml(_describe(problems[0]) if problems else "")
        self._tries.set_rows(problem_tries(problems[0]) if problems else [])
        self._enable()

    def _retry_selected(self) -> None:
        plans = self._selected_plans()
        if not plans:
            return
        held = [p for p in plans if p.action is Action.HOLD]
        if held and not self._confirm_held(held):
            return
        owners = sorted({p.diagnosis.job.owner for p in plans})
        client = self._login.client(self, owners, "Retrying")
        if client is None:
            return
        self.message.emit(f"Retrying {widgets.count(len(plans), 'task')}…")
        self._retry.setEnabled(False)
        background.run(
            lambda: self._doctor.retry(
                plans,
                Settings(acting=True),
                client,
                self._paths,
                by=f"{self._user} (Farm Doctor tab)",
            ),
            self._retried,
            self._failed,
        )

    def _retried(self, entries: list[dict[str, Any]]) -> None:
        retried = sum(1 for e in entries if e.get("result") == "retried")
        failed = [e for e in entries if e.get("result") != "retried"]
        text = f"Retried {widgets.count(retried, 'task')}."
        if failed:
            text += f" {len(failed)} not: {words.result_words(str(failed[0].get('result')))}"
        self.message.emit(text)
        self._enable()
        self.retried.emit()

    def _failed(self, exc: Exception) -> None:
        if isinstance(exc, LoginRefused):
            self._login.refused()
        self.message.emit(str(exc))
        self._enable()

    def _confirm_held(self, held: list[Plan]) -> bool:
        reasons = sorted({words.why(p.diagnosis) for p in held})
        answer = QtWidgets.QMessageBox.question(
            self,
            "Retry Anyway",
            f"Retrying probably won't fix {len(held)} of these tasks:\n\n"
            + "\n".join(f"• {r}" for r in reasons[:4])
            + "\n\nRetry them anyway?",
        )
        return answer == QtWidgets.QMessageBox.Yes

    def _open_job(self) -> None:
        problems = self._selected()
        if not problems:
            return
        job = problems[0].job
        if job.shot is None:
            self.message.emit(
                f"Job {job.jid} names no shot this window knows, so it can't be opened here."
            )
            return
        self.open_job.emit(job.shot, job.jid)

    def _download_logs(self) -> None:
        wanted = [
            LogRequest(
                p.diagnosis.job.owner,
                p.diagnosis.job.jid,
                p.diagnosis.task.tid,
                p.diagnosis.task.title,
            )
            for p in self._selected_plans()
        ]
        jobs = sorted({request.jid for request in wanted})
        name = f"J{jobs[0]}" if len(jobs) == 1 else f"{len(jobs)}_jobs"
        title = ", ".join(f"job {jid}" for jid in jobs)
        download_logs(self, wanted, name, f"Tractor logs of {title}", self.message.emit)

    def _selected(self) -> list[Problem]:
        return [item.data(0, _DATA_ROLE) for item in self._table.selectedItems()]

    def _selected_plans(self) -> list[Plan]:
        """The selected rows' tasks, each once: a job's row and a row beneath
        it may both be selected."""
        plans: dict[tuple[int, int], Plan] = {}
        for problem in self._selected():
            for plan in problem.plans:
                d = plan.diagnosis
                plans.setdefault((d.job.jid, d.task.tid), plan)
        return list(plans.values())

    def _enable(self) -> None:
        chosen = bool(self._table.selectedItems())
        for button in (self._retry, self._download, self._open):
            button.setEnabled(chosen)


def _row(problem: Problem, title: str) -> QtWidgets.QTreeWidgetItem:
    """A row for `problem`, titled with its job's `title`, or untitled as one
    of a job's several ways of failing."""
    first = problem.first
    d = first.diagnosis
    when = f" at {words.clock(first.retry_at)}" if first.action is Action.WAIT else ""
    job = problem.job
    item = widgets.SortableItem(
        [
            f"{job.jid}  {title}" if title else "",
            (job.shot or "—") if title else "",
            "",
            job.owner if title else "",
            str(len(problem.plans)),
            words.cause_label(d.latest.cause.key),
            words.ACTION_WORDS[first.action] + when,
            str(max(p.diagnosis.attempts for p in problem.plans)),
            ", ".join(d.same_way_blades[-4:]),
        ]
    )
    item.setData(0, _DATA_ROLE, problem)
    kind = f"{d.latest.cause.key}/{first.action.name}"
    item.setData(0, _KEY_ROLE, (job.jid, "" if title else kind))
    if title:
        # The job's, so once on its row and not on each way it failed.
        job_status.show(item, _STATUS, job)
    item.setForeground(_NEXT, QtGui.QBrush(QtGui.QColor(_ACTION_COLORS[first.action])))
    item.setToolTip(_PROBLEM, words.why(d))
    return item


def _describe(problem: Problem) -> str:
    """The problem's diagnosis, as HTML for the detail pane."""
    first = problem.first
    d = first.diagnosis
    latest = d.latest
    label, advice = words.cause_words(latest.cause.key)
    why = words.why(d)
    extra = "" if why == advice else f"<p>{html.escape(why)}</p>"
    tasks = ", ".join(html.escape(p.diagnosis.task.title) for p in problem.plans[:30])
    if len(problem.plans) > 30:
        tasks += f" and {len(problem.plans) - 30} more"
    return (
        f"<h3>{problem.job.jid} {html.escape(problem.job.title)}</h3>"
        f"<p><b>{html.escape(label)}.</b> {html.escape(advice)}</p>{extra}"
        f"<p><b style='color:{_ACTION_COLORS[first.action]}'>"
        f"{words.next_step(first)}</b></p>"
        f"<p><b>From the log</b> of {html.escape(d.task.title)} (try "
        f"{latest.attempt.number}, on {html.escape(latest.attempt.blade)}):</p>"
        f"<pre style='white-space: pre-wrap'>{html.escape(words.evidence(d))}</pre>"
        f"<p><b>Failed this way on:</b> {html.escape(', '.join(d.same_way_blades))}</p>"
        f"<p><b>{widgets.count(len(problem.plans), 'task')}:</b> {tasks}</p>"
        "<p>Their failed tries are listed below, latest first: click one to read "
        "its log.</p>"
    )


def _by_kind(problems: list[Problem]) -> list[Problem]:
    """One job's `problems`, merged by what failed them and what comes next:
    the same failure worded a little differently, or due to be retried at
    another time, is one kind to a person. The soonest retried leads each."""
    kinds: dict[tuple[str, Action], list[Plan]] = {}
    for problem in problems:
        for plan in problem.plans:
            key = (plan.diagnosis.latest.cause.key, plan.action)
            kinds.setdefault(key, []).append(plan)
    return [
        Problem(problems[0].job, tuple(sorted(plans, key=lambda p: p.retry_at or 0.0)))
        for plans in kinds.values()
    ]


def _item_key(item: QtWidgets.QTreeWidgetItem) -> tuple[int, str]:
    """What a row stands for, to find it again once refreshed: its job, and
    for a row beneath a job, how its tasks failed."""
    return item.data(0, _KEY_ROLE)
