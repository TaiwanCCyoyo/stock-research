"""What the registration of the CORE stop study fixes for `study_steps_v1`: one constant, no logic.

One comparison with one side: the cooled CORE events are the only rows, each with weight 1. `unknown_limit` is 1 on
purpose. This study only describes, so too many unknown events change its headline (`core_stop_summary_v1`), not whether
the known ones are told.
"""

from __future__ import annotations

from research_core import core_stop_trades_v1 as trades
from research_core.study_steps_v1 import Study

TASK_ID = "20261228-core-stop-net-return"
CUTOFF = "2026-10-12"
COMPARISON, SIDE = "trades", "core"
_CONDITION = (
    "research_core/core_stop_trades_v1.py",
    "research_core/core_stop_study_v1.py",
    "research_core/momentum_only_v1.py",
    "research_core/pattern_scan_conditions_v1.py",
    "research_core/pattern_scan_daily_values_v1.py",
    "research_core/pattern_scan_events_v1.py",
    "research_core/pattern_scan_indicators_v1.py",
    "research_core/pattern_scan_inputs_v1.py",
    "research_core/hhhl_variants_daily.py",
)
_PROGRAM = f"tasks/{TASK_ID}/run.py"
STUDY = Study(
    task=TASK_ID,
    definition=trades.DEFINITION_ID,
    registration=f"tasks/{TASK_ID}/mission.md",
    counting=(*_CONDITION, _PROGRAM),
    labelling=(
        "research_core/core_stop_trades_v1.py",
        "research_core/lei_bottom_v1.py",  # the costs
        "research_core/ma_bull_terrain_v1.py",
        "research_core/ma_bull_terrain_counts_v1.py",
        "research_core/stop_buyback_engine_v1.py",  # the stops' percentages
        "research_core/technical_daily_v1.py",
        "research_core/derived_features.py",
        _PROGRAM,
    ),
    programs=("research_core/core_stop_summary_v1.py",),
    comparisons=(COMPARISON,),
    window={"start": "2011-01-03", "end": CUTOFF},
    cutoff=CUTOFF,
    sides=(SIDE,),
    unknown_limit=1.0,
)
