"""Runs once per person, so anything an artist deletes stays deleted."""

from __future__ import annotations

import datetime
import logging
import platform
import shutil
from pathlib import Path

from pipe.core.util.paths import get_repo_root

log = logging.getLogger(__name__)

# The deploy, never a dev worktree.
_SHARED_SHELL = Path("/groups/sandwich/.pipeline/resources/shell")
_RESOURCES = get_repo_root() / "resources" / "shell"

# The lab's default .bashrc. We can't read it, only its size.
_LAB_DEFAULT_BASHRC_SIZE = 231
_BACKUP_SUFFIX = ".pre-sandwich"

_PROFILE = "Sandwich.profile"
_COLORSCHEME = "Sandwich.colorscheme"
_KONSOLE_GROUP = "[Desktop Entry]"
_KONSOLE_DEFAULT_KEY = "DefaultProfile="

_STUB = """\
# Written by the Sandwich pipeline. Yours to edit.{backup_note}
[ -f /etc/bashrc ] && . /etc/bashrc
[ -r {shared} ] && . {shared}
"""


def ensure_shell_config() -> None:
    if platform.system() != "Linux":
        return
    home = Path.home()
    marker = home / ".local" / "state" / "sandwich" / "shell-installed"
    if marker.exists():
        return
    try:
        written = [
            *_ensure_bashrc(home),
            *_ensure_konsole(home),
            *_ensure_fonts(home),
        ]
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(
            f"{datetime.datetime.now().isoformat(timespec='seconds')}\n"
            + "".join(f"{path}\n" for path in written)
        )
    except Exception:
        # Never block a launch. No marker, so the next one retries.
        log.exception(
            "Could not set up the terminal in %s; will retry next launch.", home
        )
        return
    log.info(
        "Set up the terminal: %s", ", ".join(map(str, written)) or "nothing missing"
    )


def _ensure_bashrc(home: Path) -> list[Path]:
    bashrc = home / ".bashrc"
    backup_note = ""
    if bashrc.exists():
        if bashrc.stat().st_size != _LAB_DEFAULT_BASHRC_SIZE:
            return []
        backup = bashrc.with_name(bashrc.name + _BACKUP_SUFFIX)
        shutil.copy2(bashrc, backup)
        backup_note = f"\n# Old one: {backup.name}"
    bashrc.write_text(
        _STUB.format(backup_note=backup_note, shared=_SHARED_SHELL / "bashrc")
    )
    return [bashrc]


def _ensure_konsole(home: Path) -> list[Path]:
    konsole_data = home / ".local" / "share" / "konsole"
    written = [
        _copy_if_absent(_RESOURCES / name, konsole_data / name)
        for name in (_PROFILE, _COLORSCHEME)
    ]
    konsolerc = home / ".config" / "konsolerc"
    if _set_default_profile(konsolerc):
        written.append(konsolerc)
    return [path for path in written if path]


def _set_default_profile(konsolerc: Path) -> bool:
    lines = konsolerc.read_text().splitlines() if konsolerc.exists() else []
    if any(line.startswith(_KONSOLE_DEFAULT_KEY) for line in lines):
        return False
    entry = _KONSOLE_DEFAULT_KEY + _PROFILE
    if _KONSOLE_GROUP in lines:
        lines.insert(lines.index(_KONSOLE_GROUP) + 1, entry)
    else:
        lines = [_KONSOLE_GROUP, entry, "", *lines]
    konsolerc.parent.mkdir(parents=True, exist_ok=True)
    konsolerc.write_text("\n".join(lines) + "\n")
    return True


def _ensure_fonts(home: Path) -> list[Path]:
    conf = home / ".config" / "fontconfig" / "conf.d" / "50-sandwich-fonts.conf"
    written = _copy_if_absent(_RESOURCES / "fonts.conf", conf)
    return [written] if written else []


def _copy_if_absent(source: Path, target: Path) -> Path | None:
    if target.exists():
        return None
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)
    return target
