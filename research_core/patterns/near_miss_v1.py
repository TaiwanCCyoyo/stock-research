"""A candidate that failed exactly one rule, recorded the same way as a detector event.

Near misses come from the same code path as positives: a detector evaluates every rule for
a candidate; all rules true is an event, exactly one false is a `NearMiss` naming that rule.
`decision_day` is the close at which the failure was known; nothing after it is used.
"""

from __future__ import annotations

from dataclasses import dataclass

from research_core.patterns.scan_contract_v1 import Scalar


@dataclass(frozen=True)
class NearMiss:
    pattern_id: str
    subtype_id: str
    decision_day: int
    failed_rule: str
    window_start: int
    details: tuple[tuple[str, Scalar], ...] = ()

    def __post_init__(self) -> None:
        if not self.failed_rule.strip():
            raise ValueError("a near miss must name the failed rule")
        if self.window_start < 0 or self.decision_day < self.window_start:
            raise ValueError("invalid near-miss calendar positions")
