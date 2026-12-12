from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime, timedelta

import pytest

from research_core import scheduled_catch_up as cu
from research_core.live_producer import PRODUCER_TZ, ProducerBusyError


def at(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=PRODUCER_TZ)


WEEKDAYS = 2 | 4 | 8 | 16 | 32  # Monday..Friday


def weekly(hhmm: str, mask: int = WEEKDAYS) -> cu.Trigger:
    return cu.Trigger("weekly", at(f"2026-08-03T{hhmm}:00"), days_of_week=mask)


def info(name: str, state: str = "Ready", last: str | None = None, triggers: list[cu.Trigger] | None = None, enabled: bool = True) -> cu.TaskInfo:
    return cu.TaskInfo(name, state, enabled, at(last) if last else None, tuple(triggers or [weekly("18:00")]))


# 2026-12-05 is a Saturday; 2026-12-04 is a Friday.
def test_latest_occurrence_weekly_skips_weekend() -> None:
    assert cu.latest_occurrence(info("t"), at("2026-12-05T10:00:00")) == at("2026-12-04T18:00:00")


def test_latest_occurrence_today_not_yet_due() -> None:
    assert cu.latest_occurrence(info("t"), at("2026-12-04T17:00:00")) == at("2026-12-03T18:00:00")


def test_latest_occurrence_daily_and_interval() -> None:
    trig = cu.Trigger("daily", at("2026-12-01T18:25:00"), days_interval=2)
    assert cu.latest_occurrence(info("t", triggers=[trig]), at("2026-12-05T10:00:00")) == at("2026-12-05T00:00:00").replace(hour=18, minute=25) - timedelta(
        days=2
    )
    daily = cu.Trigger("daily", at("2026-08-01T18:25:00"))
    assert cu.latest_occurrence(info("t", triggers=[daily]), at("2026-12-05T10:00:00")) == at("2026-12-04T18:25:00")


def test_latest_occurrence_none_before_start_or_no_triggers() -> None:
    assert cu.latest_occurrence(info("t", triggers=[weekly("18:00")]), at("2026-07-01T10:00:00")) is None
    assert cu.latest_occurrence(cu.TaskInfo("t", "Ready", True, None, ()), at("2026-12-05T10:00:00")) is None


def test_is_missed() -> None:
    now = at("2026-12-05T10:00:00")
    assert cu.is_missed(info("t", last="2026-12-03T18:01:00"), now)[0]
    assert not cu.is_missed(info("t", last="2026-12-04T18:00:05"), now)[0]
    assert cu.is_missed(info("t", last=None), now)[0]


def test_parse_task_info_and_missing() -> None:
    payload = json.dumps({
        "State": "Ready",
        "Enabled": True,
        "LastRunTime": "2026-12-04T18:00:03.1234567",
        "Triggers": [
            {"Type": "MSFT_TaskWeeklyTrigger", "Enabled": True, "StartBoundary": "2026-10-19T20:30:00+08:00", "DaysOfWeek": 62, "WeeksInterval": 1},
            {"Type": "MSFT_TaskDailyTrigger", "Enabled": True, "StartBoundary": "2026-10-19T18:25:00", "DaysInterval": 1},
            {"Type": "MSFT_TaskLogonTrigger", "Enabled": True, "StartBoundary": None},
        ],
    })
    parsed = cu.parse_task_info("x", payload)
    assert parsed is not None
    assert parsed.last_run == at("2026-12-04T18:00:03.123456")
    assert [t.kind for t in parsed.triggers] == ["weekly", "daily"]
    assert parsed.triggers[0].days_of_week == 62
    assert cu.parse_task_info("x", "  ") is None


class Fake:
    """Simulated Task Scheduler; time advances only through sleep."""

    def __init__(self, tasks: dict[str, cu.TaskInfo | None], run_seconds: dict[str, float]) -> None:
        self.now = at("2026-12-05T10:00:00")
        self.tasks = tasks
        self.run_seconds = run_seconds
        self.running_until: dict[str, datetime] = {}
        self.events: list[str] = []
        self.producer_busy_until: datetime | None = None
        self.on_sleep: list[Callable[[], None]] = []

    def query(self, name: str) -> cu.TaskInfo | None:
        task = self.tasks[name]
        if task is None:
            return None
        end = self.running_until.get(name)
        if end is not None and self.now >= end:
            del self.running_until[name]
            task = self.tasks[name] = cu.TaskInfo(name, "Ready", task.enabled, end, task.triggers)
        return task

    def start(self, name: str) -> None:
        self.events.append(f"start {name}")
        task = self.tasks[name]
        assert task is not None
        for other in self.running_until:
            raise AssertionError(f"{name} started while {other} running")
        self.running_until[name] = self.now + timedelta(seconds=self.run_seconds[name])
        self.tasks[name] = cu.TaskInfo(name, "Running", task.enabled, task.last_run, task.triggers)

    def sleep(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)
        for hook in list(self.on_sleep):
            hook()

    def producer_check(self) -> None:
        self.events.append("producer-check")
        if self.producer_busy_until and self.now < self.producer_busy_until:
            raise ProducerBusyError("orphan writer")

    def runtime(self) -> cu.Runtime:
        return cu.Runtime(
            query=self.query,
            start=self.start,
            clock=lambda: self.now,
            sleep=self.sleep,
            producer_check=self.producer_check,
            start_grace_seconds=60.0,
        )


