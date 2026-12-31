"""What the registration of the bottom-2B follow-up study fixes for `study_steps_v1`: one constant, no logic.

`labelling` and `programs` are empty on purpose: this study only counts. `open_outcomes` refuses every study without a
reviewed comparison program, so no result can be read until another registration adds one.
"""

from __future__ import annotations

from research_core import lei_2b_followup_counts_v1 as counts
from research_core import lei_2b_followup_v1 as rules
from research_core import lei_bottom_v1 as lei
from research_core.study_steps_v1 import Study

TASK_ID = "20261228-lei-source-reread"
CUTOFF = "2026-10-12"
STUDY = Study(
    task=TASK_ID,
    definition=rules.DEFINITION_ID,
    registration=f"tasks/{TASK_ID}/mission.md",
    counting=(
        "research_core/lei_2b_followup_v1.py",
        "research_core/lei_2b_followup_counts_v1.py",
        "research_core/lei_2b_followup_power_v1.py",
        "research_core/lei_2b_followup_study_v1.py",
        "research_core/study_counting_v1.py",
        "research_core/lei_bottom_v1.py",
        "research_core/lei_bottom_counts_v1.py",
        "research_core/lei_bottom_scoring_v1.py",  # the minimum counts
        "research_core/ma_bull_terrain_v1.py",
        "research_core/ma_bull_terrain_counts_v1.py",
        "research_core/technical_daily_v1.py",
        "research_core/derived_features.py",
        "research_core/pattern_scan_inputs_v1.py",
        "research_core/patterns/lei_v1/structure.py",
        "research_core/patterns/lei_v1/legs.py",
        "research_core/patterns/lei_v1/two_b.py",
        "research_core/patterns/lei_v1/two_b_source.py",
        f"tasks/{TASK_ID}/counts.py",
    ),
    labelling=(),
    programs=(),
    comparisons=(counts.COMPARISON,),
    window={"start": "2011-01-03", "end": CUTOFF},
    cutoff=CUTOFF,
    unknown_limit=lei.MAX_UNKNOWN,
)
