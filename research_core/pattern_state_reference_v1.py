"""Identity and fingerprint of a PR17 per-stock parts directory used as a comparison reference.

`scripts/pattern_state.py compare` reads PR17's stored detector parts. A directory name alone
does not say which run produced them, so before comparing we

- hash every file into a manifest (relative name, size, SHA-256) and hash the manifest, which
  gives a fingerprint that is stable for identical bytes and changes when any part changes;
- when the run's `phase-stock-result.json` sits beside the parts directory, require that the
  parts are exactly the stocks and artifact digests it lists, and refuse on any mismatch.

The fingerprint describes the reference; it does not move it into a managed location.
"""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from research_core.artifact_store import file_digest, object_digest

MANIFEST_SCHEMA = "pattern-state-reference-manifest.v1"
RUN_RESULT_NAME = "phase-stock-result.json"
RECEIPT_NAME = "receipt.json"
RETIREMENT_RECEIPT_NAME = "own-price-retirement-receipt.json"
RETIREMENT_PLAN_NAME = "own-price-retirement-plan.json"
PRICES_NAME = "prices.parquet"


class ReferenceMismatch(RuntimeError):
    """The reference parts do not match the run result that claims to describe them."""


def manifest(parts_root: Path, *, workers: int = 8) -> list[list[Any]]:
    """Sorted `[relative posix name, size, sha256]` for every file below `parts_root`."""
    files = sorted(path for path in parts_root.rglob("*") if path.is_file())
    if not files:
        raise ReferenceMismatch(f"no files below {parts_root}")
    with ThreadPoolExecutor(max_workers=workers) as pool:
        digests = list(pool.map(file_digest, files))
    return [[path.relative_to(parts_root).as_posix(), path.stat().st_size, digest] for path, digest in zip(files, digests, strict=True)]


def fingerprint(entries: list[list[Any]]) -> str:
    return object_digest({"schema": MANIFEST_SCHEMA, "files": entries})


def _retirement(run_root: Path, result: dict[str, Any]) -> dict[str, Any] | None:
    """The run's own-price retirement (each part's prices.parquet deleted after a handoff), if recorded."""
    receipt_path, plan_path = run_root / RETIREMENT_RECEIPT_NAME, run_root / RETIREMENT_PLAN_NAME
    if not receipt_path.is_file():
        return None
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    entries = result["pool"]["results"]
    if not receipt.get("complete") or not plan_path.is_file():
        raise ReferenceMismatch(f"{receipt_path} is incomplete or its plan is missing")
    if {receipt.get("original_input_id")} != {e["input_id"] for e in entries} or {receipt.get("original_source_id")} != {e["source_id"] for e in entries}:
        raise ReferenceMismatch("the price retirement receipt belongs to a different input or source than the run result")
    return {"plan": json.loads(plan_path.read_text(encoding="utf-8"))["price_files"], "receipt_sha256": file_digest(receipt_path)}


def verify_run_identity(parts_root: Path, entries: list[list[Any]]) -> dict[str, Any] | None:
    """Check the parts against `<parts_root>/../phase-stock-result.json`; None when there is none."""
    result_path = parts_root.parent / RUN_RESULT_NAME
    if not result_path.is_file():
        return None
    result = json.loads(result_path.read_text(encoding="utf-8"))
    pool = result.get("pool") or {}
    if not pool.get("complete") or result.get("phase") != "full_stock_checkpoints":
        raise ReferenceMismatch(f"{result_path} is not a complete full_stock_checkpoints result")
    retired = _retirement(parts_root.parent, result)
    listed = {entry["request_id"]: entry for entry in pool["results"]}
    actual: dict[str, dict[str, tuple[int, str]]] = {}
    for name, size, digest in entries:
        directory, _, leaf = str(name).partition("/")
        actual.setdefault(directory, {})[leaf] = (size, digest)
    if set(actual) != set(listed):
        missing, extra = sorted(set(listed) - set(actual)), sorted(set(actual) - set(listed))
        raise ReferenceMismatch(f"parts differ from the run result: {len(missing)} missing {missing[:3]}, {len(extra)} unexpected {extra[:3]}")
    for request_id, entry in listed.items():
        files = actual[request_id]
        expected = {artifact["path"]: (artifact["bytes"], artifact["sha256"]) for artifact in entry["artifacts"]}
        expected[RECEIPT_NAME] = files.get(RECEIPT_NAME, (0, ""))
        if retired is not None and PRICES_NAME not in files:
            planned = retired["plan"].get(f"parts/{request_id}/{PRICES_NAME}")
            if planned is None or (planned["bytes"], planned["sha256"]) != expected[PRICES_NAME]:
                raise ReferenceMismatch(f"part {request_id} has no prices.parquet and the retirement plan does not list the run result's digest for it")
            del expected[PRICES_NAME]
        if files != expected:
            differing = sorted(name for name in set(files) | set(expected) if files.get(name) != expected.get(name))
            raise ReferenceMismatch(f"part {request_id} (stock {entry['code']}) differs from the run result in {differing}")
        receipt = json.loads((parts_root / request_id / RECEIPT_NAME).read_text(encoding="utf-8"))
        if any(receipt.get(key) != entry.get(key) for key in ("request_id", "input_id", "source_id", "code")):
            raise ReferenceMismatch(f"part {request_id} receipt does not carry the run result's request, input, source and code ids")
    ids = {key: sorted({entry[key] for entry in listed.values()}) for key in ("input_id", "source_id")}
    if any(len(values) != 1 for values in ids.values()):
        raise ReferenceMismatch(f"the run result mixes several {sorted(k for k, v in ids.items() if len(v) != 1)}")
    return {
        "run_result": str(result_path),
        "run_result_sha256": file_digest(result_path),
        "own_price_retirement_receipt_sha256": retired["receipt_sha256"] if retired else None,
        "stocks": len(listed),
        "input_id": ids["input_id"][0],
        "source_id": ids["source_id"][0],
    }


def describe(parts_root: Path, *, workers: int = 8) -> dict[str, Any]:
    """Hash the reference, verify its run identity and return what to record next to a comparison."""
    started = time.perf_counter()
    entries = manifest(parts_root, workers=workers)
    identity = verify_run_identity(parts_root, entries)
    return {
        "path": str(parts_root),
        "fingerprint": fingerprint(entries),
        "manifest_schema": MANIFEST_SCHEMA,
        "files": len(entries),
        "bytes": sum(entry[1] for entry in entries),
        "run_identity": identity,
        "hashing_seconds": time.perf_counter() - started,
    }
