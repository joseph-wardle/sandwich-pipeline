import datetime
import os
import re
import subprocess
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Generator

import nuke

from env_sg import DB_Config
from pipe.core.playblast import ShotEntity
from pipe.core.playblast.naming import edit_shot_directory, next_delivery_name
from pipe.core.playblast.review import (
    PlayblastVersionUploadRequest,
    upload_playblast_version,
)
from pipe.core.shotgrid import Playlist, ShotGrid, ShotGridError, Task, User
from pipe.core.util.users import current_shotgrid_id, resolve_artist_display_name

# Tail frames on each side of the cut, always included in the default range.
TAILS = 5
# The movie frame is always 16:9; other aspect ratios are letterboxed or
# pillarboxed inside it with black bars.
FRAME_ASPECT = "16/9"
ASPECT_RATIOS: dict[str, str] = {
    "16:9": "16/9",
    "1.85:1": "1.85",
    "2:1": "2",
    "2.39:1": "2.39",
    "4:3": "4/3",
}
ASPECT_KNOB = "aspect_ratio"
ASPECT_VALUE_KNOB = "aspect_value"
LATEST_KNOB = "mov_export_path"
NO_EXPORT = "No export yet"
# Knobs of older nodes that this version no longer uses.
LEGACY_KNOBS = ("add_shot_handles",)
# Movies exported in this Nuke session. The module stays loaded until Nuke
# quits, so Send only asks about a movie the artist didn't just export.
_exported_this_session: set[Path] = set()
# Dailies and edit movies are UHD 4K (3840x2160) whatever the comp's format.
REVIEW_HEIGHT = 2160
# The HUD was laid out on a 1080 frame; other formats scale it.
HUD_LAYOUT_HEIGHT = 1080
HUD_FONT_SIZE = 25

DEPARTMENTS: dict[str, str] = {
    "Lighting": "lighting",
    "Compositing": "comp",
    "FX": "fx",
    "CFX": "cfx",
    # The suffix matches the department's folder, as in `<shot>/fx2d/`.
    "2DFX": "fx2d",
}


def _set_knob_value(node: Any, knob_name: str, value: Any) -> None:
    node.knob(knob_name).setValue(value)


def _make_hud_text(
    name: str, font_size: float, bottom: float, top_inset: float, xjustify: str
) -> Any:
    text = nuke.createNode("Text2")
    _set_knob_value(text, "font_size", font_size)
    height = nuke.root().format().height()
    pad = font_size  # The padding has always matched the font size.
    _set_knob_value(text, "box", [pad, bottom, 0, height - top_inset])
    # The frame is 16:9 whatever the comp's format, so the right edge follows it.
    text["box"].setExpression(f"{_frame_width_expr()} - {pad}", 2)
    _set_knob_value(text, "xjustify", xjustify)
    _set_knob_value(text, "yjustify", "bottom")
    _set_knob_value(text, "enable_background", 1)
    text.setName(name)
    return text


def make_text_nodes():
    # Sized once, from the comp's format. Text2 fixes each character's size
    # when its message is set, so an expression on font_size would not follow
    # a later format change: rebuild the node after one.
    size = HUD_FONT_SIZE * nuke.root().format().height() / HUD_LAYOUT_HEIGHT
    frame_num_text = _make_hud_text("Frame_Number", size, size, size, "right")
    department_text = _make_hud_text("department_text", size, size * 5, 0, "left")
    department_text.addKnob(
        nuke.Enumeration_Knob(
            "departmentDropdown", "departmentDropdown", list(DEPARTMENTS)
        )
    )
    shot_code_text = _make_hud_text("Shot_Code", size, size * 3, 0, "right")
    date_text = _make_hud_text("date", size, size * 3, 0, "left")
    name_text = _make_hud_text("name", size, size, size, "left")

    blur_node = nuke.createNode("Blur")
    nuke.delete(
        blur_node
    )  # What's this for? Idk why, but this makes it so the user name isn't gigantic. idk why.

    # set text node message values (because if I don't do it here, the font size won't update in time and you'll just have big massive font sizes)
    return [frame_num_text, shot_code_text, date_text, name_text, department_text]


