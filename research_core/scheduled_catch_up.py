"""Run the nightly scheduled tasks that were missed while the PC was off, one at a time, in order.

Windows `StartWhenAvailable` starts every missed task at the same moment after boot, so the
producer download, the shared derived update and the forward log collide (2026-11-25, 12-02,
12-03). `StockResearch-CatchUp` replaces it: it runs shortly after logon or resume and calls
`run_catch_up`, which starts each missed task only after the previous one, and the producer,
has finished. The schedule is read from each task's own triggers, never hardcoded here.

The task name must not start with `StockProject-`: `live_producer` treats those as writers.
"""

from __future__ import annotations

import json
import logging
import re
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from research_core.live_producer import PRODUCER_TZ, ProducerBusyError, assert_producer_idle, producer_time, wait_for_producer_idle

LOGGER = logging.getLogger(__name__)

POLL_SECONDS = 30.0
PRODUCER_POLL_SECONDS = 60.0
START_GRACE_SECONDS = 120.0
LOOKBACK_DAYS = 400
HOURS_3 = 3 * 3600.0
# Task Scheduler's DaysOfWeek bitmask: Sunday=1, Monday=2, ... Saturday=64.
_WEEKDAY_BIT = {6: 1, 0: 2, 1: 4, 2: 8, 3: 16, 4: 32, 5: 64}


@dataclass(frozen=True)
class Step:
    """One task of the catch-up sequence."""

    name: str
    wait_cap_seconds: float
    wait_producer: bool = False
    wait_for_finish: bool = True


# The owner-approved order (2026-12-05). The last task is started and left running.
SEQUENCE: tuple[Step, ...] = (
    Step("StockProject-DailyUpdate", HOURS_3, wait_producer=True),
    Step("StockProject-OfficialBackfill", HOURS_3, wait_producer=True),
    Step("StockResearch-SharedDerivedUpdate", HOURS_3),
    Step("StockResearch-MomentumForwardLog", 0.0, wait_for_finish=False),
)


@dataclass(frozen=True)
class Trigger:
    kind: str  # "daily" or "weekly"
    start: datetime
    days_interval: int = 1
    weeks_interval: int = 1
    days_of_week: int = 0


@dataclass(frozen=True)
class TaskInfo:
    name: str
    state: str
    enabled: bool
    last_run: datetime | None
    triggers: tuple[Trigger, ...]


def task_query_command(name: str) -> str:
    if "'" in name:
        raise ValueError(f"unsafe task name: {name!r}")
    return (
        f"$t = Get-ScheduledTask -TaskName '{name}' -ErrorAction SilentlyContinue; "
        "if ($t) { $i = $t | Get-ScheduledTaskInfo; "
        "$last = if ($i.LastRunTime) { $i.LastRunTime.ToString('o') } else { $null }; "
        "[pscustomobject]@{ State = [string]$t.State; Enabled = [bool]$t.Settings.Enabled; LastRunTime = $last; "
        "Triggers = @($t.Triggers | ForEach-Object { [pscustomobject]@{ Type = $_.CimClass.CimClassName; "
        "Enabled = [bool]$_.Enabled; StartBoundary = $_.StartBoundary; DaysOfWeek = $_.DaysOfWeek; "
        "DaysInterval = $_.DaysInterval; WeeksInterval = $_.WeeksInterval } }) } "
        "| ConvertTo-Json -Depth 4 -Compress }"
    )


def _powershell(command: str, timeout: float = 120.0) -> str:
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", command],
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode != 0:
        raise RuntimeError(f"powershell failed ({result.returncode}): {result.stderr.strip()}")
    return result.stdout


def _parse_time(value: str | None) -> datetime | None:
    """A Task Scheduler timestamp; one without an offset is the machine's local (Taipei) time."""
    if not value:
        return None
    text = re.sub(r"(\.\d{6})\d+", r"\1", value.strip())
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    return parsed.astimezone(PRODUCER_TZ) if parsed.tzinfo else parsed.replace(tzinfo=PRODUCER_TZ)