def all_missed(run_seconds: dict[str, float] | None = None, overrides: dict[str, cu.TaskInfo | None] | None = None) -> Fake:
    tasks: dict[str, cu.TaskInfo | None] = {
        "StockProject-DailyUpdate": info("StockProject-DailyUpdate", last="2026-12-03T18:00:00"),
        "StockProject-OfficialBackfill": info(
            "StockProject-OfficialBackfill", last="2026-12-03T18:25:00", triggers=[cu.Trigger("daily", at("2026-08-03T18:25:00"))]
        ),
        "StockResearch-SharedDerivedUpdate": info("StockResearch-SharedDerivedUpdate", last="2026-12-03T20:30:00", triggers=[weekly("20:30")]),
        "StockResearch-MomentumForwardLog": info("StockResearch-MomentumForwardLog", last="2026-12-03T21:00:00", triggers=[weekly("21:00")]),
    }
    tasks.update(overrides or {})
    return Fake(tasks, run_seconds or {name: 600.0 for name in tasks})


def test_runs_missed_tasks_in_order_one_at_a_time() -> None:
    fake = all_missed()
    outcomes = cu.run_catch_up(fake.runtime())
    assert [o for _, o in outcomes] == ["started"] * 4
    assert [e for e in fake.events if e.startswith("start")] == [f"start {s.name}" for s in cu.SEQUENCE]
    # producer verified idle after both producer tasks, before the next start
    assert fake.events.index("producer-check") < fake.events.index("start StockProject-OfficialBackfill")


def test_last_task_is_not_waited_for() -> None:
    fake = all_missed({
        "StockProject-DailyUpdate": 60,
        "StockProject-OfficialBackfill": 60,
        "StockResearch-SharedDerivedUpdate": 60,
        "StockResearch-MomentumForwardLog": 99999,
    })
    before = fake.now
    cu.run_catch_up(fake.runtime())
    assert fake.now - before < timedelta(hours=1)
    assert "StockResearch-MomentumForwardLog" in fake.running_until


def test_nothing_missed_exits_fast() -> None:
    fake = all_missed()
    for name, task in list(fake.tasks.items()):
        assert task is not None
        fake.tasks[name] = cu.TaskInfo(name, "Ready", True, at("2026-12-05T09:00:00"), task.triggers)
    start = fake.now
    outcomes = cu.run_catch_up(fake.runtime())
    assert {o for _, o in outcomes} == {"skip-not-missed"}
    assert fake.now == start
    assert not [e for e in fake.events if e.startswith("start")]


def test_missing_and_disabled_skipped() -> None:
    disabled = info("StockResearch-SharedDerivedUpdate", state="Disabled", last="2026-12-01T20:30:00", triggers=[weekly("20:30")], enabled=False)
    fake = all_missed(overrides={"StockProject-DailyUpdate": None, "StockResearch-SharedDerivedUpdate": disabled})
    outcomes = dict(cu.run_catch_up(fake.runtime()))
    assert outcomes["StockProject-DailyUpdate"] == "skip-missing"
    assert outcomes["StockResearch-SharedDerivedUpdate"] == "skip-disabled"
    assert outcomes["StockProject-OfficialBackfill"] == "started"


def test_running_task_is_waited_for_not_started() -> None:
    running = info("StockProject-DailyUpdate", state="Running", last="2026-12-03T18:00:00")
    fake = all_missed(overrides={"StockProject-DailyUpdate": running})
    fake.running_until["StockProject-DailyUpdate"] = fake.now + timedelta(minutes=20)
    outcomes = dict(cu.run_catch_up(fake.runtime()))
    assert outcomes["StockProject-DailyUpdate"] == "waited"
    assert "start StockProject-DailyUpdate" not in fake.events


def test_orphan_producer_is_waited_out() -> None:
    fake = all_missed()
    fake.producer_busy_until = fake.now + timedelta(minutes=50)
    cu.run_catch_up(fake.runtime())
    assert fake.now >= at("2026-12-05T10:50:00")


