"""Build `web-report/index.html` from `report.md`, so the Dashboard reader sees the whole report.

Usage::

    uv run python tasks/20261228-volume-gap-target/build_web_report.py          # write web-report/index.html
    uv run python tasks/20261228-volume-gap-target/build_web_report.py --check  # fail if it is out of date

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

TITLE = "兩個大量區中間越空，越容易掉到下一塊嗎：收尾報告"

JSON_LD: dict[str, Any] = {
    "@context": "https://schema.org",
    "@type": "Report",
    "identifier": TASK.name,
    "name": TITLE,
    "dateCreated": "2027-01-01",
    "citation": "../research-lineage.md",
    "isBasedOn": [
        {
            "@type": "CreativeWork",
            "identifier": "20261218-volume-terrain",
            "name": "volume-terrain",
            "description": "方法來源：分價量的算法；承接它的 Q6、Q8",
            "url": f"{BLOB}20261218-volume-terrain/report.md",
        },
        {
            "@type": "CreativeWork",
            "identifier": "20261228-lei-source-reread",
            "name": "lei-source-reread",
            "description": "方法來源：老雷公開判斷的盤點、先數次數再決定的做法；承接它的 Q2",
            "url": f"{BLOB}20261228-lei-source-reread/report.md",
        },
    ],
}

PAGE = ReportPage(task_dir=TASK, title=TITLE, json_ld=JSON_LD)

if __name__ == "__main__":
    raise SystemExit(main(PAGE, description=__doc__))
