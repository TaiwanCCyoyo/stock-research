"""The plain answer of every past study, one file read by the dashboard and in conversation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

SCHEMA = "research-overview.v1"
FILE_NAME = "research-overview.json"
RESULTS = ("有線索", "沒過關", "分不出來", "結果不一致", "只描述", "還沒有答案", "找不到報告")


def read_overview(tasks_root: Path) -> dict[str, Any]:
    """Read tasks/research-overview.json; ValueError names the entry to fix."""
    value = json.loads((tasks_root / FILE_NAME).read_text(encoding="utf-8"))
    if value.get("schema") != SCHEMA:
        raise ValueError(f"{FILE_NAME}: schema must be {SCHEMA}")
    methods = {method["id"] for method in value["methods"]}
    seen: set[str] = set()
    for study in value["studies"]:
        identity = study["id"]
        if identity in seen:
            raise ValueError(f"{identity}: listed twice")
        seen.add(identity)
        if study["method"] not in methods:
            raise ValueError(f"{identity}: unknown method {study['method']!r}")
        if study["result"] not in RESULTS:
            raise ValueError(f"{identity}: result must be one of {'、'.join(RESULTS)}")
        if not study["question"] or not study["answer"] or not study["not_this"]:
            raise ValueError(f"{identity}: question, answer and not_this are required")
    return value
