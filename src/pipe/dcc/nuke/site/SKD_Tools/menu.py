from pathlib import Path

import nuke

_TOOLSETS = Path(__file__).resolve().parent / "toolsets"

nuke.pluginAddPath("./gizmos")
nuke.pluginAddPath("./icons")
nuke.pluginAddPath("./images")
nuke.pluginAddPath("./nk_files")
nuke.pluginAddPath("./toolsets")
nuke.pluginAddPath("./scripts")


def make_skd_read_node():
    import skd_read_node

    skd_read_node.auto_read()


def make_skd_fx_read_node():
    import skd_read_node

    skd_read_node.auto_read("fx/render", "Bobo_FX_read")


def make_skd_cfx_read_node():
    import skd_read_node

    skd_read_node.auto_read("cfx/render", "Bobo_CFX_read")


def make_skd_write_node():
    import skd_write_node

    skd_write_node.main()


def match_shot_comp_to_shotgrid():
    import skd_write_node

    skd_write_node.on_script_load()


# Sets each opened shot comp's frame range from ShotGrid, and refreshes its
# SKD Write nodes.
nuke.addOnScriptLoad(match_shot_comp_to_shotgrid)


def import_render_layers():
    import render_layer_selector

    render_layer_selector.run()


def import_USD_cam():
    import import_usd_camera

    import_usd_camera.run()


def choose_shot():
    import open_shot

    open_shot.run()


def set_frameRange_and_aspectRatio():
    import set_frameRange_and_aspectRatio

    set_frameRange_and_aspectRatio.run()


def build_light_comp():
    import build_light_comp as _blc

    _blc.run()


def export_lights():
    import export_lights as _el

    _el.run()


def make_brush_card():
    import build_brush_card

    build_brush_card.build()


################################### Nungeon buttons (Sidebar) ###################################
toolbar = nuke.menu("Nodes")
m = toolbar.addMenu("SKD", icon="MicrowaveIcon.png")


m.addCommand(
    "Template",
    f'nuke.nodePaste("{str(_TOOLSETS / "shotTemplate.nk")}")',
    icon="MicrowaveIcon.png",
)
m.addCommand(
    "Depth Fog",
    f'nuke.nodePaste("{str(_TOOLSETS / "depth_fog.nk")}")',
    icon="MicrowaveIcon.png",
)
m.addCommand(
    "Deep Fog",
    f'nuke.nodePaste("{str(_TOOLSETS / "deep_fog.nk")}")',
    icon="MicrowaveIcon.png",
)

m.addCommand(
    "Lightwrap (upper matrix)",
    f'nuke.nodePaste("{str(_TOOLSETS / "bobo_lightwrap.nk")}")',
    icon="MicrowaveIcon.png",
)
m.addCommand(
    "Relight",
    f'nuke.nodePaste("{str(_TOOLSETS / "relight_template.nk")}")',
    icon="MicrowaveIcon.png",
)

m.addCommand(
    "Eye Light",
    f'nuke.nodePaste("{str(_TOOLSETS / "eyelights.nk")}")',
    icon="MicrowaveIcon.png",
)
m.addCommand(
    "Sky Dome (Basic)",
    f'nuke.nodePaste("{str(_TOOLSETS / "bobo_skydome_basic.nk")}")',
    icon="MicrowaveIcon.png",
)


# m.addCommand("FrameBurn", "nuke.createNode('FrameBurn')", icon="nungeonIcon.png")
m.addCommand("Grade_AOV", "nuke.createNode('grade_AOV')", icon="MicrowaveIcon.png")
m.addCommand("luma Distort", "nuke.createNode('lumaDistort')", icon="MicrowaveIcon.png")
# m.addCommand("Roughen Edges", "nuke.createNode('roughenEdges')", icon="MicrowaveIcon.png") #broken but worked on previous films
# lens node
m.addCommand("Lens", "nuke.createNode('Lens')", icon="MicrowaveIcon.png")
m.addCommand("CRT Filter", "nuke.createNode('CRT_Filter')", icon="MicrowaveIcon.png")
print(f"nuke.nodePaste({_TOOLSETS / 'shotTemplate.nk'})")
m.addCommand("SKD Write Node", "make_skd_write_node()", icon="MicrowaveIcon.png")
m.addCommand("SKD Open Shot", "choose_shot()", "ctrl+shift+o", icon="MicrowaveIcon.png")
m.addCommand(
    "SKD Read Node", "make_skd_read_node()", "ctrl+shift+r", icon="MicrowaveIcon.png"
)

m.addCommand("SKD FX Read", "make_skd_fx_read_node()", icon="MicrowaveIcon.png")
m.addCommand("SKD CFX Read", "make_skd_cfx_read_node()", icon="MicrowaveIcon.png")

m.addCommand("Build LPE Grade", "build_light_comp()", icon="MicrowaveIcon.png")
m.addCommand("Export Light Grades", "export_lights()", icon="MicrowaveIcon.png")
m.addCommand("BrushCard", "make_brush_card()", icon="MicrowaveIcon.png")
m.addCommand(
    "BrushCard Scene",
    f'nuke.nodePaste("{str(_TOOLSETS / "brush_card_scene.nk")}")',
    icon="MicrowaveIcon.png",
)

################################### Nungeon Shelf Tool Buttons ###################################
menu = nuke.menu("Nuke")
menu.addCommand("[Choose Shot]", "choose_shot()")
menu.addCommand("[Import Render Layers]", "import_render_layers()")
menu.addCommand("[Import USD Camera]", "import_USD_cam()")
menu.addCommand("[Set Project Settings]", "set_frameRange_and_aspectRatio()")
