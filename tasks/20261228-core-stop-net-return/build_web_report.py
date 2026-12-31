"""Build `web-report/index.html` from `report.md`, so the Dashboard reader sees the whole report.

Usage::

    uv run python tasks/20261228-core-stop-net-return/build_web_report.py          # write web-report/index.html
    uv run python tasks/20261228-core-stop-net-return/build_web_report.py --check  # fail if it is out of date

The rendering and the `--check` comparison live in `research_core/closeout_web_report.py`; this file
only supplies the title and the JSON-LD. Run prettier on the page after writing it (the pre-commit hook does).
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

TASK = Path(__file__).resolve().parent
sys.path.insert(0, str(TASK.parents[1]))  # run as a script: put the repository root on the path

from research_core.closeout_web_report import BLOB, ReportPage, main  # noqa: E402

TITLE = "過去買進強勢股，抱滿一年和三種停損各拿回多少：報告"

JSON_LD: dict[str, Any] = {
    "@context": "https://schema.org",
    "@type": "Report",
    "identifier": TASK.name,
    "name": TITLE,
    "dateCreated": "2026-12-28",
    "citation": "../research-lineage.md",
    "isBasedOn": [
        {
            "@type": "CreativeWork",
            "identifier": "20261021-momentum-only-doubling",
            "name": "momentum-only-doubling",
            "description": "直接基線：CORE 條件、1,942 檔母體、日曆、21 日冷卻、一年內翻倍的定義",
            "url": f"{BLOB}20261021-momentum-only-doubling/report.md",
        },
        {
            "@type": "CreativeWork",
            "identifier": "20261024-strength-weakening-flags",
            "name": "strength-weakening-flags",
            "description": "直接基線：翻倍前出現過跌破季線、跌一成的比例，選停損前已看過；承接它的 Q3",
            "url": f"{BLOB}20261024-strength-weakening-flags/report.md",
        },
        {
            "@type": "CreativeWork",
            "identifier": "20261105-pattern-stops-high-multiples",
            "name": "pattern-stops-high-multiples",
            "description": "方法來源：S02、S05、S11 三條停損線與錯殺的算法",
            "url": f"{BLOB}20261105-pattern-stops-high-multiples/mission.md",
        },
        {
            "@type": "CreativeWork",
            "identifier": "20261223-lei-bottom-patterns",
            "name": "lei-bottom-patterns",
            "description": "方法來源：單筆交易的手續費、稅與滑價，和 0050 並列的做法",
            "url": f"{BLOB}20261223-lei-bottom-patterns/report.md",
        },
    ],
}

PAGE = ReportPage(task_dir=TASK, title=TITLE, json_ld=JSON_LD)

if __name__ == "__main__":
    raise SystemExit(main(PAGE, description=__doc__))
