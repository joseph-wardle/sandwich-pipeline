"""Logging in to Tractor, to change its jobs and blades."""

from __future__ import annotations

import logging
import os
import socket
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from env import Executables
from pipe.core.tractor import TRACTOR_ENGINE, Blade, FarmError, Job, LoginRefused

_logger = logging.getLogger(__name__)


def use_tractor_api() -> None:
    """Make the Tractor API importable, as `tractor.api` and `tractor.base`."""
    # The Tractor API ships with RenderMan, outside every venv.
    api = str(Executables.rmantree / "bin")
    if api not in sys.path:
        sys.path.append(api)


class Client:
    """Logged in to Tractor as `user`, for changing jobs and blades.

    Tractor gives each login a session, which only the computer that logged in
    may use. The client keeps it in a file readable only by this user and goes
    on using it for as long as the engine accepts it, so `password` is asked
    for only when there is no session, as after the engine restarts. It never
    logs out, as that would end the session it keeps.
    """

    def __init__(
        self,
        user: str,
        password: Callable[[], str],
        refused: Callable[[], None] | None = None,
    ) -> None:
        use_tractor_api()
        import tractor.base.EngineClient as engine_client

        host, _, port = TRACTOR_ENGINE.partition(":")
        self.user = user
        # How it last logged in, "session" or "password"; "" until it has.
        self.how = ""
        self._password = password
        # Called when Tractor refuses the password, before LoginRefused is raised.
        self._refused = refused
        self._errors = engine_client
        # Tractor's EngineClient, which ships untyped with RenderMan.
        self._engine: Any = engine_client.EngineClient(
            hostname=host,
            port=int(port or 80),
            user=user,
            sessionFilename=str(session_file(user)),
        )
        # The window changes jobs from more than one thread at once.
        self._lock = threading.Lock()

    def open(self) -> None:
        """Log in, reusing the kept session if the engine still accepts it.

        Raises:
            LoginRefused: Tractor refused the password.
            FarmError: The engine can't be reached.
        """
        with self._lock:
            self._open()

    def retry(self, jid: int, tids: list[int]) -> None:
        """Run the tasks again, or every errored task of the job when `tids` is empty."""
        if not tids:
            self._run(f"retry job {jid}", self._engine.retryAllErrorsInJob, jid)
        for tid in tids:
            self._run(
                f"retry task {tid} of job {jid}", self._engine.retryTask, jid, tid
            )

    def set_service(self, jid: int, cid: int, service: str) -> None:
        self._run(
            f"change the service key of command {cid} of job {jid}",
            self._engine.setCommandAttribute,
            jid,
            cid,
            "service",
            service,
        )

    def nimby(self, blade: Blade) -> None:
        """Take `blade` off the farm: Tractor sends it no new work."""
        self._run(
            f"take {blade.name} off the farm",
            self._engine.nimbyBlade,
            blade.name,
            blade.address,
        )

    def unnimby(self, blade: Blade) -> None:
        """Put `blade` back on the farm."""
        self._run(
            f"put {blade.name} back on the farm",
            self._engine.unnimbyBlade,
            blade.name,
            blade.address,
        )

    def archive(self, jobs: list[Job]) -> list[int]:
        """Stop and archive the jobs, returning the ids archived."""
        # Tractor names archiving a job "delete"; "undelete" restores it.
        return self._each(jobs, "archive", "archived", self._engine.deleteJob)

    def pause(self, jobs: list[Job], paused: bool = True) -> list[int]:
        """Pause the jobs, or resume them when `paused` is False, returning their ids.

        A paused job starts no new tasks; tasks already rendering finish."""
        if paused:
            return self._each(jobs, "pause", "paused", self._engine.pauseJob)
        return self._each(jobs, "resume", "resumed", self._engine.unpauseJob)

    def set_priority(self, jobs: list[Job], priority: float) -> list[int]:
        """Give the jobs `priority`, returning their ids. Higher runs sooner."""
        return self._each(
            jobs,
            "change the priority of",
            "changed",
            lambda jid: self._engine.setJobPriority(jid, priority),
        )

    def _each(
        self, jobs: list[Job], verb: str, done_word: str, act: Callable[[int], None]
    ) -> list[int]:
        """`act` on each job in turn, returning the ids acted on. If Tractor
        stops partway, the error says which jobs were already done."""
        acted: list[int] = []
        try:
            for job in jobs:
                self._run(f"{verb} job {job.jid}", act, job.jid)
                acted.append(job.jid)
        except FarmError as exc:
            if acted and not isinstance(exc, LoginRefused):
                done = ", ".join(map(str, acted))
                these = f"Job {done} was" if len(acted) == 1 else f"Jobs {done} were"
                raise FarmError(
                    f"{exc}. {these} {done_word} before it stopped."
                ) from exc
            raise
        return acted

    def _run(self, doing: str, act: Callable[..., None], *args: Any) -> None:
        with self._lock:
            self._open()
            try:
                act(*args)
                return
            except self._errors.TransactionError as exc:
                # The engine may have ended the session since it was checked. If
                # it did, log in again and try once more; if not, Tractor refused.
                if self._engine.canReuseSession():
                    raise FarmError(f"Tractor refused to {doing}: {exc}") from exc
                _logger.info("The Tractor session ended; logging in again to %s", doing)
            except self._errors.EngineClientError as exc:
                raise FarmError(f"Could not {doing}: {exc}") from exc
            self._log_in()
            try:
                act(*args)
            except self._errors.EngineClientError as exc:
                raise FarmError(f"Tractor refused to {doing}: {exc}") from exc

    def _open(self) -> None:
        if self._engine.isOpen():
            return
        # False, not an error, when the engine can't be reached.
        if self._engine.canReuseSession():
            self.how = "session"
        else:
            self._log_in()

    def _log_in(self) -> None:
        self._engine.setParam(password=self._password(), newSession=True)
        try:
            self._engine.open()
        except self._errors.OpenConnError as exc:
            if "Unable to log in" in str(exc):
                if self._refused is not None:
                    self._refused()
                raise LoginRefused(
                    f"Tractor refused the password for {self.user}."
                ) from exc
            raise FarmError(
                f"Could not reach Tractor at {TRACTOR_ENGINE} ({exc})."
            ) from exc
        except self._errors.EngineClientError as exc:
            raise FarmError(f"Could not log in to Tractor: {exc}") from exc
        finally:
            # Only the session is kept from here on.
            self._engine.setParam(newSession=False)
        self.how = "password"
        _logger.info("Logged in to Tractor as %s", self.user)


def session_file(user: str) -> Path:
    """Where `user`'s Tractor session on this computer is kept."""
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return config / "sandwich" / "tractor" / f"{user}@{socket.gethostname()}.session"


def forget_session(user: str) -> None:
    """Drop `user`'s kept session, so the next login sends the password."""
    session_file(user).unlink(missing_ok=True)
