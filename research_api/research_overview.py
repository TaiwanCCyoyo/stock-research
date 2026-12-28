"""Read-only overview of past studies; the public demonstration gets an empty one."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Header, HTTPException

from research_core.research_overview import SCHEMA, read_overview
from research_core.study_cards import REPO_ROOT


def create_research_overview_router(*, tasks_root: Path | None = None) -> APIRouter:
    mode = os.environ.get("STOCK_RESEARCH_DATA_MODE", "public-synthetic")
    router = APIRouter(tags=["research overview"])

    @router.get("/research-overview")
    def overview(x_research_data_mode: str | None = Header(None)) -> dict[str, Any]:
        if mode not in {"local-private", "public-synthetic"} or (x_research_data_mode is not None and x_research_data_mode != mode):
            raise HTTPException(503, "資料模式設定無法確認，請檢查本機服務設定。")
        if mode == "public-synthetic":
            return {"schema": SCHEMA, "methods": [], "studies": []}
        try:
            return read_overview(tasks_root or REPO_ROOT / "tasks")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise HTTPException(503, "研究總覽暫時讀不到，請檢查 tasks/research-overview.json。") from exc

    return router
