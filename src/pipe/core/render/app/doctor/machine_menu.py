"""The right-click actions on a Farm Doctor machine: Fresh Start, Hyperfocus,
and taking it off the farm or putting it back."""

from __future__ import annotations

import getpass
from typing import Any

from Qt import QtCore, QtWidgets

from pipe.core.farm_doctor import records
from pipe.core.farm_doctor.blades import BladeHealth
from pipe.core.farm_doctor.checkup import PIN_SECONDS
from pipe.core.farm_doctor.records import Paths
from pipe.core.render.app import background
from pipe.core.render.app.login import shared_login


class MachineMenu(QtCore.QObject):
    """`message` says what happened; `changed` follows each change, which the
    next read of the farm shows."""

    message = QtCore.Signal(str)
    changed = QtCore.Signal()

    def __init__(self, parent: QtWidgets.QWidget, paths: Paths, admin: bool) -> None:
        """Those not `admin` are warned that it changes everyone's retries."""
        super().__init__(parent)
        self._parent = parent
        self._paths, self._admin = paths, admin
        self._user = getpass.getuser()
        self._login = shared_login()

    def add_actions(
        self,
        menu: QtWidgets.QMenu,
        health: BladeHealth,
        is_focused: bool,
        is_taken_off_here: bool,
        status: dict[str, Any] | None,
    ) -> None:
        """`status` is the running doctor's last, if any."""
        machine = health.blade.name
        fresh = menu.addAction("Fresh Start")
        fresh.setToolTip(
            "Stop counting its failures so far, as after rebooting it: it's no "
            "longer flagged, and retries stop avoiding it."
        )
        fresh.setEnabled(bool(health.failures))
        fresh.triggered.connect(lambda: self._fresh_start(machine))
        if is_focused:
            focus = menu.addAction("Stop Hyperfocus")
            focus.triggered.connect(lambda: self._set_focus(machine, status, stop=True))
        else:
            focus = menu.addAction("Hyperfocus")
            focus.setToolTip(
                "Test it: while it's free, retries go to it before any other "
                "machine, one at a time, for the next "
                f"{records.FOCUS_SECONDS // 3600} hours."
            )
            focus.triggered.connect(lambda: self._set_focus(machine, status))
        menu.addSeparator()
        nimby = health.blade.nimby
        if is_taken_off_here:
            back = menu.addAction("Put Back on the Farm")
            back.setToolTip("Un-nimby it, so Tractor sends it work again")
            back.triggered.connect(lambda: self._set_nimby(health, back_on=True))
        elif nimby:
            busy = menu.addAction("Put Back on the Farm")
            busy.setEnabled(False)
            busy.setToolTip(
                "Someone is using it, so it took itself off the farm; it goes back "
                "on by itself when they're done."
                if nimby.startswith("/local/")
                else "It was taken off the farm outside the Farm Doctor, so it's left "
                "as it is."
            )
        else:
            off = menu.addAction("Take Off the Farm (Nimby)")
            off.setToolTip("Nimby it, so Tractor sends it no new work")
            off.triggered.connect(lambda: self._set_nimby(health, back_on=False))

    def _ask(self, title: str, question: str) -> bool:
        if not self._admin:
            question += (
                "\n\nThis changes where the automatic retries send everyone's "
                "tasks, not just yours."
            )
        answer = QtWidgets.QMessageBox.warning(
            self._parent,
            title,
            question,
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
            QtWidgets.QMessageBox.No,
        )
        return answer == QtWidgets.QMessageBox.Yes

    def _fresh_start(self, machine: str) -> None:
        """Give `machine` a fresh start, for the doctor and this window."""
        if not self._ask(
            "Fresh Start",
            f"Give {machine} a fresh start?\n\nIts failures so far stop counting, "
            "so it's no longer flagged and retries stop avoiding it. Use this "
            "once it's fixed, as after rebooting it. If it fails tasks again, it "
            "will be flagged again.",
        ):
            return
        try:
            records.clear(self._paths, machine, self._user)
        except OSError as exc:
            self.message.emit(f"Couldn't give {machine} a fresh start: {exc}")
            return
        self.message.emit(
            f"Gave {machine} a fresh start. The doctor stops avoiding it from its "
            "next round."
        )
        self.changed.emit()

    def _set_focus(
        self, machine: str, status: dict[str, Any] | None, stop: bool = False
    ) -> None:
        """Put `machine` in hyperfocus, or with `stop`, take it out."""
        if not stop:
            acting = bool(
                status and records.is_running(status) and status.get("acting")
            )
            # Only the account running them can see how they run.
            caveat = (
                "\n\nThe automatic retries aren't retrying for real now, so "
                "nothing is sent to it until they are."
                if status is not None and not acting
                else ""
            )
            if not self._ask(
                "Hyperfocus",
                f"Hyperfocus on {machine}?\n\nWhile it's free, the automatic "
                "retries send it one task at a time, before any other machine, and "
                "stop avoiding it, so you can see whether it still fails. It ends "
                f"by itself in {records.FOCUS_SECONDS // 3600} hours. A task sent "
                "to it that can't start there within "
                f"{PIN_SECONDS // 60} minutes is freed to run anywhere.{caveat}",
            ):
                return
        try:
            records.focus(self._paths, machine, self._user, stop)
        except OSError as exc:
            self.message.emit(f"Couldn't change {machine}'s hyperfocus: {exc}")
            return
        self.message.emit(
            f"Stopped hyperfocus on {machine}."
            if stop
            else f"Hyperfocus on {machine}: from the doctor's next round, retries "
            "go to it first while it's free."
        )
        self.changed.emit()

    def _set_nimby(self, health: BladeHealth, back_on: bool) -> None:
        """Take the machine off the farm, or with `back_on`, put it back: only
        one taken off from here, as `add_actions` offers."""
        machine = health.blade.name
        if not back_on and not self._ask(
            "Take Off the Farm",
            f"Take {machine} off the farm?\n\nTractor nimbys it, so it gets no "
            "new work until it's put back, from this menu.",
        ):
            return
        doing = "Putting" if back_on else "Taking"
        where = "back on" if back_on else "off"
        client = self._login.client(
            self._parent, [], f"{doing} a machine {where} the farm"
        )
        if client is None:
            return
        self.message.emit(f"{doing} {machine} {where} the farm…")

        def change() -> None:
            if back_on:
                client.unnimby(health.blade)
            else:
                client.nimby(health.blade)
            records.note_nimby(self._paths, machine, self._user, undo=back_on)

        def changed(_: object) -> None:
            self.message.emit(
                f"Put {machine} back on the farm."
                if back_on
                else f"Took {machine} off the farm."
            )
            self.changed.emit()

        background.run(change, changed, self._failed)

    def _failed(self, exc: Exception) -> None:
        self._login.forget_if_refused(exc)
        self.message.emit(str(exc))