def parse_task_info(name: str, payload: str) -> TaskInfo | None:
    """`TaskInfo` from `task_query_command` output; None when the task does not exist."""
    if not payload.strip():
        return None
    data = json.loads(payload)
    triggers: list[Trigger] = []
    for raw in data.get("Triggers") or []:
        kind_name = str(raw.get("Type") or "")
        start = _parse_time(raw.get("StartBoundary"))
        if start is None or not raw.get("Enabled", True):
            continue
        if kind_name.endswith("DailyTrigger"):
            triggers.append(Trigger("daily", start, days_interval=max(int(raw.get("DaysInterval") or 1), 1)))
        elif kind_name.endswith("WeeklyTrigger"):
            triggers.append(
                Trigger(
                    "weekly",
                    start,
                    weeks_interval=max(int(raw.get("WeeksInterval") or 1), 1),
                    days_of_week=int(raw.get("DaysOfWeek") or 0),
                )
            )
    return TaskInfo(
        name=name,
        state=str(data.get("State") or ""),
        enabled=bool(data.get("Enabled", True)),
        last_run=_parse_time(data.get("LastRunTime")),
        triggers=tuple(triggers),
    )


def query_task(name: str) -> TaskInfo | None:
    return parse_task_info(name, _powershell(task_query_command(name)))


def start_task(name: str) -> None:
    if "'" in name:
        raise ValueError(f"unsafe task name: {name!r}")
    _powershell(f"Start-ScheduledTask -TaskName '{name}'")