def test_wait_cap_timeout_defers_downstream_and_next_run_catches_up() -> None:
    fake = all_missed({
        "StockProject-DailyUpdate": 10 * 3600,
        "StockProject-OfficialBackfill": 60,
        "StockResearch-SharedDerivedUpdate": 60,
        "StockResearch-MomentumForwardLog": 60,
    })
    outcomes = dict(cu.run_catch_up(fake.runtime()))
    assert outcomes["StockProject-DailyUpdate"] == "timeout"
    later = [s.name for s in cu.SEQUENCE[1:]]
    assert all(outcomes[name] == "deferred" for name in later)
    assert [e for e in fake.events if e.startswith("start")] == ["start StockProject-DailyUpdate"]
    # Deferred tasks keep their missed occurrence: the next catch-up, once the upstream is done, starts them.
    fake.sleep(8 * 3600)
    second = dict(cu.run_catch_up(fake.runtime()))
    assert second["StockProject-DailyUpdate"] == "skip-not-missed"
    assert all(second[name] == "started" for name in later)


def test_producer_still_busy_defers_downstream() -> None:
    fake = all_missed()
    fake.producer_busy_until = fake.now + timedelta(hours=20)  # e.g. a long backfill writer
    outcomes = dict(cu.run_catch_up(fake.runtime()))
    assert outcomes["StockProject-DailyUpdate"] == "producer-busy"
    assert all(outcomes[s.name] == "deferred" for s in cu.SEQUENCE[1:])
    assert not [e for e in fake.events if e.startswith("start")]  # nothing starts over a live writer


def test_orphan_writer_keeps_deferring_across_runs_until_it_exits() -> None:
    """Run 1 defers; run 2 sees the producer task Ready but its writer alive and defers again; run 3 starts."""
    fake = all_missed({
        "StockProject-DailyUpdate": 4 * 3600,
        "StockProject-OfficialBackfill": 60,
        "StockResearch-SharedDerivedUpdate": 60,
        "StockResearch-MomentumForwardLog": 60,
    })
    # Backfill already ran for its latest occurrence, so later runs skip both producer tasks.
    backfill = fake.tasks["StockProject-OfficialBackfill"]
    assert backfill is not None
    fake.tasks["StockProject-OfficialBackfill"] = cu.TaskInfo(backfill.name, "Ready", True, at("2026-12-04T18:25:05"), backfill.triggers)
    downstream = ["StockResearch-SharedDerivedUpdate", "StockResearch-MomentumForwardLog"]

    first = dict(cu.run_catch_up(fake.runtime()))
    assert first["StockProject-DailyUpdate"] == "timeout"
    assert all(first[name] == "deferred" for name in downstream)

    # The Windows task has ended (Ready, LastRunTime updated) but its python writer lives on.
    fake.sleep(2 * 3600)
    fake.producer_busy_until = fake.now + timedelta(hours=5)
    second = dict(cu.run_catch_up(fake.runtime()))
    assert second["StockProject-DailyUpdate"] == "skip-not-missed"
    assert second["StockProject-OfficialBackfill"] == "skip-not-missed"
    assert second["StockResearch-SharedDerivedUpdate"] == "producer-busy"
    assert second["StockResearch-MomentumForwardLog"] == "deferred"
    assert not [e for e in fake.events if e.startswith("start StockResearch")]

    fake.sleep(3 * 3600)  # the writer has exited; it is now past 18:25, so the backfill is due again
    third = dict(cu.run_catch_up(fake.runtime()))
    assert all(third[name] == "started" for name in downstream)
    assert [e for e in fake.events if e.startswith("start")] == [f"start {s.name}" for s in cu.SEQUENCE]


def test_task_run_by_its_own_trigger_while_waiting_is_not_started_again() -> None:
    fake = all_missed()
    daily = fake.tasks["StockProject-DailyUpdate"]
    assert daily is not None
    fake.tasks["StockProject-DailyUpdate"] = cu.TaskInfo(daily.name, "Ready", True, at("2026-12-04T18:00:05"), daily.triggers)
    fake.producer_busy_until = fake.now + timedelta(minutes=40)
    regular_run = fake.now + timedelta(minutes=10)

    def regular_trigger() -> None:
        # The backfill's own trigger runs and finishes it while the catch-up waits for the producer.
        backfill = fake.tasks["StockProject-OfficialBackfill"]
        assert backfill is not None
        if fake.now >= regular_run and backfill.last_run is not None and backfill.last_run < regular_run:
            fake.tasks[backfill.name] = cu.TaskInfo(backfill.name, "Ready", True, regular_run, backfill.triggers)

    fake.on_sleep.append(regular_trigger)
    outcomes = dict(cu.run_catch_up(fake.runtime()))
    assert outcomes["StockProject-OfficialBackfill"] == "skip-not-missed"
    assert "start StockProject-OfficialBackfill" not in fake.events
    assert outcomes["StockResearch-SharedDerivedUpdate"] == "started"


def test_query_command_rejects_quotes() -> None:
    with pytest.raises(ValueError):
        cu.task_query_command("a'b")


def test_plan_starts_nothing() -> None:
    fake = all_missed()
    rows = cu.plan(fake.runtime())
    assert [a for _, a in rows] == ["start"] * 4
    assert not fake.events