def update_text_messages(
    frame_num_text, shot_code_text, date_text, name_text, department_text
):
    _set_knob_value(frame_num_text, "message", "Frame: [frame]")
    _set_knob_value(shot_code_text, "message", get_shot_code())
    _set_knob_value(date_text, "message", get_date())
    _set_knob_value(name_text, "message", resolve_artist_display_name())

    # department dropdown and text
    _set_knob_value(department_text, "message", "[value departmentDropdown]")


def get_in_out():
    """
    Returns the in/out cut frames for the current shot.
    Falls back to the script's own frame range if the shot cannot be found in
    ShotGrid or is missing cut_in / cut_out there.
    """
    curr_shot = get_shot_code()
    try:
        shot = ShotGrid.connect(DB_Config).get_shot(code=curr_shot)
        return list(shot.frame_range)
    except ShotGridError as exc:
        nuke.message(
            f"Could not get frame range for '{curr_shot}' from ShotGrid: {exc}\n"
            "Using script's frame range instead."
        )
        first = int(nuke.root()["first_frame"].value())
        last = int(nuke.root()["last_frame"].value())
        return [first, last]


def default_frame_range() -> list[int]:
    """The shot's cut with TAILS frames baked in on each side."""
    first, last = get_in_out()
    return [first - TAILS, last + TAILS]


def get_date():
    today = datetime.date.today()
    formatted_date = today.strftime("%m/%d/%Y")
    return formatted_date


def get_shot_code():
    """A comp is `shot/<shot>/comp/<any name>.nk`, so the shot is the folder,
    not the file name."""
    return os.path.basename(os.path.dirname(os.path.dirname(nuke.root().name())))


def next_export_path(group) -> Path:
    """The next edit delivery for this shot. The MOV_write creates the folder."""
    department = DEPARTMENTS[getDepartment(group)]
    shot_code = get_shot_code()
    folder = edit_shot_directory(shot_code)
    return folder / (next_delivery_name(folder, shot_code, department) + ".mov")


def latest_export(group) -> Path | None:
    """The newest delivery of this shot by the node's department, whoever made it."""
    shot_code = get_shot_code()
    department = DEPARTMENTS[getDepartment(group)]
    folder = edit_shot_directory(shot_code)
    if not shot_code or not folder.is_dir():
        return None
    pattern = re.compile(
        rf"^{re.escape(shot_code)}_v(?P<version>\d+)_{re.escape(department)}\.mov$"
    )
    versions = {
        int(m.group("version")): path
        for path in folder.iterdir()
        if path.is_file() and (m := pattern.match(path.name))
    }
    return versions[max(versions)] if versions else None


def created(path: Path) -> str:
    """When a delivery was written. Each is written once, so this is its mtime."""
    stamp = datetime.datetime.fromtimestamp(path.stat().st_mtime)
    return stamp.strftime("%m/%d/%Y %I:%M %p")


def refresh_latest_export(group) -> Path | None:
    """Show the movie Send to ShotGrid would upload."""
    latest = latest_export(group)
    text = f"{latest}\n(created {created(latest)})" if latest else NO_EXPORT
    group[LATEST_KNOB].setValue(text)
    return latest


def _button(function_name):
    """A saved comp keeps a knob's script as text, so the script only names a
    function here; a fix to the function then reaches nodes made before it."""
    return f"import skd_write_node; skd_write_node.{function_name}(nuke.thisNode())"


def export_mov(group):
    # A second export is a new delivery; it must not overwrite the first.
    write = group.node("MOV_write")
    path = next_export_path(group)
    write["file"].setValue(path.as_posix())
    first_frame = int(group["export_frame_in"].value())
    last_frame = int(group["export_frame_out"].value())
    with proxy_off():
        nuke.execute(write, first_frame, last_frame, 1)
    _exported_this_session.add(path)
    refresh_latest_export(group)


@contextmanager
def proxy_off() -> Generator[None, None, None]:
    """Proxy reads each 1080 render at half size, which would halve the movie's
    detail; the review Reformat shrinks the full frame instead."""
    root = nuke.root()
    saved = root["proxy"].value()
    root["proxy"].setValue(False)
    try:
        yield
    finally:
        root["proxy"].setValue(saved)


