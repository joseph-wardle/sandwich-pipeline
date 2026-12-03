"""The Load button of the BrushCardScene group (`toolsets/brush_card_scene.nk`).

FLO is loaded twice, from one pinned version. Its set dressing rides along
with the sets, which go where Houdini puts them (`/sets/<name>`) and are scaled
from meters to cm. Its camera edits are converted by `flo_camera` and stored in
the `flo_camera` GeoScript over the published camera, which is left in cm.
"""

from __future__ import annotations

from pathlib import Path

import nuke

import flo_camera
from pipe.core.publish import current_version, version_layer_path, version_name
from pipe.core.shot import current_layer_path
from pipe.core.util.paths import get_production_path

SET_SLOTS = 3
FLO = "flo"
CAM = "cam"
FLO_CAMERA = "flo_camera"


def shot_code_from_script() -> str | None:
    """`<prod>/shot/<code>/comp/<file>.nk` -> `<code>`."""
    parts = Path(nuke.root().name()).parts
    if "shot" in parts and len(parts) > parts.index("shot") + 1:
        return parts[parts.index("shot") + 1]
    return None


def set_layers(code: str) -> list[Path]:
    from env_sg import DB_Config

    from pipe.core import sets
    from pipe.core.shotgrid import ShotGrid

    shot = ShotGrid.connect(DB_Config).get_shot(code=code)
    return [sets.current_layer_path(set.name) for set in shot.sets or []]


def _this_group() -> nuke.Group:
    node = nuke.thisNode()
    if not isinstance(node, nuke.Group):
        raise TypeError(
            f"BrushCardScene callback ran on {node.Class()} {node.name()!r}"
        )
    return node


def load() -> None:
    """Fill the camera, FLO and set paths, and tell the artist what is missing.

    A failed ShotGrid lookup leaves the set paths alone, so ones typed in by
    hand are kept.
    """
    from pipe.core.shotgrid import ShotGridError

    node = _this_group()
    code = node["shot"].value() or shot_code_from_script()
    if not code:
        nuke.message(
            f"{node.Class()}: save the script in a shot folder or fill in 'shot'."
        )
        return
    node["shot"].setValue(code)

    shot_dir = get_production_path() / "shot" / code
    problems = [_load_camera(node, shot_dir, code), _load_flo(node, shot_dir, code)]
    try:
        layers = set_layers(code)
    except ShotGridError as exc:
        problems.append(
            f"Couldn't look up {code}'s sets in ShotGrid, so the set paths were "
            f"left as they were. Fill them in by hand.\n\n{exc}"
        )
    else:
        problems += _load_sets(node, code, layers)

    found = [p for p in problems if p]
    if found:
        nuke.message(f"{node.Class()} ({code}):\n\n" + "\n\n".join(found))


def _load_camera(node: nuke.Node, shot_dir: Path, code: str) -> str | None:
    camera = current_layer_path(shot_dir, "cam")
    node["cam_file"].setValue(camera.as_posix())
    if not camera.is_file():
        return f"No camera has been published for {code}:\n{camera}"
    return None


def _load_flo(node: nuke.Group, shot_dir: Path, code: str) -> str | None:
    """Pin FLO's current version, and convert its camera edits from it."""
    current = current_layer_path(shot_dir, FLO)
    version = current_version(current) if current.is_file() else None
    pinned = version_layer_path(current, version) if version is not None else None
    node["flo_file"].setValue(pinned.as_posix() if pinned else "")
    # A GeoImport of a version layer with no prims fails the render.
    node["flo_empty"].setValue(pinned is not None and not _has_prims(pinned))
    _set_flo_camera(node, pinned)
    if pinned is None:
        return f"No FLO has been published for {code}, so the camera and sets are as published."
    return None


def _has_prims(layer_path: Path) -> bool:
    from pxr import Sdf

    layer = Sdf.Layer.FindOrOpen(layer_path.as_posix())
    return bool(layer and layer.rootPrims)


def _set_flo_camera(node: nuke.Group, flo: Path | None) -> None:
    text = (
        flo_camera.camera_layer_text(flo.as_posix()) if flo else flo_camera.EMPTY_LAYER
    )
    _internal(node, FLO_CAMERA)["usd_source"].fromScript(text)
    # Camera1 doesn't recook for a GeoScript edit once it has a camera, so a
    # second Load in a session would keep the old one; reloading cam does it.
    reload = _internal(node, CAM)["reload"]
    if isinstance(reload, nuke.Script_Knob):
        reload.execute()


def _internal(group: nuke.Group, name: str) -> nuke.Node:
    node = group.node(name)
    if node is None:
        raise RuntimeError(
            f"{group.name()} has no '{name}' node. Paste a new BrushCardScene."
        )
    return node


def _load_sets(node: nuke.Node, code: str, layers: list[Path]) -> list[str]:
    problems: list[str] = []
    # An empty slot renders; a missing file fails the render.
    published = [layer for layer in layers if layer.is_file()]
    for layer in layers:
        if layer not in published:
            problems.append(f"Set not published yet, skipped:\n{layer}")
    if not layers:
        problems.append(
            f"ShotGrid has no sets linked to {code}. Fill in the set paths by hand."
        )
    if len(published) > SET_SLOTS:
        skipped = "\n".join(p.as_posix() for p in published[SET_SLOTS:])
        problems.append(
            f"{code} has {len(published)} sets; only the first {SET_SLOTS} "
            f"were loaded. Skipped:\n{skipped}"
        )
    for i in range(SET_SLOTS):
        path = published[i].as_posix() if i < len(published) else ""
        node[f"set_file{i + 1}"].setValue(path)
    return problems


def newer_flo(node: nuke.Node) -> str | None:
    """The FLO version published since the last Load, if any."""
    pinned = node["flo_file"].value()
    if not pinned:
        return None
    pinned_path = Path(pinned)
    # <publish>/v003/flo.usd -> <publish>/flo.usd
    current = pinned_path.parent.parent / pinned_path.name
    loaded = pinned_path.parent.name
    latest = current_version(current) if current.is_file() else None
    if latest is None or version_name(latest) == loaded:
        return None
    return version_name(latest)


def check_flo() -> None:
    """On opening a comp, say if the loaded FLO is out of date."""
    node = nuke.thisNode()
    if not nuke.GUI:
        return
    newer = newer_flo(node)
    if newer:
        loaded = Path(node["flo_file"].value()).parent.name
        nuke.message(
            f"{node.name()}: FLO {newer} has been published since {loaded} was "
            "loaded. Press Load to update the camera and set dressing."
        )
