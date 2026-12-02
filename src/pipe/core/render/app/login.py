"""The window's Tractor login, which changing jobs and machines needs."""

from __future__ import annotations

import getpass
import logging
import shutil
import subprocess

from Qt import QtCore, QtWidgets

from pipe.core import tractor
from pipe.core.render.app import widgets
from pipe.core.tractor.client import Client, forget_session

SECRET_TOOL = "secret-tool"
_SERVICE = ("service", "sandwich-render-network-tractor")
_LABEL = "Tractor login (Rancher)"
_USER_KEY = "tractor/user"
_TIMEOUT_SECONDS = 60

log = logging.getLogger(__name__)


def _load() -> tuple[str, str] | None:
    """The remembered (user, password), or None when there is none to use."""
    user = str(widgets.settings().value(_USER_KEY, "") or "")
    if not user:
        return None
    password = _secret_tool("lookup", *_SERVICE, "user", user)
    return (user, password) if password else None


def _save(user: str, password: str) -> bool:
    """Remember the login; False when there is no keyring to keep it in."""
    if (
        _secret_tool(
            "store", f"--label={_LABEL}", *_SERVICE, "user", user, stdin=password
        )
        is None
    ):
        return False
    widgets.settings().setValue(_USER_KEY, user)
    return True


def _forget_remembered() -> None:
    settings = widgets.settings()
    if user := str(settings.value(_USER_KEY, "") or ""):
        _secret_tool("clear", *_SERVICE, "user", user)
    settings.remove(_USER_KEY)


def remembered_user() -> str:
    return str(widgets.settings().value(_USER_KEY, "") or "")


class LoginDialog(QtWidgets.QDialog):
    """Asks for the Tractor login that retrying and archiving need."""

    def __init__(
        self, parent: QtWidgets.QWidget, owners: list[str], doing: str
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Tractor Login")
        self._user = QtWidgets.QLineEdit(remembered_user() or getpass.getuser())
        self._remember = QtWidgets.QCheckBox("Remember for this user")
        self._remember.setChecked(True)
        self._remember.setToolTip(
            "Keep the password in your desktop keyring, encrypted and unlocked by "
            "your login. Forget Login on the Farm tab removes it."
        )
        self._password = QtWidgets.QLineEdit()
        self._password.setEchoMode(QtWidgets.QLineEdit.Password)
        note = QtWidgets.QLabel(
            f"{doing} needs the Tractor login of the jobs' owner ({', '.join(owners)}) "
            "or of a Tractor administrator."
            if owners
            else f"{doing} needs your Tractor login."
        )
        note.setWordWrap(True)
        form = QtWidgets.QFormLayout()
        form.addRow("User", self._user)
        form.addRow("Password", self._password)
        form.addRow("", self._remember)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(note)
        layout.addLayout(form)
        layout.addWidget(buttons)
        self._password.setFocus()

    def login(self) -> tuple[str, str]:
        return self._user.text().strip(), self._password.text()

    def remember(self) -> bool:
        return self._remember.isChecked()


class TractorLogin(QtCore.QObject):
    """The Tractor login for changing jobs and machines, kept while the window
    is open. `changed` follows a login given, forgotten or refused; `note` says
    something the artist should know about it."""

    changed = QtCore.Signal()
    note = QtCore.Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self._client: Client | None = None

    def client(
        self, parent: QtWidgets.QWidget, owners: list[str], doing: str
    ) -> Client | None:
        """The client to use: this window's, else one for the remembered login,
        else for one asked for; None if the artist cancels."""
        if self._client is None:
            # Read only when needed: the keyring may ask to be unlocked.
            login = _load() or self._ask(parent, owners, doing)
            if login is None:
                return None
            user, password = login
            self._client = Client(user, lambda: password)
            self.changed.emit()
        return self._client

    def user(self) -> str | None:
        return self._client.user if self._client else remembered_user()

    def forget(self) -> None:
        if user := self.user():
            forget_session(user)
        self._client = None
        _forget_remembered()
        self.changed.emit()

    def forget_if_refused(self, exc: Exception) -> None:
        """After Tractor refused the password, ask again next time rather than
        repeat it, which also drops a remembered one, as after a password change."""
        if isinstance(exc, tractor.LoginRefused):
            self.forget()

    def _ask(
        self, parent: QtWidgets.QWidget, owners: list[str], doing: str
    ) -> tuple[str, str] | None:
        dialog = LoginDialog(parent, owners, doing)
        if not dialog.exec_():
            return None
        login = dialog.login()
        if dialog.remember() and not _save(*login):
            self.note.emit(
                "No keyring on this computer, so the login lasts until the window closes"
            )
        return login


_SHARED: TractorLogin | None = None


def shared_login() -> TractorLogin:
    """The window's one Tractor login, shared by every tab that needs it."""
    global _SHARED
    if _SHARED is None:
        _SHARED = TractorLogin()
    return _SHARED


def _secret_tool(*args: str, stdin: str | None = None) -> str | None:
    """`secret-tool`'s output, or None when it isn't there or fails."""
    if shutil.which(SECRET_TOOL) is None:
        log.info(
            "No %s, so the Tractor login is kept for this session only", SECRET_TOOL
        )
        return None
    try:
        done = subprocess.run(
            [SECRET_TOOL, *args],
            input=stdin,
            capture_output=True,
            text=True,
            timeout=_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        log.warning("%s %s failed", SECRET_TOOL, args[0], exc_info=True)
        return None
    if done.returncode != 0:
        # Also how lookup says it has nothing; only a store failure matters.
        if args[0] != "lookup":
            log.warning("%s %s failed: %s", SECRET_TOOL, args[0], done.stderr.strip())
        return None
    return done.stdout
