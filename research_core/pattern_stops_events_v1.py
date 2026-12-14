"""Phase 1 of the pattern-stops study: events, sequences, co-occurrence screen (`pattern-stops-events.v1`).

Mission: tasks/20261105-pattern-stops-high-multiples/mission.md (M1, M4). Phase 1 works on
membership only. It takes boolean arrays on one fixed calendar and never receives prices,
labels or outcomes, and this module must not import an outcome or grade module (a test
parses its imports). Whatever phase 1 decides is frozen in `wp2-registration.json` before
any label is read.

Every function handles ONE stock on the common calendar; callers sum counts over stocks.
Agent defaults for what the mission leaves open (recorded in `wp2-registration.json`):

1. Sequence B is B's raw eligible-day state, not cooled B events; the cooldown applies per
   (A, B, window) row afterwards.
2. "B without A in the prior 120": window d-120..d-1, A = raw A days (any A day counts),
   days with fewer than 120 prior sessions are excluded. Descriptive only.
3. Screen unit: the conditioning row's cooled events, with the other row's raw same-day
   state; co-occurrence counts use cooled events of A and B on the same day.
4. Redundancy (P >= 0.95 either way) follows M4 literally: the pair is listed only in the
   compatibility matrix and gets no result rows, neither same-day nor sequence; the
   registration records the withheld sequence pairs.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path
from typing import Any, Literal

import numpy as np
from numpy.typing import NDArray

from research_core import artifact_store
from research_core.pattern_scan_events_v1 import per_group_cooldown

LOGGER = logging.getLogger(__name__)
DEFINITION_ID = "pattern-stops-events.v1"
REGISTRATION_SCHEMA = "pattern-stops-wp2-registration.v1"

LAG_WINDOWS: tuple[tuple[int, int], ...] = ((1, 5), (6, 20), (21, 60), (61, 120))
PRIOR_A_SESSIONS = 120
REDUNDANT_CONDITIONAL = 0.95
MIN_COOCCURRENCE_EVENTS = 100
MIN_COOCCURRENCE_STOCKS = 30

Truncated = Literal["exclude", "include"]


def _bool_array(values: Any, name: str) -> NDArray[np.bool_]:
    array = np.asarray(values)
    if array.ndim != 1 or array.dtype != np.bool_:
        raise ValueError(f"{name} must be a one-dimensional boolean array")
    return array


def _same_length(*arrays: NDArray[np.bool_]) -> None:
    if len({len(array) for array in arrays}) != 1:
        raise ValueError("arrays must share one calendar length")


def cooled_days(members: NDArray[np.bool_], eligible: NDArray[np.bool_]) -> NDArray[np.bool_]:
    """20-session earliest-first cooldown over one stock's eligible condition days (M1).

    Only eligible days can be events; an index difference of 21 is eligible again, and a
    suppressed day does not restart the clock (`per_group_cooldown`).
    """
    members, eligible = _bool_array(members, "members"), _bool_array(eligible, "eligible")
    _same_length(members, eligible)
    retained = np.zeros(len(members), dtype=bool)
    retained[list(per_group_cooldown(int(i) for i in np.flatnonzero(members & eligible)))] = True
    return retained


def _next_true(flags: NDArray[np.bool_]) -> NDArray[np.int64]:
    """Index of the first True at or after each position; len(flags) when there is none."""
    n = len(flags)
    nxt = np.full(n + 1, n, dtype=np.int64)
    for position in range(n - 1, -1, -1):
        nxt[position] = position if flags[position] else nxt[position + 1]
    return nxt


def sequence_event_days(a_events: NDArray[np.bool_], b_days: NDArray[np.bool_], eligible: NDArray[np.bool_], window: tuple[int, int]) -> NDArray[np.bool_]:
    """Days on which B first appears within `window` sessions after an A event, before row cooldown.

    `a_events` are A's cooled events (caller applies `cooled_days`). `b_days` is whatever the
    caller registered as "B appears" (raw membership or cooled events); it is gated by
    `eligible` here, because a row's events are eligible days. For an A event at `a`, the
    event is the first eligible B day in a+low..a+high (both ends included, clipped to the
    calendar). Different A events can share one B day; the result is the union.
    """
    a_events, b_days, eligible = (_bool_array(v, n) for v, n in ((a_events, "a_events"), (b_days, "b_days"), (eligible, "eligible")))
    _same_length(a_events, b_days, eligible)
    low, high = window
    if not 1 <= low <= high:
        raise ValueError("window must satisfy 1 <= low <= high")
    n = len(a_events)
    nxt = _next_true(b_days & eligible)
    result = np.zeros(n, dtype=bool)
    for a in np.flatnonzero(a_events):
        start = int(a) + low
        if start >= n:
            continue
        found = int(nxt[start])
        if found <= min(int(a) + high, n - 1):
            result[found] = True
    return result


def sequence_row_events(a_events: NDArray[np.bool_], b_days: NDArray[np.bool_], eligible: NDArray[np.bool_], window: tuple[int, int]) -> NDArray[np.bool_]:
    """The (A, B, window) row's events: `sequence_event_days`, then the row's own cooldown (M4)."""
    return cooled_days(sequence_event_days(a_events, b_days, eligible, window), eligible)


def b_without_prior_a(
    b_days: NDArray[np.bool_],
    eligible: NDArray[np.bool_],
    a_history: NDArray[np.bool_],
    *,
    truncated_history: Truncated = "exclude",
    sessions: int = PRIOR_A_SESSIONS,
) -> NDArray[np.bool_]:
    """Descriptive comparison row: B appears and no A lies in the prior `sessions` sessions (M4).

    The look-back is strictly prior, d-sessions..d-1; an A on day d itself does not count
    (the mission does not say; flagged in the PR). `a_history` is the caller's choice of
    A raw days or A cooled events. A day with fewer than `sessions` prior sessions cannot
    establish "no A": `truncated_history="exclude"` drops it, `"include"` keeps it.
    Row cooldown follows.
    """
    b_days, eligible, a_history = (_bool_array(v, n) for v, n in ((b_days, "b_days"), (eligible, "eligible"), (a_history, "a_history")))
    _same_length(b_days, eligible, a_history)
    if truncated_history not in ("exclude", "include"):
        raise ValueError("truncated_history must be 'exclude' or 'include'")
    n = len(b_days)
    prefix = np.concatenate([[0], np.cumsum(a_history, dtype=np.int64)])
    days = np.arange(n)
    prior = prefix[days] - prefix[np.maximum(0, days - sessions)]
    keep = b_days & eligible & (prior == 0)
    if truncated_history == "exclude":
        keep &= days >= sessions
    return cooled_days(keep, eligible)


@dataclass(frozen=True)
class PairCounts:
    """Integer counts of one pair over every stock.

    `a_n` / `b_n` are cooled events of each row. `a_with_b_n` counts A's cooled events on
    which B's raw eligible-day state holds the same day, `b_with_a_n` the reverse.
    """

    a: str
    b: str
    a_n: int
    b_n: int
    a_with_b_n: int
    b_with_a_n: int
    cooccur_events: int
    cooccur_stocks: int


@dataclass(frozen=True)
class PairScreen:
    a: str
    b: str
    a_n: int
    b_n: int
    a_with_b_n: int
    b_with_a_n: int
    p_b_given_a: float | None
    p_a_given_b: float | None
    redundant: bool
    cooccur_events: int
    cooccur_stocks: int
    same_day_feasible: bool

    def record(self) -> dict[str, Any]:
        return dict(self.__dict__)


def count_pair(a: str, b: str, memberships: Mapping[str, Sequence[NDArray[np.bool_]]], eligible: Sequence[NDArray[np.bool_]]) -> PairCounts:
    """Sum one pair's counts over stocks (agent default 3).

    P(B|A) = A's cooled events on which B's raw state holds that day / A's cooled events;
    P(A|B) the reverse. Co-occurrence events are the cooled events of "A and B on the same
    eligible day" (M4), and the stock count is the stocks with at least one.
    """
    if not (len(memberships[a]) == len(memberships[b]) == len(eligible)):
        raise ValueError("every item needs one array per stock")
    a_n = b_n = a_with_b = b_with_a = events = stocks = 0
    for ma, mb, ok in zip(memberships[a], memberships[b], eligible, strict=True):
        ma, mb, ok = _bool_array(ma, a), _bool_array(mb, b), _bool_array(ok, "eligible")
        _same_length(ma, mb, ok)
        ca, cb = cooled_days(ma, ok), cooled_days(mb, ok)
        a_n, b_n = a_n + int(ca.sum()), b_n + int(cb.sum())
        a_with_b += int((ca & mb).sum())
        b_with_a += int((cb & ma).sum())
        joint = int(cooled_days(ma & mb, ok).sum())
        events += joint
        stocks += int(joint > 0)
    return PairCounts(a, b, a_n, b_n, a_with_b, b_with_a, events, stocks)


def screen_pair(counts: PairCounts) -> PairScreen:
    """Outcome-free compatibility screen (M4): redundant at >= 0.95 either way, infeasible below 100 events or 30 stocks."""
    p_b = counts.a_with_b_n / counts.a_n if counts.a_n else None
    p_a = counts.b_with_a_n / counts.b_n if counts.b_n else None
    redundant = any(p is not None and p >= REDUNDANT_CONDITIONAL for p in (p_b, p_a))
    feasible = counts.cooccur_events >= MIN_COOCCURRENCE_EVENTS and counts.cooccur_stocks >= MIN_COOCCURRENCE_STOCKS
    return PairScreen(
        a=counts.a,
        b=counts.b,
        a_n=counts.a_n,
        b_n=counts.b_n,
        a_with_b_n=counts.a_with_b_n,
        b_with_a_n=counts.b_with_a_n,
        p_b_given_a=p_b,
        p_a_given_b=p_a,
        redundant=redundant,
        cooccur_events=counts.cooccur_events,
        cooccur_stocks=counts.cooccur_stocks,
        same_day_feasible=feasible,
    )


def screen_pairs(items: Sequence[str], memberships: Mapping[str, Sequence[NDArray[np.bool_]]], eligible: Sequence[NDArray[np.bool_]]) -> list[PairScreen]:
    """Screen every unordered pair of `items` in the given order (27 items -> 351 pairs)."""
    if len(set(items)) != len(items):
        raise ValueError("items must be unique")
    return [screen_pair(count_pair(a, b, memberships, eligible)) for a, b in combinations(items, 2)]


def sequence_rows(sequences: Sequence[tuple[str, str]], screens: Mapping[frozenset[str], PairScreen]) -> list[dict[str, Any]]:
    """Registered sequence rows: each (A, B) pair times the four lag windows.

    A redundant pair (M4: P(B|A) or P(A|B) >= 0.95) gets no result rows of either kind, so
    its sequence rows are not produced here; `build_registration` lists the withheld pairs.
    A pair missing from the screen is an error.
    """
    rows: list[dict[str, Any]] = []
    for a, b in sequences:
        screen = screens.get(frozenset((a, b)))
        if screen is None:
            raise KeyError(f"sequence pair {a}->{b} has no compatibility screen")
        if screen.redundant:
            continue
        for low, high in LAG_WINDOWS:
            rows.append({
                "a": a,
                "b": b,
                "window": [low, high],
                "row_id": f"{a}->{b}@{low}-{high}",
                "status": "registered",
            })
    return rows


def build_registration(
    *,
    pool: Sequence[str],
    sequences: Sequence[tuple[str, str]],
    screens: Sequence[PairScreen],
    two_b_main: str | None,
    truncated_history: Truncated = "exclude",
    mission_commit: str,
) -> dict[str, Any]:
    """The content of `wp2-registration.json`: pool, screen, rows, 2B main version, no outcomes.

    `two_b_main` is the owner's choice (C5) and has no default. `None` is an explicit
    "WP2 does not include 2B" and is recorded as such; any other value must be a pool item.
    """
    lookup = {frozenset((s.a, s.b)): s for s in screens}
    if len(lookup) != len(screens):
        raise ValueError("duplicate pair in screens")
    expected = {frozenset(pair) for pair in combinations(pool, 2)}
    if set(lookup) != expected:
        raise ValueError("screens must cover exactly every pair of the pool")
    if two_b_main is not None and two_b_main not in pool:
        raise ValueError("two_b_main must be a pool item or None")
    seq = sequence_rows(sequences, lookup)
    withheld = [{"a": a, "b": b, "reason": "redundant"} for a, b in sequences if lookup[frozenset((a, b))].redundant]
    same_day = [{**s.record(), "status": "redundant" if s.redundant else "registered" if s.same_day_feasible else "infeasible_same_day"} for s in screens]
    return {
        "schema": REGISTRATION_SCHEMA,
        "definition_id": DEFINITION_ID,
        "mission": "tasks/20261105-pattern-stops-high-multiples/mission.md",
        "mission_commit": mission_commit,
        "contains_outcomes": False,
        "thresholds": {
            "redundant_conditional": REDUNDANT_CONDITIONAL,
            "min_cooccurrence_events": MIN_COOCCURRENCE_EVENTS,
            "min_cooccurrence_stocks": MIN_COOCCURRENCE_STOCKS,
            "lag_windows": [list(w) for w in LAG_WINDOWS],
            "prior_a_sessions": PRIOR_A_SESSIONS,
            "cooldown_sessions": 20,
        },
        "choices": {
            "two_b_main": two_b_main,
            "sequence_a": "A's cooled events (20-session cooldown) are the anchors",
            "sequence_b": "raw eligible-day state; cooldown per (A, B, window) row",
            "b_without_a": {"window": "d-120..d-1", "a": "raw A days", "truncated_history": truncated_history, "use": "descriptive only"},
            "screen_unit": "cooled events of the conditioning row; other row's raw same-day state; co-occurrence on cooled events",
            "redundancy": "M4 literally: a pair with P(B|A) or P(A|B) >= 0.95 has no result rows, same-day or sequence",
            "family": "se = bootstrap sd ddof 1; undefined comparisons excluded from the max, cannot pass, counted; inseparable rows stay in N",
            "two_way_year_seed": "two_way seed + 1 = 20261107 (PR 61 convention)",
            "inseparable_stocks": "stocks with at least one graded event",
        },
        "pool": list(pool),
        "same_day_pairs": same_day,
        "sequence_rows": seq,
        "sequence_pairs_withheld": withheld,
        "counts": {
            "pairs": len(same_day),
            "same_day_registered": sum(r["status"] == "registered" for r in same_day),
            "sequence_registered": sum(r["status"] == "registered" for r in seq),
        },
    }


def write_registration(path: Path, record: Mapping[str, Any], *, scratch: Path) -> str:
    """Publish `wp2-registration.json` without replacing anything; returns its SHA-256."""
    if record.get("contains_outcomes") is not False:
        raise ValueError("a registration must declare contains_outcomes false")
    payload = artifact_store.canonical(dict(record))
    artifact_store.publish_generated_bytes(path, payload, scratch=scratch)
    digest = hashlib.sha256(payload).hexdigest()
    LOGGER.info("Wrote registration %s sha256=%s", path, digest)
    return digest
