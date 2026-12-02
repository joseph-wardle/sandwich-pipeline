"""Why a machine lost its tasks, from those tasks' logs."""

from __future__ import annotations

import html
import re
from collections import Counter
from dataclasses import dataclass

from pipe.core import tractor
from pipe.core.farm_doctor.blades import BladeHealth
from pipe.core.render.app import widgets
from pipe.core.render.app.doctor import words
from pipe.core.render.app.doctor.tries import log_request

# The cause the doctor gives a task its machine lost (exit code 223).
LOST = "lost"
# husk's progress stamp, "[16:02:43/0:00]": the time, then how long it has rendered.
_HUSK_TIMER = re.compile(r"\[\d\d:\d\d:\d\d/(\d+):(\d\d)\]")


@dataclass(frozen=True)
class _Lost:
    """A task a machine lost, as its log shows it."""

    started: float
    # What it was doing when it was lost, in a few words.
    doing: str


@dataclass(frozen=True)
class LostReport:
    lost: tuple[_Lost, ...]
    # When the machine last booted, if Tractor says.
    booted: float | None


def read_lost(health: BladeHealth) -> LostReport:
    """On a pool thread: what the logs of the machine's lost tasks show."""
    failures = [f for f in health.failures if f.cause == LOST]
    wanted = {f.key for f in failures}
    lost = []
    for request in {r for f in failures if (r := log_request(f))}:
        try:
            log = tractor.task_log(request.owner, request.jid, request.tid)
        except tractor.FarmError:
            continue
        found = tractor.attempts(log)
        lost += [_Lost(a.started, _doing(a.text)) for a in found if a.key in wanted]
    try:
        booted = tractor.blade_booted(health.blade.name)
    except tractor.FarmError:
        booted = None
    return LostReport(tuple(sorted(lost, key=lambda x: x.started)), booted)


def _doing(text: str) -> str:
    """What a cut-off attempt was doing, from the end of its output."""
    lines = [ln for ln in text.splitlines() if ln.strip() and not ln.startswith("+")]
    last = lines[-1] if lines else ""
    if "[denoise]" in last:
        return "denoising"
    timers = _HUSK_TIMER.findall(text)
    if timers:
        minutes, seconds = timers[-1]
        if int(minutes) == 0 and int(seconds) < 30:
            return "just starting to render"
        return f"rendering, {minutes}:{seconds} in"
    if "husk" in text:
        return "loading the scene to render"
    if "hou." in text or "hython" in text:
        return "cooking in Houdini"
    return "running"


def why_lost(health: BladeHealth, report: LostReport | None) -> str:
    """Why the machine lost its tasks, as far as their logs and Tractor show."""
    failures = [f for f in health.failures if f.cause == LOST]
    if not failures:
        return ""
    heading = (
        f"<p><b>Why it lost {widgets.count(len(failures), 'task')}:</b> exit code 223 means "
        "Tractor's service on the machine stopped while a task was running. When the "
        "service came back, it couldn't tell whether the task had finished, so it "
        "marked it failed.</p>"
    )
    if report is None:
        return heading + "<p><i>Reading the lost tasks' logs…</i></p>"
    points = []
    starts = [x.started for x in report.lost]
    gaps = sorted(b - a for a, b in zip(starts, starts[1:]) if b > a)
    if len(starts) >= 3 and gaps and gaps[len(gaps) // 2] < 10 * 60:
        points.append(
            f"It lost {len(starts)} tasks between {words.clock(starts[0])} and "
            f"{words.clock(starts[-1])}, taking on a new one about every "
            f"{max(gaps[len(gaps) // 2] / 60, 1):.0f} min. So the service kept "
            "restarting, rather than crashing once."
        )
    doing = Counter(
        "rendering" if x.doing.startswith("rendering,") else x.doing
        for x in report.lost
    )
    if doing:
        listed = ", ".join(f"{n} {kind}" for kind, n in doing.most_common())
        points.append(f"When they were lost: {listed}.")
    jobs = {f.jid for f in failures}
    kinds = {f.task.split(" ")[0] for f in failures}
    if len(jobs) > 1 or len(kinds) > 1:
        points.append(
            f"They were {' and '.join(sorted(k.lower() for k in kinds))} tasks from "
            f"{widgets.count(len(jobs), 'job')}, so the cause is the machine, not a scene."
        )
    last = max(f.when for f in failures)
    started = health.blade.service_started
    if report.booted and report.booted > last:
        points.append(
            f"The machine rebooted at {words.clock(report.booted)}, after its last lost "
            "task, and has lost none since."
        )
    elif started and started > last:
        points.append(
            f"Tractor's service on it last restarted at {words.clock(started)}."
        )
    elif report.booted:
        points.append(
            f"It hasn't rebooted since then (last booted {words.clock(report.booted)})."
        )
    if doing and doing.most_common(1)[0][0] == "denoising":
        likely = (
            "Most likely, denoising ran the machine out of memory, and the system "
            "stopped Tractor's service along with it."
        )
    else:
        likely = (
            "Most likely, Tractor's service on this machine kept crashing or being "
            "stopped, often from running out of memory as a task loads. A reboot "
            "usually clears it; if it comes back, report the machine to the lab admins."
        )
    items = "".join(f"<li>{html.escape(point)}</li>" for point in points)
    return (
        heading
        + (f"<ul>{items}</ul>" if items else "")
        + f"<p>{html.escape(likely)}</p>"
    )