def open_folder(group):
    folder = str(edit_shot_directory(get_shot_code()))
    if not os.path.isdir(folder):
        nuke.message("This folder does not exist yet, but it will after you export.")
        return
    subprocess.Popen(["xdg-open", folder])


def knob_changed(group, knob):
    if knob.name() == "departmentDropdown":
        refresh_latest_export(group)


def is_skd_write(node) -> bool:
    return node.Class() == "Group" and node.knob("mov_export") is not None


def is_shot_comp() -> bool:
    """Whether the open script is saved as `shot/<shot>/comp/<name>.nk`."""
    parts = Path(nuke.root().name()).parts
    return len(parts) >= 4 and parts[-4] == "shot" and parts[-2] == "comp"


def on_script_load() -> None:
    """Match a shot comp that was just opened to ShotGrid.

    The project's frame range becomes the shot's cut plus tails, and every SKD
    Write node in it gets that range, today's date and its latest export.
    """
    if not is_shot_comp():
        return
    frame_range = shotgrid_frame_range()
    if frame_range is not None:
        # The project matches the export range, so the viewer plays what exports.
        root = nuke.root()
        root["first_frame"].setValue(frame_range[0])
        root["last_frame"].setValue(frame_range[1])
    for node in nuke.allNodes("Group", recurseGroups=True):
        if is_skd_write(node):
            refresh_on_open(node, frame_range)


def shotgrid_frame_range() -> list[int] | None:
    """The shot's cut plus tails from ShotGrid, or None if it can't be read.

    Quiet, unlike `get_in_out`: opening a comp offline keeps the saved range
    rather than interrupting with a message.
    """
    if not get_shot_code():
        return None
    try:
        first, last = (
            ShotGrid.connect(DB_Config).get_shot(code=get_shot_code()).frame_range
        )
    except ShotGridError:
        return None
    return [first - TAILS, last + TAILS]


def refresh_on_open(group, frame_range: list[int] | None = None) -> None:
    if frame_range is not None:
        group["export_frame_in"].setValue(frame_range[0])
        group["export_frame_out"].setValue(frame_range[1])
    date_text = group.node("date")
    if date_text is not None:
        date_text["message"].setValue(get_date())
    for name in LEGACY_KNOBS:
        if group.knob(name) is not None:
            group.removeKnob(group[name])
    if group.knob(LATEST_KNOB) is not None and get_shot_code():
        refresh_latest_export(group)


def _frame_width_expr() -> str:
    return f"rint(root.format.height * {FRAME_ASPECT})"


def aspect_value_expr() -> str:
    """The chosen ratio as a number; an expression so renders need no Python."""
    expr = "16/9"
    for index, value in reversed(list(enumerate(ASPECT_RATIOS.values()))):
        expr = f"{ASPECT_KNOB} == {index} ? {value} : ({expr})"
    return expr


def make_aspect_nodes(input_node):
    """Fit the comp into the chosen ratio, then pad it with black to 16:9."""
    wide = f"parent.{ASPECT_VALUE_KNOB} >= {FRAME_ASPECT}"
    height = "root.format.height"

    picture = nuke.createNode("Reformat")
    picture.setName("aspect_picture")
    picture["type"].setValue("to box")
    picture["box_fixed"].setValue(True)
    picture["box_width"].setExpression(
        f"{wide} ? {_frame_width_expr()} : rint({height} * parent.{ASPECT_VALUE_KNOB})"
    )
    picture["box_height"].setExpression(
        f"{wide} ? rint({_frame_width_expr()} / parent.{ASPECT_VALUE_KNOB}) : {height}"
    )
    picture["resize"].setValue("fill")
    picture["center"].setValue(True)
    picture["black_outside"].setValue(True)
    picture.setInput(0, input_node)

    frame = nuke.createNode("Reformat")
    frame.setName("aspect_frame")
    frame["type"].setValue("to box")
    frame["box_fixed"].setValue(True)
    frame["box_width"].setExpression(_frame_width_expr())
    frame["box_height"].setExpression(height)
    frame["resize"].setValue("none")
    frame["center"].setValue(True)
    frame["black_outside"].setValue(True)
    frame.setInput(0, picture)
    return frame


