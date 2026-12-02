"""The doctor's Tractor login, from a password file only its user can read.

`python -m pipe.core.farm_doctor login` writes the file. The doctor sends the
password only when its kept session has ended (see `tractor.client.Client`), and
never sends one Tractor refused again until the file changes, so a password
changed elsewhere can't lock the account by being retried every round.
"""

from __future__ import annotations

import getpass
import os
import stat

from pipe.core.farm_doctor.records import Paths
from pipe.core.tractor import FarmError, LoginRefused
from pipe.core.tractor.client import Client

_LOGIN_COMMAND = "python -m pipe.core.farm_doctor login"


def client(paths: Paths, user: str | None = None) -> Client:
    """A Tractor client for `user`, the current one by default, that logs in
    with the password file when it must."""
    user = user or getpass.getuser()

    def password() -> str:
        secret = _password(paths)
        if secret is None:
            raise FarmError(
                f"The doctor has no Tractor login. Run `{_LOGIN_COMMAND}` to save "
                f"one for {user}."
            )
        if _refused(paths):
            raise LoginRefused(
                "Tractor refused the doctor's saved password, so it won't try it "
                f"again. Run `{_LOGIN_COMMAND}` to save the new one."
            )
        return secret

    return Client(user, password, refused=lambda: _mark_refused(paths))


def save_password(paths: Paths, password: str) -> None:
    """Keep `password` in the password file, readable only by this user."""
    paths.config.mkdir(parents=True, exist_ok=True)
    paths.config.chmod(0o700)
    temporary = paths.password.with_suffix(".tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as file:
        file.write(password + "\n")
    temporary.replace(paths.password)
    # A new password may be tried, even if the last was refused.
    paths.refused.unlink(missing_ok=True)


def _password(paths: Paths) -> str | None:
    """The saved password, or None when there is none or it is unsafe to use."""
    try:
        info = paths.password.stat()
    except FileNotFoundError:
        return None
    if info.st_uid != os.getuid() or info.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise FarmError(
            f"The doctor's password file, {paths.password}, can be read by others, so "
            f"it wasn't used. Run `chmod 600 {paths.password}`, or save it again."
        )
    # Only the newline the file ends with: a password may end in spaces.
    return paths.password.read_text(encoding="utf-8").removesuffix("\n") or None


def _refused(paths: Paths) -> bool:
    """Tractor refused the password file as it is now."""
    try:
        refused = paths.refused.read_text(encoding="utf-8").strip()
        return refused == str(paths.password.stat().st_mtime_ns)
    except OSError:
        return False


def _mark_refused(paths: Paths) -> None:
    paths.refused.write_text(str(paths.password.stat().st_mtime_ns), encoding="utf-8")
