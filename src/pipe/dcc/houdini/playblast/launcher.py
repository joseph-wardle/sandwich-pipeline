"""Launch flow for the Houdini playblast: dialog → flipbook render → viewer."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

import hou

from pipe.core.playblast.viewer import open_viewer
from pipe.core.shotgrid import Shot, ShotGrid
from pipe.core.struct.timeline import HANDLE_DURATION, head_handle
from pipe.core.ui import MessageDialog
from pipe.dcc.houdini import runtime
from pipe.dcc.houdini.playblast.dialog import HPlayblastDialog
from pipe.dcc.houdini.playblast.playblaster import HPlayblaster

log = logging.getLogger(__name__)

if TYPE_CHECKING:
    from Qt import QtWidgets

SHOT_CODE_FALLBACK_PATTERN = re.compile(r"[A-Za-z]+_\d{3}(?:_[A-Za-z0-9]+)*")


def launch_playblast(description: str = "") -> None:
    """`description` is what the ShotGrid Version's description starts as."""
    if runtime.is_headless():
        MessageDialog(None, "Playblast requires the Houdini UI.", "Playblast").exec_()
        return

    parent = runtime.get_main_qt_window()
    conn = _resolve_connection_or_report(parent)
    if conn is None:
        return

    dialog = HPlayblastDialog(parent, conn, _resolve_shot_code(), description)
    if not dialog.exec_():
        return

    try:
        shot = _resolve_source_shot(dialog)
    except Exception as exc:
        log.exception("Playblast config generation failed")
        MessageDialog(
            parent,
            f"Could not generate playblast settings.\n\n{exc}",
            "Playblast Error",
        ).exec_()
        return

    custom = dialog.selected_source_mode == "custom"
    camera_path = dialog.custom_camera_path if custom else None
    # Editorial conforms shot playblasts with tails; a custom range has none.
    tails = (0, 0) if custom else (head_handle(shot.frame_range[0]), HANDLE_DURATION)
    playblaster = HPlayblaster().configure(
        shot, tails=tails, camera_path=camera_path, color_scheme=dialog.color_scheme
    )
    try:
        clips = playblaster.playblast()
    except Exception as exc:
        log.exception("Playblast export failed")
        MessageDialog(parent, f"Playblast failed.\n\n{exc}", "Playblast Error").exec_()
        return

    if not clips:
        MessageDialog(parent, "Nothing was rendered.", "Playblast").exec_()
        return

    open_viewer([dialog.routed_clip(clip) for clip in clips], parent=parent)


def _resolve_connection_or_report(parent: QtWidgets.QWidget | None) -> ShotGrid | None:
    # env_sg holds gitignored production credentials; import lazily so
    # importing this module never requires them.
    from env_sg import DB_Config

    try:
        return ShotGrid.connect(DB_Config)
    except Exception as exc:
        log.error("ShotGrid connection failed: %s", exc, exc_info=True)
        MessageDialog(parent, "Could not connect to ShotGrid.", "Playblast").exec_()
        return None


def _resolve_source_shot(dialog: HPlayblastDialog) -> Shot:
    if dialog.selected_source_mode == "custom":
        cut_in, cut_out = dialog.custom_frame_range
        if cut_out < cut_in:
            cut_out = cut_in
        return Shot(id=0, code=dialog.custom_shot_code, cut_in=cut_in, cut_out=cut_out)

    shot = dialog.shot
    if shot is None:
        raise ValueError(
            "No shot context was found for Shot Playblast. Switch to Custom "
            "Playblast or open a pipeline shot scene."
        )
    return shot


def _resolve_shot_code() -> str | None:
    try:
        shot_path = hou.contextOption("SHOT")
    except Exception:
        shot_path = None

    shot_code_from_context = _shot_code_from_context_option(shot_path)
    if shot_code_from_context:
        return shot_code_from_context

    try:
        hip_path = Path(hou.hipFile.path())
    except Exception:
        return None

    shot_code_from_path = _shot_code_from_hip_path(hip_path)
    if shot_code_from_path:
        return shot_code_from_path

    return None


def _shot_code_from_context_option(shot_path: Any) -> str | None:
    if not isinstance(shot_path, (str, Path)):
        return None

    context_token = str(shot_path).strip()
    if not context_token:
        return None

    try:
        candidate = Path(context_token).name.strip()
    except Exception:
        return None

    if candidate and SHOT_CODE_FALLBACK_PATTERN.fullmatch(candidate):
        return candidate
    return None


def _shot_code_from_hip_path(hip_path: Path) -> str | None:
    path_parts = list(hip_path.parts)
    for index, part in enumerate(path_parts[:-1]):
        if part.lower() != "shot":
            continue
        candidate = str(path_parts[index + 1]).strip()
        if SHOT_CODE_FALLBACK_PATTERN.fullmatch(candidate):
            return candidate

    for part in path_parts:
        candidate = str(part).strip()
        if SHOT_CODE_FALLBACK_PATTERN.fullmatch(candidate):
            return candidate

    return None
