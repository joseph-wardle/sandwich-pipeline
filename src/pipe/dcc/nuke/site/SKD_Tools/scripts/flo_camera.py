"""Converts the FLO layer's shot camera edits from Houdini's meters to Nuke's cm.

Houdini's load layers node scales /cameras by 0.01 (`scene_scale`), so the shot
is in meters, and adds `xformOp:transform:xform1`, a x100 scale, to the camera
so its own frame stays the published cm one. FLO is authored on top of that:
its shotCam lists `xform1` in xformOpOrder without a value, the ops it adds after
it are in meters, and its lens values are in tenths of a meter.

Nuke reads the published cm camera with no scale, so this drops `xform1`,
multiplies the translation of every op after it by 100 (the same as scaling
by 0.01 around the op and 100 back), and multiplies the lens lengths by 100.

The result is a small override layer that `brush_card_rig.load()` stores in the
BrushCardScene's `flo_camera` GeoScript, so a saved comp renders without this
module. A GeoPython node can't do this live: on a fresh cook its stage is
empty, so its edits are silently dropped from the render.
"""

from __future__ import annotations

from pxr import Gf, Sdf, Usd

CAMERA = "/cameras/shotCam"
HOUDINI_UNSCALE_OP = "xformOp:transform:xform1"
TO_CM = 100.0
# In tenths of a scene unit, or plain scene units; either way they scale.
LENGTH_ATTRS = frozenset(
    {
        "clippingRange",
        "focalLength",
        "focusDistance",
        "horizontalAperture",
        "horizontalApertureOffset",
        "verticalAperture",
        "verticalApertureOffset",
    }
)
XFORM_OP_ORDER = "xformOpOrder"
EMPTY_LAYER = "#usda 1.0\n"


def flo_stage(flo_path: str) -> Usd.Stage | None:
    """FLO on its own, composed only as far as the shot camera.

    Hold on to the stage while using its prims: they expire with it.
    """
    if not flo_path:
        return None
    return Usd.Stage.OpenMasked(
        flo_path, Usd.StagePopulationMask([Sdf.Path(CAMERA)]), Usd.Stage.LoadNone
    )


def converted_order(order: list[str]) -> tuple[list[str], set[str]]:
    """xformOpOrder without `xform1`, and the ops that were after it, in meters."""
    if HOUDINI_UNSCALE_OP not in order:
        return list(order), set()
    index = order.index(HOUDINI_UNSCALE_OP)
    return [op for op in order if op != HOUDINI_UNSCALE_OP], set(order[index + 1 :])


def to_cm(name: str, value, meter_ops: set[str]):
    if name in meter_ops:
        if isinstance(value, Gf.Matrix4d):
            # S(0.01) * M * S(100) keeps the rotation and scales the translation.
            m = Gf.Matrix4d(value)
            m.SetTranslateOnly(value.ExtractTranslation() * TO_CM)
            return m
        if name.split(":")[1] == "translate":
            return value * TO_CM
    if name in LENGTH_ATTRS:
        return value * TO_CM
    return value


def camera_layer(flo_path: str) -> Sdf.Layer | None:
    """FLO's shotCam opinions in cm, or None if FLO doesn't touch the camera."""
    flo_only = flo_stage(flo_path)
    flo = flo_only.GetPrimAtPath(CAMERA) if flo_only else None
    if not flo:
        return None

    layer = Sdf.Layer.CreateAnonymous(".usda")
    out = Usd.Stage.Open(layer)
    camera = out.OverridePrim(CAMERA)
    order = flo.GetAttribute(XFORM_OP_ORDER).Get() or []
    new_order, meter_ops = converted_order(list(order))

    for source in flo.GetAuthoredAttributes():
        name = source.GetName()
        times = source.GetTimeSamples()
        if not times and not source.HasAuthoredValue():
            continue
        target = camera.CreateAttribute(
            name, source.GetTypeName(), False, source.GetVariability()
        )
        if name == XFORM_OP_ORDER:
            target.Set(new_order)
        elif times:
            for time in times:
                target.Set(to_cm(name, source.Get(time), meter_ops), time)
        else:
            target.Set(to_cm(name, source.Get(), meter_ops))
    return layer


def camera_layer_text(flo_path: str) -> str:
    """`camera_layer` as usda, or an empty layer."""
    layer = camera_layer(flo_path)
    return layer.ExportToString() if layer is not None else EMPTY_LAYER
