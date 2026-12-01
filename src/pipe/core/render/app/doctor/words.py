"""The Farm Doctor's findings in an artist's words."""

from __future__ import annotations

import re
import time

from pipe.core.farm_doctor import diagnose
from pipe.core.farm_doctor.blades import Failure
from pipe.core.farm_doctor.diagnose import MAX_ATTEMPTS, Cause, Diagnosis, Remedy
from pipe.core.farm_doctor.policy import Action, Plan

# The doctor's words are a TD's. Artists see these instead, by cause key:
# (what went wrong, what it means and what to do).
_CAUSE_WORDS = {
    "disk_quota": (
        "Disk Quota Exceeded",
        "The folder it saves to has used up its storage limit (quota). Free up "
        "space there, then retry.",
    ),
    "shared_disk_full": (
        "Shared drive is full",
        "The shared drive it saves to is full. Free up space there, then retry.",
    ),
    "blade_disk_full": (
        "Machine's disk is full",
        "The farm machine's own disk is full. It should work on another machine.",
    ),
    "license": (
        "No license available",
        "Every license was in use for a moment. It works once one frees up.",
    ),
    "cook_error": (
        "Error in the Houdini scene",
        "A node in the hip file has an error, shown below. Fix it, then retry or "
        "send again.",
    ),
    "out_of_memory": (
        "Ran out of memory",
        "It needed more memory than the machine had free. It should work on a "
        "machine with more free memory.",
    ),
    "lost": (
        "Machine crashed (Lost the command)",
        "The machine went down partway through, often from running out of memory. "
        "It should work on another machine.",
    ),
    "crash": (
        "Crashed",
        "The renderer or Houdini crashed. This usually works on the next try.",
    ),
    "gpu": (
        "Graphics card error",
        "The machine's graphics card failed or ran out of memory. It should work on "
        "another machine.",
    ),
    "storage": (
        "Couldn't reach the shared drive",
        "The machine lost its connection to the shared drive. It should work on "
        "another machine.",
    ),
    "command_not_found": (
        "Software missing on the machine",
        "The machine is missing a program the task runs. If every machine is "
        "missing it, the job was set up wrong: tell a TD.",
    ),
    "missing_file": (
        "A file is missing",
        "It couldn't find a file it needs. If that happens on several machines, the "
        "file really is missing: publish it or fix the path, then retry.",
    ),
    "python_error": (
        "Pipeline script error",
        "A pipeline script hit an error. If it happens on several machines, the "
        "scene or the script needs fixing: tell a TD if it isn't yours.",
    ),
    "stopped": (
        "Stopped",
        "It was stopped partway, as when someone retries or kills it, or someone "
        "sits down at the machine. It works on the next try.",
    ),
    "unknown": (
        "Unrecognized error",
        "The Farm Doctor doesn't recognize this error. Read the log below.",
    ),
}


# The doctor's journal keeps a cause's label, not its key.
KEY_OF_LABEL = {
    cause.label: cause.key
    for cause in vars(diagnose).values()
    if isinstance(cause, Cause)
} | {"Its blade stopped reporting": "lost"}


ACTION_WORDS = {
    Action.RETRY: "Retry now",
    Action.WAIT: "Retry",
    Action.HOLD: "Needs a fix",
}


_AVOIDED = re.compile(r"!'([^']+)'")


# A blade a task was sent to alone: 'yoshi', not after a "!".
_PINNED = re.compile(r"(?:^|&& |\s)'([^']+)'")


_MEMORY = re.compile(r"@\.mem > (\d+)")


def cause_words(key: str) -> tuple[str, str]:
    return _CAUSE_WORDS.get(key, _CAUSE_WORDS["unknown"])


def cause_label(key: str) -> str:
    return cause_words(key)[0] if key else ""


def why(d: Diagnosis) -> str:
    """Why the task got its verdict, in an artist's words."""
    cause = d.latest.cause
    advice = cause_words(cause.key)[1]
    if d.verdict is not diagnose.Verdict.PERSON or cause.remedy is Remedy.PERSON:
        return advice
    if cause.blade_limit is not None and len(d.same_way_blades) >= cause.blade_limit:
        return (
            f"It failed the same way on {len(d.same_way_blades)} different machines, "
            "so the problem is in the task, not the machines."
        )
    if d.attempts >= MAX_ATTEMPTS:
        return f"It's still failing after {d.attempts} tries."
    return advice


def next_step(plan: Plan) -> str:
    """What happens to the task next, in a sentence."""
    if plan.action is Action.HOLD:
        if plan.diagnosis.verdict is not diagnose.Verdict.PERSON:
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
        if latest.cause.key == "lost":
            return (
                f"Exit code {latest.exit_code}: the machine restarted, and Tractor "
                "lost track of the task."
            )
        if latest.cause.key == "stopped":
            return f"Exit code {latest.exit_code}: Tractor stopped the task."
    return latest.evidence


def machine_evidence(failure: Failure) -> str:
    """The failure's log line, or what its exit code means."""
    if failure.cause == "lost" and failure.evidence.startswith(
        ("Exit code", "The log")
    ):
        return "The machine restarted, and Tractor lost track of the task."
    return failure.evidence


def failure_label(failure: Failure) -> str:
    return cause_label(failure.cause)


def who(by: str) -> str:
    """Who retried: "Automatic" for the Farm Doctor, else the artist."""
    return "Automatic" if by == "doctor" else by.split(" (")[0]


def result_words(result: str) -> str:
    if result == "retried":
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


def count(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else many or one + 's'}"
