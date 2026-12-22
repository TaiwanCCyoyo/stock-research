"""Build `web-report/index.html` from `report.md`, so the Dashboard reader sees the whole report.

The Dashboard serves `web-report/` alone (`/reports/<task-id>/`) inside a sandboxed iframe, so the
page must carry the full evidence itself instead of linking to files beside it. This renders all of
`report.md` (30-second review, headline, publication check, P1–P5, 承諾 vs 交付, open questions)
with markdown-it, gives each heading the GitHub-style id that the report's own `#...` links use,
and points links to other repository files at their copy on `main` for standalone readers.

Usage::

    uv run python tasks/20261218-volume-terrain/build_web_report.py          # write web-report/index.html
    uv run python tasks/20261218-volume-terrain/build_web_report.py --check  # fail if it is out of date

Run prettier on the page after writing it (the pre-commit hook does). `--check` compares with all
whitespace removed, so prettier's re-indentation does not count as a difference.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

TASK = Path(__file__).resolve().parent
sys.path.insert(0, str(TASK.parents[1]))  # run as a script: put the repository root on the path

from research_core.closeout_web_report import BLOB, ReportPage, main  # noqa: E402

TASK_ID = TASK.name
TITLE = "分價量地形模型（Extra）：收尾報告"

JSON_LD: dict[str, Any] = {
    "@context": "https://schema.org",
    "@type": "Report",
    "identifier": TASK_ID,
    "name": TITLE,
    "dateCreated": "2026-12-22",
    "citation": "../research-lineage.md",
    "isBasedOn": [
        {
            "@type": "CreativeWork",
            "identifier": "20261105-pattern-stops-high-multiples",
            "name": "pattern-stops-high-multiples",
            "description": "方法來源：分價量定義與選帶方式、1,942 檔母體與 2010-01-04 起日曆；該研究尚無結果，本研究不承接它的待解問題",
            "url": f"{BLOB}20261105-pattern-stops-high-multiples/mission.md",
        },
        {
            "@type": "CreativeWork",
            "identifier": "volume-by-price.v1",
            "name": "volume-by-price.v1（#194）",
            "description": "直接使用的定義：120 日分價量與選帶 bands_at，本研究沒有改它",
            "url": f"{BLOB}{TASK_ID}/cards/volume-by-price.md",
        },
    ],
}

PAGE = ReportPage(task_dir=TASK, title=TITLE, json_ld=JSON_LD)

if __name__ == "__main__":
    raise SystemExit(main(PAGE, description=__doc__))
