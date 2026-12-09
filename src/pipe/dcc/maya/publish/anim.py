from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from collections.abc import Generator
    from typing import Any

    from pipe.core.shotgrid import Shot

import maya.cmds as mc

from pipe.core.publish import current_version, version_name
from pipe.core.struct.timeline import Timeline, preroll_warning
from pipe.core.ui import MessageDialog
from pipe.dcc.maya.playblast import AnimPlayblastDialog

from .anim_index import entries_to_json, index_key, read_anim_index, reindex
from .anim_lock import confirm_locked_republish
from .namespaces import namespace_of
from .rig_selection import PublishSelection, select_rigs_to_publish
from .usdchaser import ExportChaser, ExportChaserMode
from .version import VersionPublisher

log = logging.getLogger(__name__)

CACHE_SET = "anim_publish_set"


# Frames of preroll spent blending animated channels from their default values
# into the authored animation, so CFX sims warm up from a rig at the origin.
ORIGIN_TRANSITION = 4

_TRS_DEFAULTS: dict[str, float] = {
    "translateX": 0.0,
    "translateY": 0.0,
    "translateZ": 0.0,
    "rotateX": 0.0,
    "rotateY": 0.0,
    "rotateZ": 0.0,
    "scaleX": 1.0,
    "scaleY": 1.0,
    "scaleZ": 1.0,
}


class AnimPublisher(VersionPublisher):
    _PUBLISH_KIND = "anim"

    _shot: Shot
    _shot_code: str
    _timeline: Timeline
    _init_success: bool
    _selection: PublishSelection
    _previous: str

    def __init__(self) -> None:
        super().__init__(use_sg_entity=False)

        shot_codes = mc.fileInfo("code", query=True)
        if not shot_codes:
            MessageDialog(
                self._window,
                "Could not detect which shot this scene belongs to. Animation "
                "can only be published from a shot file created through the "
                "pipeline.",
                "Cannot Publish Animation",
            ).exec_()
            self._init_success = False
            return

        self._shot_code = shot_codes[0]
        self._shot = self._conn.get_shot(code=self._shot_code)
        self._timeline = Timeline.from_shot(self._shot)
        self._init_success = True

    def _choose(self) -> bool:
        if not self._init_success:
            return False

        # First: a locked sequence has nothing to ask the artist about.
        if not confirm_locked_republish(
            parent=self._window,
            sequence_code=self._shot.sequence.code if self._shot.sequence else None,
            shot_code=self._shot_code,
        ):
            return False

        cache_sets = mc.ls("::" + CACHE_SET, sets=True)
        if not cache_sets:
            MessageDialog(
                self._window,
                f"No '{CACHE_SET}' set found in this scene. Animation is "
                "exported from that set — reference at least one character "
                "rig before publishing.",
                "Cannot Publish Animation",
            ).exec_()
            return False

        selection = select_rigs_to_publish(
            self._window, cache_sets, self._shot, self._timeline
        )
        if selection is None:
            return False

        self._selection = selection
        self._target = selection.target
        self._choice = selection.choice
        previous = current_version(selection.target.current)
        self._previous = (
            "the previous version" if previous is None else version_name(previous)
        )
        return True

    def _mayausd_export_and_finalize(self) -> None:
        exporting = self._selection.sets_to_export
        if not exporting:
            # Only removing rigs
            reindex(
                self._target.current, self._publish_path, self._selection.anims_to_keep
            )
            return

        mc.select(*exporting, replace=True)
        # The origin keys exist only while the export runs: the scene is saved
        # before this, and the undo on exit hands the artist their scene back
        # unchanged.
        with _origin_keyframes(self._timeline.preroll):
            super()._mayausd_export_and_finalize()

    def _get_mayausd_kwargs(self) -> dict[str, Any]:
        return {
            "chaser": [ExportChaser.ID],
            "chaserArgs": [
                (ExportChaser.ID, "mode", ExportChaserMode.ANIM),
                (ExportChaser.ID, "timeline", self._timeline.to_json()),
                (
                    ExportChaser.ID,
                    "keep",
                    entries_to_json(self._selection.anims_to_keep),
                ),
            ],
            "exportColorSets": False,
            "exportComponentTags": False,
            "exportUVs": False,
            "shadingMode": "none",
            "exportMaterials": False,
            "frameRange": (
                self._timeline.preroll,
                self._timeline.end,
            ),
            "frameStride": 1.0 / self._shot.substeps,
            "stripNamespaces": False,
        }

    def _detail(self) -> str:
        # Read inside the announcement's parentheses: "(v006, yoon, removed chubby)".
        rigs = ", ".join(
            [namespace_of(cache_set) for cache_set in self._selection.sets_to_export]
            + [f"removed {entry.name}" for entry in self._selection.anims_to_remove]
        )
        warning = preroll_warning(self._shot)
        return f"{rigs}\n{warning}" if warning else rigs

    def _warnings(self) -> list[str]:
        warnings: list[str] = []
        if preroll := preroll_warning(self._shot):
            warnings.append(preroll)
        if kept := self._selection.anims_to_keep:
            warnings.append(
                "Kept from the previous publish:\n"
                + "\n".join(f"    • {entry.name}" for entry in kept)
            )
        if removed := self._selection.anims_to_remove:
            warnings.append(
                "Removed from the shot:\n"
                + "\n".join(f"    • {entry.name}" for entry in removed)
                + f"\nTo bring them back, make {self._previous} current in "
                "Version History."
            )

        exported = {
            index_key(namespace_of(cache_set))
            for cache_set in self._selection.sets_to_export
        }
        if unbound := [
            key
            for key, entry in read_anim_index(self._target.current).items()
            if entry.rig is None and key in exported
        ]:
            warnings.append(
                "No rig asset matched these, so downstream will see their "
                "animation with no materials or CFX:\n"
                + "\n".join(f"    • {key}" for key in unbound)
            )
        return warnings

    def _open_playblast(self, description: str) -> None:
        AnimPlayblastDialog(self._window, description).show()