def make_timecode_node():
    """Editorial lines a new delivery up by timecode, so the movie's timecode
    must count shot frames: frame 1001 is 00:00:41:17."""
    timecode_node = nuke.createNode("AddTimeCode")
    _set_knob_value(timecode_node, "startcode", "00:00:00:00")
    _set_knob_value(timecode_node, "fps", 24)
    _set_knob_value(timecode_node, "useFrame", True)
    _set_knob_value(timecode_node, "frame", 0)
    return timecode_node


def make_review_reformat():
    """Scales the 16:9 frame to REVIEW_HEIGHT for the movie, so it is 3840x2160."""
    reformat = nuke.createNode("Reformat")
    _set_knob_value(reformat, "type", "scale")
    reformat["scale"].setExpression(f"{REVIEW_HEIGHT} / root.format.height")
    return reformat


def make_MOV_node():
    # The file path is set by makeUI, once the department dropdown exists.
    write_node = nuke.createNode("Write")
    write_node.setName("MOV_write")
    write_node["file_type"].setValue("mov64")

    # Create directories automatically.
    write_node["create_directories"].setValue(1)

    # Other write node settings.
    write_node["colorspace"].setValue("Raw")
    write_node["transformType"].setValue(1)  # Display transform

    write_node["mov64_codec"].setValue("AVdh")

    return write_node


def check_saved():
    if not get_shot_code():
        nuke.message(
            "Save this comp as shot/<shot>/comp/<name>.nk first. "
            "The node names its movie after the shot folder."
        )
        return False
    return True


def makeUI(groupNode):
    mov_tab_name = "MOV Export"
    tab_knob = nuke.Tab_Knob(mov_tab_name)
    groupNode.addKnob(tab_knob)

    mov_export_button = nuke.PyScript_Knob(
        "mov_export", "Export MOV", _button("export_mov")
    )
    latest_label = nuke.Text_Knob(
        "latest_export_label", "", "<b>Most Recent Export</b>"
    )
    mov_export_path = nuke.Text_Knob(LATEST_KNOB, "")
    open_folder_button = nuke.PyScript_Knob(
        "open_folder", "Open Folder", _button("open_folder")
    )

    # frame range label
    frame_range = nuke.Text_Knob("frame_range", "")
    frame_range.setValue(f"Frame range (includes {TAILS} tail frames each side):")

    # frame ranges
    first, last = default_frame_range()
    frame_in = nuke.Int_Knob("export_frame_in", "")
    frame_in.setValue(first)
    frame_out = nuke.Int_Knob("export_frame_out", "")
    frame_out.setValue(last)
    frame_out.clearFlag(nuke.STARTLINE)

    aspect = nuke.Enumeration_Knob(ASPECT_KNOB, "Aspect Ratio", list(ASPECT_RATIOS))
    aspect.setTooltip(
        "The picture's aspect ratio. The movie stays 16:9; other ratios get "
        "black bars."
    )
    aspect_value = nuke.Double_Knob(ASPECT_VALUE_KNOB, "")
    aspect_value.setFlag(nuke.INVISIBLE)

    # checkboxes
    burn_in_label = nuke.Text_Knob("burn_in_label", "", "<b>Burn-In</b>")
    checkbox1 = nuke.Boolean_Knob("disable_text", "Disable On Screen Text")
    checkbox1.setFlag(nuke.STARTLINE)

    # dividers
    divider1 = nuke.Text_Knob("divider1", "")
    divider2 = nuke.Text_Knob("divider2", "")

    # dropdown
    department_dropdown = nuke.Enumeration_Knob(
        "departmentDropdown", "Department", list(DEPARTMENTS)
    )

    # Add all knobs
    groupNode.addKnob(mov_export_button)
    groupNode.addKnob(frame_range)
    groupNode.addKnob(frame_in)
    groupNode.addKnob(frame_out)
    groupNode.addKnob(aspect)
    groupNode.addKnob(aspect_value)
    aspect_value.setExpression(aspect_value_expr())
    groupNode.addKnob(divider1)
    groupNode.addKnob(burn_in_label)
    groupNode.addKnob(department_dropdown)
    groupNode.addKnob(checkbox1)
    groupNode.addKnob(divider2)
    groupNode.addKnob(latest_label)
    groupNode.addKnob(mov_export_path)
    groupNode.addKnob(open_folder_button)

    # Add Send to Shotgrid UI
    groupNode.addKnob(nuke.Text_Knob("shotgrid_divider", ""))

    try:
        task_labels = [task_label(t) for t in shot_tasks() if t.content]
    except ShotGridError as exc:
        nuke.message(f"Could not load the shot's ShotGrid tasks: {exc}")
        task_labels = []
    task_knob = nuke.Enumeration_Knob("shotgrid_task", "ShotGrid Task", task_labels)
    groupNode.addKnob(task_knob)

    # Description field
    desc_knob = nuke.Multiline_Eval_String_Knob(
        "shotgrid_description", "ShotGrid Description"
    )
    desc_knob.setValue("")
    groupNode.addKnob(desc_knob)

    # Send to ShotGrid button
    send_sg_btn = nuke.PyScript_Knob(
        "send_to_sg", "Send to ShotGrid", _button("create_new_shot_version")
    )
    groupNode.addKnob(send_sg_btn)
    refresh_latest_export(groupNode)

    groupNode.knob("knobChanged").setValue(
        "import skd_write_node; "
        "skd_write_node.knob_changed(nuke.thisNode(), nuke.thisKnob())"
    )


