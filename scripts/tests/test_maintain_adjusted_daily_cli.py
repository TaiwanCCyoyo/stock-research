from __future__ import annotations

import logging
import sys
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from research_core.live_producer import ProducerBusyError
from scripts import maintain_adjusted_daily as cli

TAIPEI = timezone(timedelta(hours=8))
NOON = datetime(2026, 10, 29, 12, 0, tzinfo=TAIPEI)


def test_wait_deadline_options() -> None:
    assert cli._wait_deadline(None, False, NOON) == datetime(2026, 10, 29, 22, 0, tzinfo=TAIPEI)
    assert cli._wait_deadline("22:15", False, NOON) == datetime(2026, 10, 29, 22, 15, tzinfo=TAIPEI)
    assert cli._wait_deadline("22:15", True, NOON) is None


def _run(monkeypatch: pytest.MonkeyPatch, argv: list[str], waits: list[Any], updates: list[Any], reserve: float = 1800.0) -> int:
    monkeypatch.setattr(sys, "argv", ["maintain_adjusted_daily", *argv])
    monkeypatch.setattr(cli, "wait_for_producer_idle", lambda deadline: waits.append(deadline))
    monkeypatch.setattr(cli, "producer_data_root", lambda: "root")

    def update(**kwargs: Any) -> dict[str, str]:
        updates.append(kwargs)
        return {"generation": "g"}

    monkeypatch.setattr(cli.family, "update", update)
    monkeypatch.setattr(cli, "_startup_commit", lambda: "abc123")
    monkeypatch.setattr(cli.family, "build_reserve_seconds", lambda: reserve)
    return cli.main()


def test_update_logs_startup_waits_then_updates(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    waits: list[Any] = []
    updates: list[Any] = []
    with caplog.at_level(logging.INFO):
        assert _run(monkeypatch, ["update", "--wait-until", "22:00"], waits, updates) == 0
    assert any(r.getMessage().startswith("starting update pid=") and "code_commit=abc123" in r.getMessage() for r in caplog.records)
    assert waits[0] <= cli._wait_deadline("22:00", False), "the budget may only bring the deadline earlier"
    assert len(updates) == 1 and updates[0]["producer_root"] == "root" and updates[0]["skip_unchanged"] is True
    assert updates[0]["waited_seconds"] >= 0 and updates[0]["finish_by"] is not None
    assert any(r.getMessage().startswith("finished update in ") for r in caplog.records)


def test_update_force_and_no_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    waits: list[Any] = []
    updates: list[Any] = []
    _run(monkeypatch, ["update", "--no-wait", "--force"], waits, updates)
    assert waits == [None] and updates[0]["skip_unchanged"] is False


def test_update_exits_nonzero_without_updating_when_producer_stays_busy(monkeypatch: pytest.MonkeyPatch) -> None:
    updates: list[Any] = []
    monkeypatch.setattr(sys, "argv", ["maintain_adjusted_daily", "update"])
    monkeypatch.setattr(cli, "_startup_commit", lambda: "abc123")

    def busy(deadline: Any) -> None:
        raise ProducerBusyError("busy")

    monkeypatch.setattr(cli, "wait_for_producer_idle", busy)
    monkeypatch.setattr(cli.family, "update", lambda **kwargs: updates.append(kwargs))
    monkeypatch.setattr(cli.family, "build_reserve_seconds", lambda: 1800.0)
    assert cli.main() == 1
    assert updates == []


def test_wait_deadline_leaves_the_build_its_reserve() -> None:
    evening = datetime(2026, 12, 16, 20, 30, tzinfo=TAIPEI)
    # 120 min limit, 45 min reserve: stop waiting at 21:45, before the 22:00 clock deadline.
    assert cli._wait_deadline(None, False, evening, budget_seconds=75 * 60) == datetime(2026, 12, 16, 21, 45, tzinfo=TAIPEI)
    # A generous budget keeps the clock deadline.
    assert cli._wait_deadline(None, False, evening, budget_seconds=3 * 3600) == datetime(2026, 12, 16, 22, 0, tzinfo=TAIPEI)
    # No budget left: the deadline is now, so the producer is checked once.
    assert cli._wait_deadline(None, False, evening, budget_seconds=-60) == evening
    assert cli._wait_deadline(None, True, evening, budget_seconds=75 * 60) is None


def test_update_defers_with_exit_3_when_the_build_would_not_fit(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    monkeypatch.setattr(sys, "argv", ["maintain_adjusted_daily", "update"])
    monkeypatch.setattr(cli, "_startup_commit", lambda: "abc123")
    monkeypatch.setattr(cli, "wait_for_producer_idle", lambda deadline: None)
    monkeypatch.setattr(cli, "producer_data_root", lambda: "root")
    monkeypatch.setattr(cli.family, "build_reserve_seconds", lambda: 1800.0)

    def update(**kwargs: Any) -> None:
        raise cli.family.BuildBudgetError("10s left of the time budget is less than the 1800s a build needs")

    monkeypatch.setattr(cli.family, "update", update)
    with caplog.at_level(logging.INFO):
        assert cli.main() == cli.EXIT_DEFERRED == 3
    assert any("deferred" in r.getMessage() for r in caplog.records)


def test_time_limit_zero_disables_the_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    waits: list[Any] = []
    updates: list[Any] = []
    _run(monkeypatch, ["update", "--time-limit", "0"], waits, updates)
    assert updates[0]["finish_by"] is None
    assert waits[0].strftime("%H:%M") == "22:00"


def _freeze_clock(monkeypatch: pytest.MonkeyPatch, at: datetime) -> None:
    """Pin the CLI's clock to `at`, so the 22:00 default deadline does not depend on when the test runs."""
    real_default = cli.default_wait_deadline
    monkeypatch.setattr(cli, "producer_time", lambda now=None: (at if now is None else now).astimezone(TAIPEI))
    monkeypatch.setattr(cli, "default_wait_deadline", lambda now=None, **kw: real_default(at if now is None else now, **kw))


CLOCKS = [
    pytest.param(datetime(2026, 12, 21, 20, 30, tzinfo=TAIPEI), id="before-22:00"),
    pytest.param(datetime(2026, 12, 21, 22, 12, tzinfo=TAIPEI), id="after-22:00"),
]


@pytest.mark.parametrize("at", CLOCKS)
def test_a_reserve_larger_than_the_budget_checks_once_then_builds(monkeypatch: pytest.MonkeyPatch, at: datetime) -> None:
    _freeze_clock(monkeypatch, at)
    waits: list[Any] = []
    updates: list[Any] = []
    assert _run(monkeypatch, ["update"], waits, updates, reserve=1.5 * 85 * 60) == 0
    # No wait budget left: the deadline is never later than now, so the producer is checked once.
    assert waits[0] == min(at, at.replace(hour=22, minute=0)), "no time is spent waiting: the producer is checked once"
    assert len(updates) == 1 and updates[0]["finish_by"] is not None


@pytest.mark.parametrize("at", CLOCKS)
def test_a_busy_producer_with_no_wait_budget_is_checked_once(monkeypatch: pytest.MonkeyPatch, at: datetime) -> None:
    _freeze_clock(monkeypatch, at)
    checks: list[int] = []
    sleeps: list[float] = []

    def busy() -> None:
        checks.append(1)
        raise ProducerBusyError("busy")

    deadline = cli._wait_deadline(None, False, budget_seconds=-60)
    assert deadline is not None and deadline <= at
    with pytest.raises(ProducerBusyError):
        cli.wait_for_producer_idle(deadline, check=busy, clock=lambda: at, sleep=sleeps.append)
    assert checks == [1] and sleeps == []
