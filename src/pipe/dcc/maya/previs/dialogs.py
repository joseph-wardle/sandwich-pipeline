"""Modal pickers, inline menus, and warning popups for the previs panel."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from Qt.QtGui import QCursor
from Qt.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QInputDialog,
    QLineEdit,
    QMenu,
    QVBoxLayout,
    QWidget,
)

from pipe.core.previs import naming
from pipe.core.ui import (
    DialogButtons,
    FilteredListDialog,
    MessageDialog,
    MessageDialogCustomButtons,
)

if TYPE_CHECKING:
    from pipe.core.previs.model import FileRecord

    from .camera_sequencer import ImportReport
    from .rlo import DeliveryPlan


def pick_scene_camera(parent: QWidget, candidates: Sequence[str]) -> str | None:
    """Prompt the user to pick an existing camera namespace from `candidates`."""
    if not candidates:
        return None
    dialog = FilteredListDialog(
        parent,
        list(candidates),
        title="Pick Existing Camera",
        list_label="Select a camera namespace to add to this shot:",
        accept_button_name="Add",
    )
    if not dialog.exec_():
        return None
    return dialog.get_selected_item()


# The picker lists real workspace files plus these synthetic rows; selecting one
# means "start a file" rather than "open an existing one".
_NEW_FILE_ROW = "＋  New file…"
_MIGRATE_ROW = "↧  Migrate a legacy previs file…"

# Legacy sub-trees that hold no previs cut of their own. Between them they hold
# more Maya files than the sequence folders do, so leaving them in roughly
# doubles the list for nothing.
_LEGACY_SKIP_DIRS = frozenset(
    {"Assets", "Rigs", "Animation Library", "Dailies", "Test Shots"}
)
_LEGACY_SUFFIXES = (".mb", ".ma")


@dataclass(frozen=True)
class WorkspaceChoice:
    """The artist's pick from pick_workspace_file.

    filename is the file to open. With no filename the artist wants a new file —
    an empty one, or, when migrate is set, one built from a legacy previs file.
    A cancelled dialog returns None instead of a choice.
    """

    filename: str | None
    migrate: bool = False


def _format_workspace_row(filename: str, record: FileRecord | None) -> str:
    """A picker row for one file: ``label · v003 · 2026-07-13 · 4 shots``."""
    if record is None:
        parsed = naming.parse_workspace_filename(filename)
        if parsed is None:
            return filename
        label, version = parsed
        return f"{label} · {naming.version_token(version)}"
    date = record.created_at.split("T", 1)[0] if record.created_at else "—"
    count = len(record.shot_codes)
    shots = "1 shot" if count == 1 else f"{count} shots"
    return f"{record.label} · {naming.version_token(record.version)} · {date} · {shots}"


def _workspace_sort_key(filename: str) -> tuple[bool, str, int, str]:
    """Label then version for named files; files outside the naming go last."""
    parsed = naming.parse_workspace_filename(filename)
    if parsed is None:
        return (True, "", 0, filename)
    label, version = parsed
    return (False, label, version, filename)


def pick_workspace_file(
    parent: QWidget | None,
    filenames: Sequence[str],
    records: Mapping[str, FileRecord],
    *,
    sequence_code: str,
) -> WorkspaceChoice | None:
    """Pick a workspace file on disk or the "New file…" row; None on cancel."""
    ordered = sorted(filenames, key=_workspace_sort_key)
    filename_by_row = {_format_workspace_row(f, records.get(f)): f for f in ordered}
    dialog = FilteredListDialog(
        parent,
        [*filename_by_row, _NEW_FILE_ROW, _MIGRATE_ROW],
        title="Open Previs File",
        list_label=f"Select a file in sequence {sequence_code}, or start a new one:",
        accept_button_name="Open",
    )
    if not dialog.exec_():
        return None
    selected = dialog.get_selected_item()
    if selected is None:
        return None
    if selected == _NEW_FILE_ROW:
        return WorkspaceChoice(filename=None)
    if selected == _MIGRATE_ROW:
        return WorkspaceChoice(filename=None, migrate=True)
    return WorkspaceChoice(filename=filename_by_row[selected])


def pick_legacy_previs_file(parent: QWidget | None, root: Path) -> Path | None:
    """Pick a scene file from the pre-pipeline previs tree; None on cancel.X scdxa zZ"""
    rows = sorted(str(p.relative_to(root)) for p in _legacy_scene_files(root))
    if not rows:
        MessageDialog(
            parent,
            f"No previs scenes found under {root}.",
            "Nothing to Migrate",
        ).exec_()
        return None
    dialog = FilteredListDialog(
        parent,
        rows,
        title="Migrate Legacy Previs File",
        list_label=(
            "Select the previs file to migrate. It is copied, never moved.\n"
            "A file with no Camera Sequencer migrates as an empty previs file."
        ),
        accept_button_name="Migrate",
    )
    if not dialog.exec_():
        return None
    selected = dialog.get_selected_item()
    return None if selected is None else root / selected


def _legacy_scene_files(root: Path) -> list[Path]:
    return [
        path
        for path in root.rglob("*")
        if path.suffix.lower() in _LEGACY_SUFFIXES
        and path.is_file()
        and not _LEGACY_SKIP_DIRS.intersection(path.relative_to(root).parts)
    ]


def prompt_new_label(parent: QWidget | None) -> str | None:
    """Prompt for a new file's label

    Returns the raw entered text, or None on cancel or empty input. file_ops.new_file
    validates the label and surfaces any problem.
    """
    text, ok = QInputDialog.getText(
        parent, "New previs file", "File label (e.g. blocking):"
    )
    if not ok:
        return None
    text = text.strip()
    if not text:
        return None
    return text


@dataclass(frozen=True)
class BranchRequest:
    """A confirmed branch from prompt_branch."""

    label: str
    note: str


class _BranchDialog(QDialog, DialogButtons):
    """New label + optional note; Branch stays disabled until there is a label."""

    def __init__(self, parent: QWidget | None) -> None:
        super().__init__(parent)
        self._init_buttons(True, "Branch", "Cancel")
        self.setWindowTitle("Branch Previs File")

        self._label = QLineEdit()
        self._label.setPlaceholderText(
            "e.g. blocking (Increment & Save makes the next version)"
        )
        self._note = QLineEdit()
        self._note.setPlaceholderText("why you're branching (optional)")
        self._accept_button = self.buttons.button(QDialogButtonBox.Ok)
        self._accept_button.setEnabled(False)
        self._label.textChanged.connect(
            lambda text: self._accept_button.setEnabled(bool(text.strip()))
        )

        form = QFormLayout()
        form.addRow("New label:", self._label)
        form.addRow("Note:", self._note)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.buttons)

    def request(self) -> BranchRequest:
        return BranchRequest(
            label=self._label.text().strip(), note=self._note.text().strip()
        )


def prompt_branch(parent: QWidget | None) -> BranchRequest | None:
    """Prompt for a new label and an optional note; None on cancel.

    file_ops.branch_current validates the label and surfaces any problem.
    """
    dialog = _BranchDialog(parent)
    if not dialog.exec_():
        return None
    return dialog.request()


def prompt_rename(parent: QWidget, current: str) -> str | None:
    """Prompt for a new namespace name; return None on cancel or unchanged."""
    new_name, ok = QInputDialog.getText(
        parent, "Rename camera", "New namespace:", text=current
    )
    if not ok:
        return None
    new_name = new_name.strip()
    if not new_name or new_name == current:
        return None
    return new_name


def prompt_shot_code(parent: QWidget, *, current: str, suggestion: str) -> str | None:
    """Prompt for a shot's sticky code, prefilled with `current` or `suggestion`.

    Returns the raw entered text, or None on cancel, empty input, or an
    unchanged value.
    """
    prefill = current or suggestion
    text, ok = QInputDialog.getText(
        parent, "Set shot code", "Shot code (e.g. A_010):", text=prefill
    )
    if not ok:
        return None
    text = text.strip()
    if not text or text == current:
        return None
    return text


def confirm_odd_shot_code(parent: QWidget, code: str) -> bool:
    """Confirm a shot code that breaks the `<LETTER>_<number>` convention."""
    dialog = MessageDialogCustomButtons(
        parent,
        "\n".join(
            [
                f"'{code}' is not a standard shot code. Those look like A_010.",
                "",
                "Are you sure you want to use this unusual code?.",
            ]
        ),
        "Set Shot Code",
        has_cancel_button=True,
        ok_name="Use it",
        cancel_name="Cancel",
    )
    return bool(dialog.exec_())


def show_add_alternate_menu(
    anchor: QWidget,
    *,
    on_new_rig: Callable[[], None],
    on_duplicate: Callable[[], None],
    on_existing: Callable[[], None],
) -> None:
    menu = QMenu(anchor)
    menu.addAction("New rig reference", on_new_rig)
    menu.addAction("Duplicate from primary", on_duplicate)
    menu.addAction("Pick existing camera…", on_existing)
    menu.exec_(QCursor.pos())


def confirm_delete_shot(
    parent: QWidget,
    *,
    label: str,
    namespaces: Sequence[str],
    kept: Sequence[str] = (),
    undoable: bool,
) -> bool:
    """Confirm deleting a shot, naming the cameras that go with it and the ones
    that stay because another shot is still cut from them."""
    lines = [f"Delete {label}?", ""]
    if namespaces:
        lines.append("Its cameras are removed from the scene too:")
        lines.extend(f"  • {ns}" for ns in namespaces)
    elif not kept:
        lines.append("None of its cameras are still in the scene.")
    if kept:
        lines += ["", "These stay — other shots are cut from them:"]
        lines.extend(f"  • {ns}" for ns in kept)
    if not undoable:
        lines += [
            "",
            "Maya clears the undo queue when a referenced rig is removed, so this "
            "cannot be undone.",
        ]
    dialog = MessageDialogCustomButtons(
        parent,
        "\n".join(lines),
        "Delete Shot",
        has_cancel_button=True,
        ok_name="Delete",
        cancel_name="Cancel",
    )
    return bool(dialog.exec_())


def confirm_sequencer_import(parent: QWidget, report: ImportReport) -> bool:
    """Offer to read a legacy file's Camera Sequencer, naming what the read costs."""
    lines = [
        "This file has shots in Maya's Camera Sequencer but no previs shot list.",
        "",
        "Reading them in gives you the cut as it played:",
        "",
    ]
    lines += [f"  • {line}" for line in report.summary_lines()]
    lines += [
        "",
        "Maya's Camera Sequencer is emptied — the shot list replaces it. The "
        "original file on disk is not touched.",
        "Skip leaves the file alone; you are asked again next time it opens.",
    ]
    dialog = MessageDialogCustomButtons(
        parent,
        "\n".join(lines),
        "Import Camera Sequencer",
        has_cancel_button=True,
        ok_name="Import",
        cancel_name="Skip",
    )
    return bool(dialog.exec_())