def createLinks(text_nodes, switch):
    switch["which"].setExpression("parent.disable_text")
    text_nodes[4]["departmentDropdown"].setExpression(
        "parent.departmentDropdown"
    )  # department


def getDepartment(group) -> str:
    return group["departmentDropdown"].value()


def current_user() -> User | None:
    """The artist running Nuke, or None if people.json or ShotGrid lacks them."""
    user_id = current_shotgrid_id()
    if user_id is None:
        return None
    try:
        return ShotGrid.connect(DB_Config).get_user(id=user_id)
    except ShotGridError:
        return None


def is_assigned(task: Task, user: User | None) -> bool:
    return user is not None and any(a.id == user.id for a in task.assignees or [])


def shot_tasks() -> list[Task]:
    """Every task on this shot, the artist's own first."""
    connection = ShotGrid.connect(DB_Config)
    shot = connection.get_shot(code=get_shot_code())
    user = current_user()
    tasks = connection.find_tasks(shot=shot)
    return sorted(tasks, key=lambda t: not is_assigned(t, user))


def task_label(task: Task) -> str:
    """Tasks are often named after their step, so the step tells them apart."""
    return f"{task.content} ({task.step})" if task.step else task.content or ""


def find_task(label: str) -> Task | None:
    """The task a ShotGrid Task menu entry names. Older nodes list bare names."""
    return next((t for t in shot_tasks() if label in (task_label(t), t.content)), None)


def find_review_playlist(department: str) -> Playlist | None:
    """The newest playlist named `<M/D/YY> ...` that names `department`."""
    # A whole word, so "FX" does not pick up a CFX playlist; any capitalization.
    names_department = re.compile(rf"\b{re.escape(department)}\b", re.IGNORECASE)
    newest: Playlist | None = None
    newest_date = None
    for playlist in ShotGrid.connect(DB_Config).find_playlists(
        code_contains=department
    ):
        code = playlist.code or ""
        try:
            date = datetime.datetime.strptime(code.split(" ", 1)[0], "%m/%d/%y")
        except ValueError:
            continue
        if names_department.search(code) and (
            newest_date is None or date > newest_date
        ):
            newest, newest_date = playlist, date
    return newest


