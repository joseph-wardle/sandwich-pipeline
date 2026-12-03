"""Builds a BrushCard group: a GeoCard textured with strokes from the library.

Each texture slot is a Read feeding one Switch, whose input order is the slot
order. `brush_card` adds slots and drives the Switch from `texture_index`.
"""

from __future__ import annotations

import nuke

import brush_card

GROUP_NAME = "BrushCard1"
PREMULT_KNOB = "premult"
HIDE_NODE = "Hide"

GEOCARD_SCENE_INPUT = 0
GEOCARD_MATERIAL_INPUT = 1

# Shot scenes are in centimeters, so a new card is 1 m wide.
DEFAULT_UNIFORM_SCALE = 100.0

# A missing module is tolerated so a saved comp still loads and renders where
# SKD_Tools is not on the path, such as `nuke -t` on the farm.
ON_CREATE = """try:
    import brush_card
except ImportError:
    pass
else:
    brush_card.on_create()
"""
KNOB_CHANGED = """try:
    import brush_card
except ImportError:
    pass
else:
    brush_card.on_knob_changed()
"""
REFRESH = "import brush_card\nbrush_card.refresh()"
ADD_TEXTURE = "import brush_card\nbrush_card.add_texture()"

LINKED_TRANSFORM_KNOBS = (
    ("translate", "translate"),
    ("rotate", "rotate"),
    ("scaling", "scale"),
    ("uniform_scale", "uniform scale"),
)


def build() -> nuke.Group:
    group = nuke.nodes.Group()
    group.setName(GROUP_NAME, uncollide=True)
    group["tile_color"].setValue(0x6B4F8FFF)

    _build_internals(group)
    _add_user_knobs(group)
    group["onCreate"].setValue(ON_CREATE)
    group["knobChanged"].setValue(KNOB_CHANGED)

    # onCreate fired before the internals existed.
    brush_card.sync_names(group)
    brush_card.add_texture(group)
    brush_card.refresh(group)
    return group


def _build_internals(group: nuke.Group) -> None:
    with group:
        # Reads are added per slot by `brush_card.add_texture`.
        switch = nuke.nodes.Switch()
        switch["which"].setExpression(f"max(parent.{brush_card.INDEX_KNOB}, 0)")
        switch.setXYpos(0, 60)

        # Hidden frames (index -1) are made transparent in the image. Disabling
        # the GeoCard instead would drop it on every frame once a GeoMerge is
        # downstream, as in BrushCardScene: the stage reads `disable` outside
        # any frame. A card with no texture at all renders an opaque rectangle,
        # so the texture is blanked rather than removed.
        hide = nuke.nodes.Multiply(name=HIDE_NODE, channels="rgba")
        hide.setInput(0, switch)
        hide["value"].setExpression(f"parent.{brush_card.INDEX_KNOB} < 0 ? 0 : 1")
        hide.setXYpos(0, 90)

        premult = nuke.nodes.Premult()
        premult.setInput(0, hide)
        premult["disable"].setExpression(f"!parent.{PREMULT_KNOB}")
        premult.setXYpos(0, 120)

        scene = nuke.nodes.Input(name="scene")
        scene.setXYpos(-150, 200)

        card = nuke.nodes.GeoCard(name=brush_card.CARD_NODE)
        card.setInput(GEOCARD_SCENE_INPUT, scene)
        card.setInput(GEOCARD_MATERIAL_INPUT, premult)
        card["uniform_scale"].setValue(DEFAULT_UNIFORM_SCALE)
        card.setXYpos(0, 200)

        output = nuke.nodes.Output()
        output.setInput(0, card)
        output.setXYpos(0, 300)


def _add_user_knobs(group: nuke.Group) -> None:
    group.addKnob(nuke.Tab_Knob("brush_card", "BrushCard"))

    refresh = nuke.PyScript_Knob("refresh", "Refresh", REFRESH)
    refresh.setTooltip("Rescan the stroke library for new or removed files.")
    group.addKnob(refresh)

    premult = nuke.Boolean_Knob(PREMULT_KNOB, "premultiply stroke")
    premult.setValue(True)
    premult.setTooltip(
        "Premultiply the stroke before texturing. Leave on for straight-alpha "
        "images (e.g. PNG); turn off if the library files are premultiplied."
    )
    premult.setFlag(nuke.STARTLINE)
    group.addKnob(premult)

    group.addKnob(nuke.Text_Knob("transform_divider", "transform"))
    for knob, label in LINKED_TRANSFORM_KNOBS:
        link = nuke.Link_Knob(knob, label)
        link.setLink(f"{brush_card.CARD_NODE}.{knob}")
        group.addKnob(link)

    # Last, because `brush_card.add_texture` appends each slot's knobs.
    group.addKnob(nuke.Text_Knob("textures_divider", "textures"))

    mode = nuke.Enumeration_Knob(brush_card.MODE_KNOB, "mode", list(brush_card.MODES))
    mode.setTooltip(
        "frame ranges: each texture shows over its own frames; the first listed "
        "wins where ranges overlap.\ncycle: step through the textures in order, "
        "one every 'increment' frames from 'start frame'."
    )
    group.addKnob(mode)

    add = nuke.PyScript_Knob("add_texture", "Add Texture", ADD_TEXTURE)
    add.setTooltip("Add another texture slot.")
    group.addKnob(add)

    start = nuke.Int_Knob(brush_card.START_KNOB, "start frame")
    start.setValue(int(nuke.root().firstFrame()))
    start.setFlag(nuke.STARTLINE)
    group.addKnob(start)

    increment = nuke.Int_Knob(brush_card.INCREMENT_KNOB, "increment")
    increment.setValue(1)
    increment.setTooltip("Frames each texture holds before the next.")
    increment.clearFlag(nuke.STARTLINE)
    group.addKnob(increment)

    # Driven by `brush_card`; INVISIBLE is saved with the script, unlike setVisible.
    count = nuke.Int_Knob(brush_card.COUNT_KNOB, "texture count")
    count.setValue(0)
    for knob in (
        count,
        nuke.Double_Knob(brush_card.INDEX_KNOB, "texture index"),
        nuke.Double_Knob(brush_card.CYCLE_POS_KNOB, "cycle position"),
    ):
        knob.setFlag(nuke.INVISIBLE)
        group.addKnob(knob)
