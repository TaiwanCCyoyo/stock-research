from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from research_api.research_overview import create_research_overview_router
from research_core.research_overview import read_overview
from research_core.study_cards import REPO_ROOT


def _client(tasks_root: Path) -> TestClient:
    application = FastAPI()
    application.include_router(create_research_overview_router(tasks_root=tasks_root))
    return TestClient(application)


def test_committed_overview_is_valid_and_every_entry_has_a_task_folder() -> None:
    value = read_overview(REPO_ROOT / "tasks")
    assert value["studies"]
    assert [study["id"] for study in value["studies"] if not (REPO_ROOT / "tasks" / study["id"]).is_dir()] == []


def test_a_wrong_entry_is_named(tmp_path: Path) -> None:
    study = {"id": "20990101-x", "method": "ma", "question": "問", "answer": "答", "result": "很棒", "not_this": ["限制"]}
    (tmp_path / "research-overview.json").write_text(
        json.dumps({"schema": "research-overview.v1", "methods": [{"id": "ma"}], "studies": [study]}), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="20990101-x: result"):
        read_overview(tmp_path)


def test_api_serves_the_file_locally_and_nothing_in_public_mode(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("STOCK_RESEARCH_DATA_MODE", "local-private")
    client = _client(REPO_ROOT / "tasks")
    assert client.get("/research-overview").json() == read_overview(REPO_ROOT / "tasks")
    assert client.get("/research-overview", headers={"X-Research-Data-Mode": "public-synthetic"}).status_code == 503
    assert _client(tmp_path).get("/research-overview").status_code == 503

    monkeypatch.setenv("STOCK_RESEARCH_DATA_MODE", "public-synthetic")
    assert _client(REPO_ROOT / "tasks").get("/research-overview").json()["studies"] == []
