"""Previs workspace-file operations: create a file, migrate a legacy one, branch one.

The next version of a file is Maya's File > Increment & Save; nothing here makes one.

Problems an artist can fix are raised as PrevisFileError.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING

import maya.cmds as mc

from pipe.core.previs import mutate_manifest, naming, workspace_files
from pipe.core.shotgrid import is_previs_shot_code
from pipe.core.util.paths import get_previs_path

from . import state
from .state import PrevisState

if TYPE_CHECKING:
    from pipe.core.shotgrid import SGEntity

    from .file_manager import MPrevisFileManager
    from pipe.core.previs.model import SequenceManifest

log = logging.getLogger(__name__)

_FIRST_VERSION = 1


class PrevisFileError(Exception):
    """A failure an artist can act on; its message is safe to show in a dialog."""


def sequence_code() -> str | None:
    """The previs sequence the open scene belongs to (`A_previs`), or None."""
    raw = mc.fileInfo("code", query=True)
    code = raw[0] if isinstance(raw, (list, tuple)) and raw else raw
    if not isinstance(code, str) or not is_previs_shot_code(code):
        return None
    return code


def new_file(manager: MPrevisFileManager, entity: SGEntity, label: str) -> str:
    """Create a fresh workspace file at v001 of a new label stream; return its name."""
    sequence = entity.code or ""
    canonical, filename, path = _claim_first_version(
        sequence, label, "Open it and use File > Increment & Save to keep going."
    )

    # Scene first, manifest second: if the Maya build fails, no phantom lineage
    # entry is left behind pointing at a file that was never written.
    manager._setup_file(path, entity)
    mutate_manifest(
        sequence,
        lambda m: m.register_file(
            filename,
            canonical,
            _FIRST_VERSION,
            None,
            created_at=state.utcnow_iso(),
        ),
    )
    log.info("Created previs workspace %s in sequence %s.", filename, sequence)
    return filename


def migrate_legacy(
    manager: MPrevisFileManager, entity: SGEntity, source: Path, label: str
) -> str:
    """Bring a pre-pipeline previs scene into `entity`'s sequence; return its name."""
    sequence = entity.code or ""
    if not source.is_file():
        raise PrevisFileError(
            f"{source.name} is not there any more. Pick another file."
        )
    canonical, filename, path = _claim_first_version(
        sequence, label, "Give the migrated file a different label."
    )

    try:
        manager._setup_migrated_file(path, entity, source)
    except RuntimeError as exc:
        # A legacy scene can refuse to open — a plugin it needs is absent, or the
        # file is damaged. Maya says so in the script editor; the artist gets a
        # sentence and their file back untouched.
        log.exception("Could not open legacy previs scene %s.", source)
        raise PrevisFileError(
            f"Maya could not open {source.name}, so nothing was migrated. "
            "Check the Script Editor for what it was missing."
        ) from exc
    mutate_manifest(
        sequence,
        lambda m: m.register_file(
            filename,
            canonical,
            _FIRST_VERSION,
            None,
            note=f"migrated from {source.name}",
            created_at=state.utcnow_iso(),
        ),
    )
    log.info("Migrated %s to %s in sequence %s.", source, filename, sequence)
    return filename


def _claim_first_version(
    sequence: str, label: str, advice: str
) -> tuple[str, str, Path]:
    """The label, filename, and path a new label's v001 takes, if the label is free."""
    canonical = _normalized_label(label)
    if _label_on_disk(sequence, canonical):
        raise PrevisFileError(
            f"A {canonical!r} file already exists in this sequence. {advice}"
        )
    filename = naming.workspace_filename(sequence, canonical, _FIRST_VERSION)
    return canonical, filename, get_previs_path() / sequence / filename


def _label_on_disk(sequence: str, label: str) -> bool:
    return any(
        (parsed := naming.parse_workspace_filename(name)) is not None
        and parsed[0] == label
        for name in workspace_files(sequence)
    )


def branch_current(new_label: str, note: str = "") -> str:
    """Save the open workspace, then Save-As it as v001 of a new label.

    Saves the current file first, so the parent on disk holds the latest work.
    Returns the new filename.
    """
    current = _require_open_scene()
    sequence = _require_sequence_code()
    label, new_filename, new_path = _claim_first_version(
        sequence, new_label, "Pick another label."
    )
    # The branch is a copy of the open scene, so it starts with the same shots.
    codes = [
        shot.code for shot in (state.read_state() or PrevisState()).shots if shot.code
    ]

    _save_current_then_branch(new_path)

    def _register(m: SequenceManifest) -> None:
        m.register_file(
            new_filename,
            label,
            _FIRST_VERSION,
            current.name,
            note=note,
            created_at=state.utcnow_iso(),
        )
        m.set_membership(new_filename, codes)

    mutate_manifest(sequence, _register)
    log.info("Branched %s -> %s in sequence %s.", current.name, new_filename, sequence)
    return new_filename


def _require_sequence_code() -> str:
    code = sequence_code()
    if code is None:
        raise PrevisFileError(
            "This scene is not stamped with a previs sequence, so a branch would "
            "have no sequence to belong to. Open it through Open Previs in the shelf."
        )
    return code


def _normalized_label(label: str) -> str:
    """Canonicalize label, re-raising any error as an artist-facing PrevisFileError."""
    try:
        return naming.normalize_label(label)
    except ValueError as exc:
        raise PrevisFileError(str(exc)) from exc


def _require_open_scene() -> Path:
    scene = mc.file(query=True, sceneName=True)
    if not isinstance(scene, str) or not scene:
        raise PrevisFileError("Open and save a previs file before branching.")
    return Path(scene)


def _save_current_then_branch(new_path: Path) -> None:
    mc.file(save=True, force=True)
    mc.file(rename=str(new_path))
    mc.file(save=True, force=True)


__all__ = [
    "PrevisFileError",
    "branch_current",
    "migrate_legacy",
    "new_file",
    "sequence_code",
]