@contextmanager
def _origin_keyframes(start_frame: int) -> Generator[None, None, None]:
    """Temporarily key animated TRS channels to their defaults at the start of
    preroll. Every edit lands in one undo chunk that is unwound on exit, so the
    export sees the origin transition and the artist's scene keeps none of it.
    """
    channels = _keyed_trs_channels()
    if not channels:
        # Nothing to key — and undoing an empty chunk would eat the artist's
        # previous edit instead of ours.
        yield
        return

    undo_was_on = mc.undoInfo(query=True, state=True)
    if not undo_was_on:
        mc.undoInfo(state=True)

    mc.undoInfo(openChunk=True, chunkName="animPublishOriginKeys")
    try:
        _key_origin_transition(channels, start_frame)
        yield
    finally:
        mc.undoInfo(closeChunk=True)
        mc.undo()
        if not undo_was_on:
            mc.undoInfo(state=False)


def _keyed_trs_channels() -> list[tuple[str, float]]:
    """TRS plugs driven by time-based anim curves, with their default values."""

    channels: list[tuple[str, float]] = []
    for node in mc.ls(dagObjects=True, type="transform"):
        if not mc.keyframe(node, query=True, name=True):
            continue
        for attr, default in _TRS_DEFAULTS.items():
            curves = cast(
                "list[str]", mc.keyframe(f"{node}.{attr}", query=True, name=True) or []
            )
            if any(
                cast("str", mc.nodeType(c)).startswith("animCurveT") for c in curves
            ):
                channels.append((f"{node}.{attr}", default))
    log.debug("Origin transition: %d keyed TRS channels", len(channels))
    return channels


def _key_origin_transition(channels: list[tuple[str, float]], start_frame: int) -> None:
    for plug, default in channels:
        mc.setKeyframe(plug, time=start_frame + ORIGIN_TRANSITION, insert=True)
        mc.setKeyframe(plug, time=start_frame, value=default)
