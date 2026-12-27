"""What the registration of the LP x support/resistance study fixes for `study_steps_v1`: one constant, no logic.

Kept apart from the counting code, so that naming the comparison's programs here did not ask for a new count.
"""

from __future__ import annotations

from research_core import lp_support_model_v1 as model
from research_core.study_steps_v1 import Study

TASK_ID = "20261226-lp-support-resistance"
CUTOFF = "2026-10-12"
UNKNOWN_CAUSE = f"tasks/{TASK_ID}/unknown-cause.json"  # M8: only there, and only merged, can one ruler go on without the other
STUDY = Study(
    task=TASK_ID,
    definition=model.DEFINITION_ID,
    registration=f"tasks/{TASK_ID}/mission.md",
    counting=(
        "research_core/lp_support_v1.py",
        "research_core/lp_support_counts_v1.py",
        "research_core/lp_support_model_v1.py",  # its cells, limits and minimum counts
        "research_core/lei_bottom_v1.py",
        "research_core/lei_bottom_counts_v1.py",
        "research_core/ma_bull_terrain_v1.py",
        "research_core/ma_bull_terrain_counts_v1.py",
        "research_core/ma_bull_terrain_wp2_v1.py",
        "research_core/volume_by_price_v1.py",
        "research_core/technical_daily_v1.py",
        "research_core/derived_features.py",
        "research_core/pattern_scan_inputs_v1.py",
        "research_core/patterns/lei_v1/structure.py",
        "research_core/patterns/lei_v1/entry_rows.py",
        f"tasks/{TASK_ID}/counts.py",
    ),
    labelling=(
        "research_core/lp_support_labels_v1.py",
        "research_core/lei_bottom_v1.py",
        "research_core/ma_bull_terrain_v1.py",
        "research_core/ma_bull_terrain_counts_v1.py",
        "research_core/ma_bull_terrain_wp2_v1.py",
        "research_core/technical_daily_v1.py",
        "research_core/derived_features.py",
    ),
    programs=(  # what compares the labels; a change here asks for neither a new count nor new labels
        "research_core/lp_support_study_v1.py",
        "research_core/lp_support_model_v1.py",
        "research_core/lp_support_report_v1.py",
        f"tasks/{TASK_ID}/compare.py",
    ),
    comparisons=tuple(model.RULERS),
    window={"start": "2011-01-03", "end": CUTOFF},
    cutoff=CUTOFF,
    sides=("all",),
    unknown_limit=model.MAX_UNKNOWN,
)