def create_new_shot_version(group):
    department = getDepartment(group)
    video_path = refresh_latest_export(group)
    if video_path is None:
        nuke.message(
            f"There is no {department} movie for {get_shot_code()} yet. "
            "Export one first."
        )
        return
    # A movie from this session is the one the artist means to send. Anything
    # else (an earlier session's, or another artist's) is confirmed first.
    if video_path not in _exported_this_session and not nuke.ask(
        "This movie will be sent to ShotGrid:\n\n"
        f"{video_path}\nCreated {created(video_path)}\n\n"
        "Export first if you want to send your latest changes. Send it?"
    ):
        return

    try:
        playlist = find_review_playlist(department)
        task_name = group["shotgrid_task"].value()
        task = find_task(task_name)
        user = current_user()
    except ShotGridError as exc:
        nuke.message(f"ShotGrid lookup failed, so nothing was sent: {exc}")
        return

    if task is None:
        nuke.message(
            f"{get_shot_code()} has no ShotGrid task called '{task_name}'. "
            "Pick one in ShotGrid Task."
        )
        return
    if not is_assigned(task, user):
        assignees = ", ".join(a.name or "?" for a in task.assignees or []) or "nobody"
        if not nuke.ask(
            f"You aren't assigned to '{task_label(task)}' (assigned to: "
            f"{assignees}). Send the Version to it anyway?"
        ):
            return
    if playlist is None:
        if not nuke.ask(
            f"There is no dated {department} playlist, so this Version won't be "
            "in a dailies review. Send it anyway?"
        ):
            return
    else:
        nuke.message(
            f"Using playlist: {playlist.code}\n\n"
            "Contact your lead if you need a newer playlist!"
        )

    result = upload_playblast_version(
        PlayblastVersionUploadRequest(
            entity=ShotEntity(get_shot_code()),
            movie_path=video_path,
            # The delivery's name, so the Version and the edit file match.
            version_name=video_path.stem,
            description=group["shotgrid_description"].value() or None,
            artist_id=current_shotgrid_id(),
            review_playlist_id=playlist.id if playlist else None,
            disk_path=video_path,
            task=task,
        )
    )
    nuke.message("\n".join([result.message, *result.warnings]))


def main():
    if check_saved():
        current_node = None
        selected_nodes = nuke.selectedNodes()
        if selected_nodes:
            current_node = selected_nodes[0]

        base_name = "SKD_Write"
        final_name = base_name

        # Check if a node with the base name exists.
        if nuke.toNode(base_name) is not None:
            count = 2  # Start numbering at 2.
            final_name = "{}{}".format(base_name, count)
            # Increment count until a unique name is found.
            while nuke.toNode(final_name) is not None:
                count += 1
                final_name = "{}{}".format(base_name, count)

        # Create the group node and set its name to the unique name.
        groupNode = nuke.createNode("Group")
        groupNode["name"].setValue(final_name)

        # Enter the group to build its internal node graph.input
        groupNode.begin()  # ty:ignore[unresolved-attribute]

        # input_node
        input_node = nuke.createNode("Input")

        # Expressions rather than a format, so the node follows the comp's
        # format when that changes.
        reformat_node = make_aspect_nodes(input_node)

        # All text nodes
        text_nodes = make_text_nodes()

        # Switch Node
        text_node_pos_x = text_nodes[3].xpos()
        text_node_pos_y = text_nodes[3].ypos()
        switcheroo = nuke.createNode("Switch")
        switcheroo.setInput(0, text_nodes[3])
        switcheroo.setInput(1, reformat_node)
        switcheroo.setXYpos(text_node_pos_x + 100, text_node_pos_y)

        make_timecode_node()
        make_review_reformat()

        # MOV node
        make_MOV_node()

        # update text nodes messages
        update_text_messages(
            text_nodes[0], text_nodes[1], text_nodes[2], text_nodes[3], text_nodes[4]
        )

        # output Node
        output_node = nuke.createNode("Output")
        output_node.setInput(0, switcheroo)
        output_node.setXYpos(text_node_pos_x, text_node_pos_y + 100)

        makeUI(groupNode)
        createLinks(text_nodes, switcheroo)

        for n in nuke.allNodes():
            n.hideControlPanel()
        groupNode.end()  # ty:ignore[unresolved-attribute]

        groupNode.setSelected(True)

        if current_node:
            groupNode.setInput(0, current_node)

        groupNode["tile_color"].setValue(0xFF6699FF)
