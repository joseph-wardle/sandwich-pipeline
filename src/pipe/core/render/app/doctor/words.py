"""The Farm Doctor's findings in an artist's words."""

from __future__ import annotations

import re
import time

from pipe.core.farm_doctor.blades import Failure
from pipe.core.farm_doctor.diagnose import CAUSES, LOST, STOPPED, UNKNOWN, Diagnosis
from pipe.core.farm_doctor.policy import Action, Plan
from pipe.core.farm_doctor.records import RETRIED

_BY_KEY = {cause.key: cause for cause in CAUSES}
# The doctor's journal keeps a cause's label, not its key.
_BY_LABEL = {cause.label: cause for cause in CAUSES}

ACTION_WORDS = {
    Action.RETRY: "Retry now",
    Action.WAIT: "Retry",
    Action.HOLD: "Needs a fix",
}

# What a retry's service keys ask: machines kept off, one it was sent to alone
# ('yoshi', not after a "!"), and free memory.
_AVOIDED = re.compile(r"!'([^']+)'")
_PINNED = re.compile(r"(?:^|&& |\s)'([^']+)'")
_MEMORY = re.compile(r"@\.mem > (\d+)")


def cause_label(key: str) -> str:
    """The artist's label of the cause a failure's `key` names."""
    return _BY_KEY.get(key, UNKNOWN).artist_label


def journal_cause(label: str) -> str:
    """The artist's label of the cause a journal entry names by its TD label."""
    cause = _BY_LABEL.get(label)
    return cause.artist_label if cause else label


def next_step(plan: Plan) -> str:
    """What happens to the task next, in a sentence."""
    if plan.action is Action.HOLD:
        if not plan.diagnosis.needs_person:
            return "Its job is paused, so it won't be retried."
        return "Needs a fix: retrying won't help until someone fixes it."
    if not plan.steers:
        where = "on any machine"
    elif plan.needs_memory:
        where = "on a machine with more free memory"
    else:
        where = "on a different machine"
    if plan.avoid:
        where += f", not {either(plan.avoid)}"
    if plan.action is Action.WAIT:
        return f"Will be retried at {clock(plan.retry_at)}, {where}."
    return f"Will be retried now, {where}."


def evidence(d: Diagnosis) -> str:
    """The log line that shows the cause, or what the exit code means."""
    latest = d.latest
    if latest.attempt.number and latest.evidence.startswith(
        ("Exit code", "The log stops")
    ):
        if latest.cause is LOST:
            return (
                f"Exit code {latest.exit_code}: the machine restarted, and Tractor "
                "lost track of the task."
            )
        if latest.cause is STOPPED:
            return f"Exit code {latest.exit_code}: Tractor stopped the task."
    return latest.evidence


def machine_evidence(failure: Failure) -> str:
    """The failure's log line, or what its exit code means."""
    if failure.cause == LOST.key and failure.evidence.startswith(
        ("Exit code", "The log")
    ):
        return "The machine restarted, and Tractor lost track of the task."
    return failure.evidence


def who(by: str) -> str:
    """Who retried: "Automatic" for the Farm Doctor, else the artist."""
    return "Automatic" if by == "doctor" else by.split(" (")[0]


def result_words(result: str) -> str:
    if result == RETRIED:
        return "Retried"
    if result == "would retry (watching only)":
        return "Would retry (only watching)"
    if result.startswith("would retry ("):
        return "Not retried: no Tractor login"
    if result.startswith("skipped: it is "):
        state = result.removeprefix("skipped: it is ").split(" now")[0]
        return f"Skipped: already {state}"
    if result.startswith("failed: "):
        return "Failed: " + result.removeprefix("failed: ")
    if result == "freed":
        return "Freed: it couldn't start on its hyperfocus machine"
    return result.capitalize()


def kept_off(services: str) -> str:
    """What a retry's service keys asked for, in words."""
    machines = list(dict.fromkeys(_AVOIDED.findall(services)))
    memory = [int(m) for m in _MEMORY.findall(services)]
    pinned = list(dict.fromkeys(_PINNED.findall(services)))
    parts = [f"Only on {either(tuple(pinned))} (hyperfocus)"] if pinned else []
    if machines:
        parts.append(f"Not on {either(tuple(machines))}")
    if memory:
        parts.append(f"needs {max(memory)} GB free memory")
    return "; ".join(parts)


def either(names: tuple[str, ...]) -> str:
    """'a', 'a or b', 'a, b or c', or 'a, b, c or 2 others'."""
    shown = list(names[-3:])
    if len(names) > 3:
        return f"{', '.join(shown)} or {len(names) - 3} others"
    return shown[0] if len(shown) == 1 else f"{', '.join(shown[:-1])} or {shown[-1]}"


def ago(seconds: float) -> str:
    if seconds < 3600:
        return f"{seconds / 60:.0f} min"
    if seconds < 2 * 86400:
        return f"{seconds / 3600:.0f} h"
    return f"{seconds / 86400:.0f} days"


def clock(when: float | None) -> str:
    return time.strftime("%H:%M", time.localtime(when)) if when else "?"


def when(seconds: float) -> str:
    """A time, with its day when it isn't today."""
    if time.strftime("%x", time.localtime(seconds)) == time.strftime("%x"):
        return clock(seconds)
    return time.strftime("%b %d %H:%M", time.localtime(seconds))