def confirm_break_out(parent: QWidget, plan: DeliveryPlan) -> bool:
    """The single confirm break-out shows, whatever the delivery turns out to do."""
    dialog = MessageDialogCustomButtons(
        parent,
        _break_out_message(plan),
        "Break Out Shot",
        has_cancel_button=True,
        ok_name="Break out",
        cancel_name="Cancel",
    )
    return bool(dialog.exec_())


def _break_out_message(plan: DeliveryPlan) -> str:
    """Name every consequence of `plan`, so one confirm covers all of them."""
    lines = [
        f"Break out {plan.code} — {plan.frames} frames, {plan.cut_in}–{plan.cut_out}.",
        "",
    ]
    if plan.sg_shot is None:
        lines.append(
            f"  • Create shot {plan.code} in ShotGrid, in sequence "
            f"{plan.sequence.code}, with its standard task list, assigned "
            f"{_set_list(plan.rlo_sets)}."
        )
    elif plan.recuts:
        lines.append(
            f"  • Re-cut {plan.code} in ShotGrid to {plan.cut_in}–{plan.cut_out}."
        )
    if plan.replaces_rlo:
        lines.append(
            f"  • Replace {plan.destination.name}, keeping the one already "
            "there as a version."
        )
    else:
        lines.append(f"  • Write {plan.destination.name}.")
    lines.append(
        "  • Save this previs file, and reopen it when the break-out finishes."
    )
    return "\n".join([*lines, "", _sets_note(plan)])


def _sets_note(plan: DeliveryPlan) -> str:
    """What the delivered RLO will be dressed with, when previs shows otherwise."""
    if plan.previs_sets == plan.rlo_sets:
        return (
            "Set dressing you moved in previs stays in previs — the RLO "
            "composes its sets from ShotGrid."
        )
    return (
        f"Heads up: previs is laid out against {_set_list(plan.previs_sets)}, but "
        f"{plan.code}'s RLO will compose {_set_list(plan.rlo_sets)} from ShotGrid."
    )


def _set_list(codes: tuple[str, ...]) -> str:
    return ", ".join(codes) if codes else "no set"
