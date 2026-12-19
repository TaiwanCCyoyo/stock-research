"""Resolve retained plans beside the study and local inputs beside this file."""

from pathlib import Path

HERE = Path(__file__).resolve().parent
PLANS = HERE.parents[1] / "exploration" / "astra-waves"


def evidence_input(name: str) -> Path:
    return (PLANS if name.endswith(".md") else HERE) / name
