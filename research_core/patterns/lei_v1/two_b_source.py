"""2B closest to the video (card v0.3): one fixed main version, three fixed alternatives and the near-A variant.

Source (老雷〈2B結構〉 02:14-08:17 and 〈頂底構造〉 16:31-17:12, per the 12/22 hand-over; the videos were
not re-opened here): a large or accelerating move, a pullback, a new extreme and a quick turn back;
A and C are both landmarks and B does not form a complete reverse structure; the 2B is much smaller than
the move before it ("about a fifth" is a loose reference). `two_b.py` (v0.2) keeps the older columns,
which record the move before A without using it; they stay as the comparison.

Bottom view (the top 2B is the exact mirror):
  A       a confirmed bottom landmark, level a = Low[A.x], known at A.z.
  cross   the first bar after A.z whose Low is below a. It starts the clock: everything below must be
          done within 3 sessions after it, however far the price goes on.
  C       the lowest Low from the cross to the event day; it must be a confirmed landmark (the next kept bar
          has a higher high and no lower low). A further low before that moves C and asks for a new
          confirmation, so C is the real turning point and not just the day A was first broken.
  reclaim the first close above a after C's own day.
  B       the highest High strictly between A.z and the cross (latest on ties), at most 5 sessions before
          the cross. A's own three bars are left out (a proxy kept from v0.2): a high made on A's
          confirming bar is not B, so there the bounce is measured on the later bars only.
The event day is the later of the reclaim and C's confirmation.

Shape of the bounce (`b_state`, known before C) keeps three things apart:
  `complete_leg`      a complete leg (`legs.py`) runs from A up to a top confirmed before C: that is
                      W territory, not a 2B;
  `landmark_only`     a top landmark that shares no bar with A but is not joined to A by a leg;
  `shares_bars`       only top landmarks that share a bar with A;
  `none`              no top landmark confirmed before C.
The main version rejects the first two, exactly the v0.2 strict rule.

The move before A (`prior_move`): among the complete down legs into A (`legs.py`), the one that starts
highest and is still one trend, meaning that no rise inside it (a Low to a later High, between its top and
A) is larger than 1/3 of its height. The same 1/3 then asks whether the 2B's own bounce r = High[B] - Low[A]
is as small as those: a 2B that is only one more small counter-move of the trend passes, a bounce that
would have ended the trend does not. A leg into A never reaches past a Low below A's. The search uses no
day after A and no lookback length. This selection is our reading: the video does not say where "the move
before" starts, and a long flat stretch before A can still belong to it (`accel` is the check for that).
  none         the bars back to the last Low below A's were all observed and no such leg exists (a
               proven "no valid prior move").
  open-ended   the search met a missing bar or the first bar of the data. More history could only add
               a higher start, so the ratios below are upper bounds: a ratio that already passes is
               proven, one that fails is unknown.

Columns per side (all need the shape above, bounce >= 1.5 x ATR14 at A):
  `main`   swing ratio r / height of the prior leg <= 1/3
  `amp5`   swing ratio <= 1/5
  `time3`  main, and sessions A..C <= 1/3 of the sessions of the prior leg
  `accel`  main, and more than half of the prior leg's height came after its middle session
           (the close of the middle session has not covered half of it)
  `near`   the near-A variant (C stays within 0.5 x ATR14 of A without crossing it) with the main ratio
1/3, 1/5, 5, 3, 1.5 and 0.5 are research proxies, fixed before any market result was read. There is no separate "large move" number: bounce and
ratio together already force the prior leg to at least 4.5 ATR.

States: 1 true, 0 proven false, -1 unknown with its reason. A missing bar is only allowed to make a case
unknown while it could still change the answer:
  - between A and the cross it may hide a higher B, a top landmark or an earlier cross. Rules that hold
    whatever it hid stay false (a top landmark confirmed before it, a bounce already too large, too much
    time, no prior move); everything else is unknown, never true. The unknown is written on the day the visible
    case would complete, and also on the missing day itself when C could be hidden there (once per run of
    missing days);
  - between the cross and the decision the unknown is written on that missing day.
  The bar right after a missing one has no visible bar before it, so it can still be C. A and the prior
  move use the landmarks as rule K2 finds them after a restart; an A that a missing bar itself hides is not reported.
When several A's give one column and day, a true one wins over an unknown one, then the most recent A.

`scan_leg_only` is a separate sensitivity (`2BS_{side}_main_leg`, card `two-b-definition-lock.md` of the Lei bottom
study), never a column of `scan`: the main version with one change, B is a reverse structure only once a complete
leg from A was confirmed before the cross. A lone landmark (`landmark_only`) no longer rejects it.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

import numpy as np

from research_core.patterns.lei_v1.legs import Leg, Legs
from research_core.patterns.lei_v1.structure import UP, Structure, StructureSet, find_structures, step_kind
from research_core.patterns.lei_v1.two_b import NEAR_A_ATR, REBOUND_ATR
from research_core.patterns.near_miss_v1 import NearMiss
from research_core.patterns.scan_contract_v1 import Bars, DetectorEvent, DetectorScan, FloatArray, finish_scan

N_BC = 5
N_CA = 3
MAIN_RATIO = 1 / 3
SMALL_RATIO = 1 / 5
TIME_RATIO = 1 / 3
CROSS_VERSIONS = ("main", "amp5", "time3", "accel")
VERSIONS = (*CROSS_VERSIONS, "near")
GATES = {"main": ("swing",), "amp5": ("swing5",), "time3": ("swing", "time"), "accel": ("swing", "accel"), "near": ("swing",)}
OPEN_ENDED = ("missing_bar", "data_start")
HIDDEN_C = "missing_bar_may_hide_c"
GAP_BEFORE_C = "missing_or_invalid_bar_between_a_and_c"
GAP_AFTER_C = "missing_or_invalid_bar_between_c_and_decision"


def subtype_id(side: str, version: str) -> str:
    return f"2BS_{side}_{version}"


def subtype_ids(side: str) -> tuple[str, ...]:
    return tuple(subtype_id(side, version) for version in VERSIONS)


def pattern_id(side: str) -> str:
    return f"LEI_2B_SOURCE_{side.upper()}"


def leg_subtype_id(side: str) -> str:
    return f"{subtype_id(side, 'main')}_leg"


def leg_pattern_id(side: str) -> str:
    return f"LEI_2B_SOURCE_LEG_{side.upper()}"


@dataclass(frozen=True)
class PriorMove:
    leg: Leg | None
    stop: str  # why the search back ended: "lower_low", "missing_bar", "data_start"
    accelerated: bool | None

    @property
    def open_ended(self) -> bool:
        return self.stop in OPEN_ENDED


def prior_move(bars: Bars, legs: Legs, a: Structure) -> PriorMove:
    """The highest-starting complete leg into A with no counter-move over 1/3 of its height; reads no bar after A."""
    near, far = legs.toward(a.side)
    before = near[: a.x]
    ends = np.flatnonzero(~(before >= near[a.x]))  # a lower low, or a missing bar (nan compares false)
    first = int(ends[-1]) + 1 if ends.size else 0
    stop = "data_start" if not ends.size else "missing_bar" if np.isnan(before[ends[-1]]) else "lower_low"
    # counter[k]: the largest rise from the near side of a bar i >= first + k to the far side of a later bar, up to A
    later = np.maximum.accumulate(far[first + 1 : a.x + 1][::-1])
    counter = np.maximum.accumulate(later - near[first : a.x][::-1])[::-1]
    best: Leg | None = None
    for leg in legs.into(a):  # most recent start first
        if leg.start.x < first:
            break
        if not leg.separate:
            continue
        inside = counter[leg.start.x + 1 - first]  # the start bar's own near side is not a counter-move
        if inside <= MAIN_RATIO * leg.height and (best is None or leg.height > best.height):
            best = leg
    return PriorMove(best, stop, None if best is None else _accelerated(bars, best, far, near))


def _accelerated(bars: Bars, leg: Leg, far: FloatArray, near: FloatArray) -> bool:
    close = bars.values("Close")[(leg.first_bar + leg.last_bar) // 2]
    middle = close if leg.end.side == "bottom" else -close
    return bool(middle > (far[leg.first_bar] + near[leg.last_bar]) / 2)


def bounce_state(ss: StructureSet, legs: Legs, a: Structure, c: int) -> str:
    others = [s for s in (ss.tops if a.side == "bottom" else ss.bottoms) if s.x > a.x and s.z < c]
    if any(leg.separate for leg in legs.out_of(a, before=c)):
        return "complete_leg"
    if any(s.start > a.z for s in others):
        return "landmark_only"
    return "shares_bars" if others else "none"


@dataclass(frozen=True)
class _Turn:
    """What the bars from the cross to at most N_CA sessions later show about C."""

    status: str  # "done", "failed", "gap" (a missing bar first) or "pending" (the data end first)
    day: int  # the event day, the deadline, or the missing day
    x: int  # the lowest Low since the cross, as seen up to `day`
    z: int | None  # its confirmation
    reclaim: int | None


@dataclass(frozen=True)
class _Case:
    """One A with one place for C, and every rule as True, False or None (could still be either)."""

    a: Structure
    near: bool
    cross: int | None  # crossing case only: the first bar beyond A (or the missing day that may hide it)
    turn: _Turn
    b: int | None
    bounce: float | None
    rules: dict[str, bool | None]
    prior: PriorMove
    hidden: bool  # a missing bar lies between A and C, so nothing here can be proven true
    c_known: bool = True  # False when C itself may be on a missing day, or may still move

    @property
    def swing_ratio(self) -> float | None:
        return None if self.prior.leg is None or self.bounce is None else self.bounce / self.prior.leg.height

    @property
    def time_ratio(self) -> float | None:
        return None if self.prior.leg is None else (self.turn.x - self.a.x) / self.prior.leg.sessions

    def gate(self, name: str) -> bool | None:
        prior = self.prior
        if prior.leg is None:
            return None if prior.open_ended else False
        if name == "accel":
            return None if prior.open_ended else prior.accelerated
        ratio, limit = {"swing": (self.swing_ratio, MAIN_RATIO), "swing5": (self.swing_ratio, SMALL_RATIO), "time": (self.time_ratio, TIME_RATIO)}[name]
        if ratio is None:
            return None  # every bar where B could be is missing
        if ratio > limit:  # hidden bars could only raise either ratio, more history could only lower it
            return None if prior.open_ended else False
        settled = self.c_known if name == "time" else not self.hidden
        return True if settled else None

    def verdict(self, version: str) -> bool | None:
        answers = (*self.rules.values(), *(self.gate(name) for name in GATES[version]))
        if any(answer is False for answer in answers):
            return False
        return None if self.hidden or not self.c_known or any(answer is None for answer in answers) else True

    def unknown_reason(self) -> str:
        if self.hidden:
            return GAP_BEFORE_C
        return "atr14_missing_at_a" if self.rules["rebound"] is None else f"prior_move_open_ended_{self.prior.stop}"


class _Side:
    """One side of one stock: price views, landmarks and the answers built from them."""

    def __init__(self, bars: Bars, side: str, structures: StructureSet, legs: Legs) -> None:
        self.bars, self.side, self.structures, self.legs = bars, side, structures, legs
        self.near, self.far = legs.toward(side)
        self.close: FloatArray = bars.values("Close") if side == "bottom" else -bars.values("Close")
        self.valid = np.diff(bars.invalid_prefix) == 0
        self.missing = np.flatnonzero(~self.valid)
        own, other = (structures.bottoms, structures.tops) if side == "bottom" else (structures.tops, structures.bottoms)
        self.own = sorted(own, key=lambda s: s.x)
        self.other = sorted(other, key=lambda s: s.start)
        self.other_starts = np.array([s.start for s in self.other], dtype=np.int64)
        self.maybe = sorted([*self._restarts(), *((c.x, c.cancelled_at) for c in structures.cancelled if c.side == side and c.reason == "missing_bar")])

    def names(self, version: str) -> tuple[str, str]:
        """(pattern id, column) of one version."""
        return pattern_id(self.side), subtype_id(self.side, version)

    def _restarts(self) -> Iterator[tuple[int, int]]:
        """(bar, day) of a possible own landmark on the first bar after a missing one: its entry step was not seen."""
        for gap in self.missing:
            x = int(gap) + 1
            if x >= len(self.valid) or not self.valid[x]:
                continue
            for i in range(x + 1, len(self.valid)):
                step = step_kind(self.far, self.near, x, i) if self.valid[i] else ""
                if step is not None:
                    if step == UP:
                        yield x, i
                    break

    def _between(self, first: int, last: int) -> np.ndarray:
        return self.missing[np.searchsorted(self.missing, first) : np.searchsorted(self.missing, last, side="right")]

    def _reverse_seen(self, a: Structure) -> int:
        """Confirmation day of the first other-side landmark that shares no bar with A (or the end of the data)."""
        k = int(np.searchsorted(self.other_starts, a.z, side="right"))
        return self.other[k].z if k < len(self.other) else len(self.valid)

    def _shape(self, a: Structure, c: int) -> tuple[int | None, float | None, dict[str, bool | None], bool]:
        """(B, bounce, rules on B, a missing bar before C) with C, or the cross, on day c."""
        window = self.far[a.z + 1 : c]
        holes = self._between(a.z + 1, c - 1)
        b: int | None = None
        bounce: float | None = None
        if np.isfinite(window).any():
            b = a.z + 1 + int(len(window) - 1 - np.nanargmax(window[::-1]))
            bounce = float(self.far[b] - self.near[a.x])
        hidden = bool(holes.size)
        large: bool | None = None
        if bounce is not None and np.isfinite(a.atr) and a.atr > 0:
            large = bounce >= REBOUND_ATR * a.atr or (None if hidden else False)
        elif bounce is None and not hidden:
            large = False  # no bar at all between A and C
        places = [c - int(p) <= N_BC for p in (*holes, *(() if b is None else (b,)))]
        soon = True if all(places) else None if any(places) else False
        seen = self._reverse_seen(a)
        whole: bool | None = seen >= c
        if hidden and seen >= holes[0] and len(window) >= 3:
            whole = None  # the unseen bar could hold a landmark, or swallow the bars of one seen after it
        return b, bounce, {"rebound": large, "bc_window": soon, "b_reverse_wave": whole}, hidden

    def _turn(self, cross: int, level: float) -> _Turn:
        ref = x = cross
        z: int | None = None
        reclaim: int | None = None
        for i in range(cross + 1, cross + N_CA + 1):
            if i >= len(self.valid):
                return _Turn("pending", i - 1, x, z, reclaim)
            if not self.valid[i]:
                return _Turn("gap", i, x, z, reclaim)
            step = step_kind(self.far, self.near, ref, i)
            ref = ref if step is None else i
            if self.near[i] < self.near[x]:
                x, z, reclaim = i, None, None
                continue
            if step == UP and z is None:
                z = i
            if reclaim is None and self.close[i] > level:
                reclaim = i
            if z is not None and reclaim is not None:
                return _Turn("done", i, x, z, reclaim)
        return _Turn("failed", cross + N_CA, x, z, reclaim)

    def cases(self) -> Iterator[_Case]:
        """Every A with every place where C is, or could be."""
        n = len(self.valid)
        for a in self.own:
            level = float(self.near[a.x])
            prior = prior_move(self.bars, self.legs, a)
            beyond = np.flatnonzero(self.near[a.z + 1 :] < level)
            cross = a.z + 1 + int(beyond[0]) if beyond.size else None
            end = n if cross is None else cross

            def case(near: bool, c: int, turn: _Turn, c_known: bool = True, a: Structure = a, prior: PriorMove = prior) -> _Case:
                b, bounce, rules, hidden = self._shape(a, c)
                return _Case(a, near, None if near else c, turn, b, bounce, rules, prior, hidden, c_known)

            near_from = n  # from this day on the near-A variant of this A is used up
            band = NEAR_A_ATR * a.atr if np.isfinite(a.atr) and a.atr > 0 else np.inf
            first_near = next((s for s in self.own if a.z < s.x < end and 0 <= self.near[s.x] - level <= band), None)
            if first_near is not None:
                near_from = first_near.x
                yield case(True, first_near.x, _Turn("done", first_near.z, first_near.x, first_near.z, None))
            for x, day in self.maybe:
                if a.z < x < min(end, near_from) and 0 <= self.near[x] - level <= band:
                    yield case(True, x, _Turn("gap", day, x, None, None), False)
            holes = self._between(a.z + 1, end - 1)  # days that may hide C
            if holes.size and self._reverse_seen(a) < holes[0]:
                holes = holes[:0]  # a reverse landmark came first, so no later C can count
            for day in holes:
                g = int(day)
                yield case(False, g, _Turn("gap", g, g, None, None), False)
                if g < near_from:
                    yield case(True, g, _Turn("gap", g, g, None, None), False)
            if cross is not None:
                turn = self._turn(cross, level)
                yield case(False, cross, turn, turn.status == "done")

    def details(self, case: _Case) -> tuple[tuple[str, float | int | bool | str | None], ...]:
        a, turn, prior = case.a, case.turn, case.prior.leg
        near, far = (self.legs.low, self.legs.high) if self.side == "bottom" else (self.legs.high, self.legs.low)
        assert case.b is not None and case.bounce is not None
        has_atr = np.isfinite(a.atr) and a.atr > 0
        c_start = case.cross if case.cross is not None else turn.x
        return (
            ("a_x", a.x), ("a_z", a.z), ("a_level", a.level), ("b", case.b), ("b_price", float(far[case.b])),
            ("b_state", bounce_state(self.structures, self.legs, a, c_start)), ("variant", "near_a" if case.near else "cross"),
            ("cross", case.cross), ("cross_price", None if case.cross is None else float(near[case.cross])),
            ("c_x", turn.x), ("c_z", turn.z), ("c_price", float(near[turn.x])), ("reclaim", turn.reclaim),
            ("rebound_atr", round(case.bounce / a.atr, 3) if has_atr else None),
            ("prior_x", prior.start.x if prior else None), ("prior_z", prior.start.z if prior else None), ("prior_level", prior.start.level if prior else None),
            ("prior_atr", round(prior.height / a.atr, 3) if prior and has_atr else None), ("prior_sessions", prior.sessions if prior else None),
            ("swing_ratio", None if case.swing_ratio is None else round(case.swing_ratio, 4)),
            ("time_ratio", None if case.time_ratio is None else round(case.time_ratio, 4)),
            ("prior_accelerated", case.prior.accelerated), ("prior_stop", case.prior.stop), ("prior_open_ended", case.prior.open_ended),
        )  # fmt: skip

    def event(self, version: str, case: _Case) -> DetectorEvent:
        details = self.details(case)
        d = dict(details)
        b_price, c_price = float(str(d["b_price"])), float(str(d["c_price"]))
        # same roles as in `two_b`, on C's own extreme: pivot = A, support = the low edge of the pattern, lower = C
        support = c_price if self.side == "bottom" else b_price
        pattern, name = self.names(version)
        return DetectorEvent(pattern, name, case.turn.day, case.a.start, case.a.level, support, c_price, details)


class _LegOnlySide(_Side):
    """The main version where only a complete leg from A, confirmed before the cross, is a reverse structure at B."""

    def names(self, version: str) -> tuple[str, str]:
        if version != "main":
            raise ValueError("the leg-only sensitivity has the main version only")
        return leg_pattern_id(self.side), leg_subtype_id(self.side)

    def _reverse_seen(self, a: Structure) -> int:
        """Confirmation day of the first complete leg from A (or the end of the data).

        As with the landmarks, a day before the first missing bar is final; a later one may be the work of
        bars nobody saw, and the callers then answer unknown.
        """
        return next((leg.known_at for leg in self.legs.out_of(a) if leg.separate), len(self.valid))


def _side(bars: Bars, side: str, structures: StructureSet | None, legs: Legs | None) -> _Side:
    ss = find_structures(bars) if structures is None else structures
    return _Side(bars, side, ss, legs or Legs(bars, ss))


def scan(bars: Bars, side: str = "bottom", structures: StructureSet | None = None, legs: Legs | None = None) -> DetectorScan:
    return _scan(_side(bars, side, structures, legs), CROSS_VERSIONS, ("near",))


def scan_leg_only(bars: Bars, side: str = "bottom", structures: StructureSet | None = None, legs: Legs | None = None) -> DetectorScan:
    """One column, `2BS_{side}_main_leg`; every rule, day and missing-bar answer but B's reverse structure is the main version's."""
    ss = find_structures(bars) if structures is None else structures
    return _scan(_LegOnlySide(bars, side, ss, legs or Legs(bars, ss)), ("main",), ())


def _scan(view: _Side, cross_versions: tuple[str, ...], near_versions: tuple[str, ...]) -> DetectorScan:
    names = [view.names(version) for version in (*cross_versions, *near_versions)]
    pattern, ids = names[0][0], tuple(name for _, name in names)
    best: dict[tuple[str, int], tuple[str, _Case]] = {}
    unknown: dict[tuple[str, int], str] = {}
    noted: set[tuple[int, str, int]] = set()  # (A, column, last missing day of a run already written)
    for case in view.cases():
        if case.turn.status in ("failed", "pending"):
            continue
        for version in near_versions if case.near else cross_versions:
            answer = case.verdict(version)
            if answer is False:
                continue
            key = (view.names(version)[1], case.turn.day)
            if answer:
                if key not in best or best[key][1].a.z < case.a.z:
                    best[key] = (version, case)
                continue
            day = case.turn.day
            if case.turn.status == "gap" and case.turn.x == day:  # C may be on this missing day
                run = (case.a.x, version, day)
                noted.add(run)
                if (case.a.x, version, day - 1) not in noted:
                    unknown.setdefault(key, HIDDEN_C)
            elif case.turn.status == "gap":
                unknown.setdefault(key, GAP_AFTER_C if not view.valid[day] else GAP_BEFORE_C)
            else:
                unknown.setdefault(key, case.unknown_reason())
    states = np.zeros((len(view.valid), len(ids)), dtype=np.int8)
    events = []
    for (sid, day), (version, case) in best.items():
        states[day, ids.index(sid)] = 1
        events.append(view.event(version, case))
    reasons = []
    for (sid, day), reason in unknown.items():
        if states[day, ids.index(sid)] == 0:
            states[day, ids.index(sid)] = -1
            reasons.append((sid, day, reason))
    return finish_scan(pattern, ids, states, events, reasons)


def near_misses(bars: Bars, side: str = "bottom", structures: StructureSet | None = None, legs: Legs | None = None) -> list[NearMiss]:
    """Candidates of the main version and of the near-A variant where exactly one rule is proven false and none is unknown.

    `no_prior_move` (no valid move before A) and `swing_too_large` (there is one, but the 2B is not
    small against it) are separate rules. A candidate with a missing bar or an open-ended failure is never listed.
    """
    view = _side(bars, side, structures, legs)
    out: list[NearMiss] = []
    for case in view.cases():
        if case.hidden or case.turn.status not in ("done", "failed") or case.b is None:
            continue
        rules = dict(case.rules)
        rules["no_prior_move" if case.prior.leg is None else "swing_too_large"] = case.gate("swing")
        if not case.near:
            rules["c_not_landmark"] = case.turn.z is not None
            rules["reclaim_window"] = case.turn.reclaim is not None
        failed = [name for name, ok in rules.items() if ok is False]
        if len(failed) != 1 or any(ok is None for ok in rules.values()):
            continue
        name = subtype_id(side, "near" if case.near else "main")
        out.append(NearMiss(pattern_id(side), name, case.turn.day, failed[0], case.a.start, view.details(case)))
    return sorted(out, key=lambda miss: (miss.decision_day, miss.subtype_id))