def latest_occurrence(info: TaskInfo, now: datetime) -> datetime | None:
    """The most recent scheduled start at or before `now` over all daily/weekly triggers."""
    local = producer_time(now)
    best: datetime | None = None
    for trigger in info.triggers:
        start = producer_time(trigger.start)
        for back in range(LOOKBACK_DAYS):
            day = local.date() - timedelta(days=back)
            if day < start.date():
                break
            candidate = datetime.combine(day, start.timetz()).replace(tzinfo=PRODUCER_TZ)
            if candidate > local or candidate < start:
                continue
            if trigger.kind == "daily":
                if (day - start.date()).days % trigger.days_interval:
                    continue
            else:
                if not trigger.days_of_week & _WEEKDAY_BIT[day.weekday()]:
                    continue
                first_week = start.date() - timedelta(days=(start.weekday() + 1) % 7)
                this_week = day - timedelta(days=(day.weekday() + 1) % 7)
                if ((this_week - first_week).days // 7) % trigger.weeks_interval:
                    continue
            if best is None or candidate > best:
                best = candidate
            break
    return best


def is_missed(info: TaskInfo, now: datetime) -> tuple[bool, datetime | None]:
    occurrence = latest_occurrence(info, now)
    if occurrence is None:
        return False, None
    return info.last_run is None or producer_time(info.last_run) < occurrence, occurrence


@dataclass
class Runtime:
    """Injection points; the defaults talk to Windows."""

    query: Callable[[str], TaskInfo | None] = query_task
    start: Callable[[str], None] = start_task
    clock: Callable[[], datetime] = producer_time
    sleep: Callable[[float], None] = time.sleep
    producer_check: Callable[[], None] = assert_producer_idle
    poll_seconds: float = POLL_SECONDS
    producer_poll_seconds: float = PRODUCER_POLL_SECONDS
    start_grace_seconds: float = START_GRACE_SECONDS


def _wait_until_not_running(step: Step, started_at: datetime | None, rt: Runtime) -> bool:
    """Poll the task until it stops running; False when the cap passes first.

    After a start the state can lag, so a task not yet seen running counts as finished only once
    its last run is at or after the start or the grace period has passed.
    """
    began = rt.clock()
    seen_running = started_at is None
    while True:
        info = rt.query(step.name)
        elapsed = (rt.clock() - began).total_seconds()
        if info is None:
            return True
        if info.state == "Running":
            seen_running = True
        elif seen_running or (info.last_run is not None and started_at is not None and info.last_run >= started_at):
            return True
        elif elapsed >= rt.start_grace_seconds:
            return True
        if elapsed >= step.wait_cap_seconds:
            return False
        rt.sleep(rt.poll_seconds)


def _wait_producer_idle(step: Step, rt: Runtime) -> bool:
    """True once the producer is idle; False when it is still busy at the step's cap."""
    deadline = rt.clock() + timedelta(seconds=step.wait_cap_seconds)
    try:
        wait_for_producer_idle(
            deadline,
            poll_seconds=rt.producer_poll_seconds,
            check=rt.producer_check,
            clock=rt.clock,
            sleep=rt.sleep,
        )
    except ProducerBusyError as error:
        LOGGER.warning("producer still busy after %.0fh wait (%s)", step.wait_cap_seconds / 3600, error)
        return False
    return True


def describe(info: TaskInfo | None, now: datetime) -> tuple[str, datetime | None]:
    """(action, latest occurrence): skip-missing, skip-disabled, wait, start or skip-not-missed."""
    if info is None:
        return "skip-missing", None
    if not info.enabled or info.state == "Disabled":
        return "skip-disabled", None
    if info.state == "Running":
        return "wait", None
    missed, occurrence = is_missed(info, now)
    return ("start" if missed else "skip-not-missed"), occurrence


def _stamp(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat(timespec="seconds")


def plan(rt: Runtime | None = None, sequence: tuple[Step, ...] = SEQUENCE) -> list[tuple[str, str]]:
    """Log what a run would do given the current state; starts and waits for nothing."""
    rt = rt or Runtime()
    now = rt.clock()
    rows: list[tuple[str, str]] = []
    for step in sequence:
        info = rt.query(step.name)
        action, occurrence = describe(info, now)
        detail = action
        if info is not None:
            detail += f" state={info.state} last_run={_stamp(info.last_run)} latest_occurrence={_stamp(occurrence)}"
        LOGGER.info("plan %s: %s", step.name, detail)
        rows.append((step.name, action))
    return rows


def run_catch_up(rt: Runtime | None = None, sequence: tuple[Step, ...] = SEQUENCE) -> list[tuple[str, str]]:
    """Run the sequence; returns (task, outcome) rows.

    Outcomes: started, waited, timeout, producer-busy, deferred, skip-*. When a task is still
    running at its cap, or the producer is still writing after it, every later task is
    `deferred`: it is not started, so it keeps its missed occurrence and the next catch-up
    (next logon or resume) or its own next scheduled time runs it. Starting it anyway would
    repeat the collision this module exists to prevent.

    Every start is also preceded by a producer-idle wait, whatever happened earlier in this
    run: Task Scheduler can mark a producer task Ready (with a fresh LastRunTime) while its
    python writer is still alive, so a later run that skips both producer tasks as not
    missed must still not start a deferred downstream task over that writer.
    """
    rt = rt or Runtime()
    outcomes: list[tuple[str, str]] = []
    blocked_by: str | None = None
    for step in sequence:
        if blocked_by is not None:
            LOGGER.warning("%s deferred: %s is not finished; it stays missed for the next catch-up", step.name, blocked_by)
            outcomes.append((step.name, "deferred"))
            continue
        info = rt.query(step.name)
        action, occurrence = describe(info, rt.clock())
        outcome = action
        if action == "start":
            LOGGER.info("%s missed the %s occurrence; checking the producer is idle first", step.name, _stamp(occurrence))
            if not _wait_producer_idle(step, rt):
                LOGGER.warning("%s not started: the producer is still writing; deferring it and later tasks", step.name)
                outcomes.append((step.name, "producer-busy"))
                blocked_by = "the producer"
                continue
            # The wait can be long (the weekday 18:00-18:45 window, a backfill writer), and the
            # task's own trigger may have run it meanwhile: re-read it before starting a second copy.
            info = rt.query(step.name)
            action, occurrence = describe(info, rt.clock())
            outcome = action
            if action != "start":
                LOGGER.info("%s changed while waiting for the producer (%s); not starting it", step.name, action)
        if action == "start":
            LOGGER.info("%s: producer idle; starting it", step.name)
            started_at = rt.clock()
            rt.start(step.name)
            outcome = "started"
            if step.wait_for_finish and not _wait_until_not_running(step, started_at, rt):
                LOGGER.warning("%s still running after %.0fh; deferring later tasks", step.name, step.wait_cap_seconds / 3600)
                outcome = "timeout"
        elif action == "wait":
            LOGGER.info("%s is already running; waiting for it", step.name)
            outcome = "waited"
            if not _wait_until_not_running(step, None, rt):
                LOGGER.warning("%s still running after %.0fh; deferring later tasks", step.name, step.wait_cap_seconds / 3600)
                outcome = "timeout"
        else:
            LOGGER.info("%s: %s", step.name, action)
        if outcome == "timeout":
            blocked_by = step.name
        elif outcome in ("started", "waited") and step.wait_producer:
            LOGGER.info("waiting for the producer to be idle after %s", step.name)
            if not _wait_producer_idle(step, rt):
                outcome = "producer-busy"
                blocked_by = f"the producer (after {step.name})"
        outcomes.append((step.name, outcome))
    LOGGER.info("catch-up done: %s", ", ".join(f"{n}={o}" for n, o in outcomes))
    return outcomes


def is_windows() -> bool:
    return sys.platform == "win32"
