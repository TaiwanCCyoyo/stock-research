"""Build, compare and measure the daily pattern state (`pattern-state.v1`) without publishing it.

compare   recompute stocks from a pinned adjusted-daily generation and compare row for row with
          PR17's stored detector parts (states, unknown reasons, raw events)
measure   20-stock probe: wall/CPU, RSS, I/O, 1/2/4 workers with identical results, tail-window
          check; writes measurement.json into a scratch run
build     write the three Parquet files for chosen codes into a scratch run (never into derived/)

Every command refuses the weekday 18:00-18:45 window and running producer tasks, and nothing
here writes below the shared root's `derived/`; publication follows the owner's merge.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

from research_core import maintained_adjusted_daily as maintained
from research_core import pattern_state_check_v1 as check
from research_core import pattern_state_reference_v1 as reference
from research_core import pattern_state_v1 as state
from research_core import scratch_runs
from research_core.live_producer import assert_producer_idle
from research_core.research_measurement_v1 import host_resources, phase_receipt, resource_sample
from research_core.run_receipt import code_identity
from research_core.shared_data import shared_data_root

LOGGER = logging.getLogger(__name__)
TASK = "20261105-pattern-stops-high-multiples"
PINNED_GENERATION = "2026-10-15-20261015T161626Z"
PINNED_ASOF = "2026-10-12"
UNIVERSE = Path(__file__).resolve().parent.parent / "tasks" / "20261021-momentum-only-doubling" / "pr17-universe-v1.json"


def _emit(text: str) -> None:
    print(text)  # noqa: T201 - CLI output


def probe_codes() -> list[str]:
    from research_core.strength_flags_run_v1 import representative_codes

    universe = json.loads(UNIVERSE.read_text(encoding="utf-8"))["codes"]
    return representative_codes(universe)


def _worker_summary(report: dict[str, Any]) -> dict[str, Any]:
    peaks: dict[int, int] = {}
    io: dict[str, int] = {"read_bytes": 0, "write_bytes": 0}
    for batch in report["batch_receipts"]:
        native = batch.get("native") or {}
        peaks[batch["pid"]] = max(peaks.get(batch["pid"], 0), native.get("peak_working_set_process_lifetime_bytes", 0))
        delta = native.get("io_delta", {})
        io["read_bytes"] += delta.get("ReadTransferCount", 0)
        io["write_bytes"] += delta.get("WriteTransferCount", 0)
    return {"peak_working_set_bytes_by_pid": {str(pid): peak for pid, peak in peaks.items()}, "io": io}


def _compare_one(job: tuple[str, str, str]) -> check.Comparison:
    code, root, part = job
    try:
        prepared = state.read_prepared(Path(root), PINNED_GENERATION, PINNED_ASOF, [code])[code]
        return check.compare_stock(state.compute_stock(code, prepared, detail=True), Path(part))
    except Exception as error:  # noqa: BLE001 - one failing stock is reported, never hides the other results
        return check.Comparison(code, [f"comparison raised {type(error).__name__}: {error}"])


def _describe_reference(path: Path) -> dict[str, Any]:
    """Fingerprint and identity-check the reference parts; a mismatch raises `reference.ReferenceMismatch`."""
    described = reference.describe(path)
    if described["run_identity"] is None:
        LOGGER.warning("no %s beside %s: only the fingerprint identifies this reference", reference.RUN_RESULT_NAME, path)
    return described


def _reference_status(described: dict[str, Any], expected: str | None) -> str:
    """`run_identity` (verified against its run result), `pinned_fingerprint` (equals a pre-agreed hash) or `unverified`."""
    if described["run_identity"] is not None:
        return "run_identity"
    if expected is not None and described["fingerprint"] == expected:
        return "pinned_fingerprint"
    return "unverified"


def cmd_compare(args: argparse.Namespace) -> int:
    parts_root = Path(args.reference)
    expected = getattr(args, "expect_fingerprint", None)
    try:
        described = _describe_reference(parts_root)
    except reference.ReferenceMismatch as error:
        LOGGER.error("reference refused: %s", error)
        return 2
    if expected is not None and described["fingerprint"] != expected:
        LOGGER.error("reference refused: fingerprint %s differs from --expect-fingerprint %s", described["fingerprint"], expected)
        return 2
    status = _reference_status(described, expected)
    if args.all and status == "unverified":
        LOGGER.error(
            "reference refused: compare --all is the formal full-market check and needs a verified run identity (%s beside the parts) "
            "or --expect-fingerprint <sha> pinned beforehand",
            reference.RUN_RESULT_NAME,
        )
        return 2
    described["verification"] = status
    if status == "unverified":
        described["notice"] = "UNVERIFIED reference: only fingerprinted, not checked against a run result; this is a probe, not formal equivalence evidence"
        LOGGER.warning(described["notice"])
    codes = json.loads(UNIVERSE.read_text(encoding="utf-8"))["codes"] if args.all else (args.codes or probe_codes())
    parts = check.part_directories(parts_root, codes)
    root = shared_data_root()
    jobs = [(code, str(root), str(parts[code])) for code in codes]
    started = time.perf_counter()
    if args.workers > 1:
        with ProcessPoolExecutor(max_workers=args.workers, initializer=state._worker_init) as pool:  # noqa: SLF001 - same thread limits as the build
            comparisons = list(pool.map(_compare_one, jobs, chunksize=4))
    else:
        comparisons = [_compare_one(job) for job in jobs]
    for comparison in comparisons:
        if not comparison.equal:
            LOGGER.warning("%s %s", comparison.code, comparison.problems)
    summary = {
        **check.summarize(comparisons),
        "wall_seconds": time.perf_counter() - started,
        "generation": PINNED_GENERATION,
        "as_of": PINNED_ASOF,
        "source_status_sha256": maintained.current_generation(root, generation=PINNED_GENERATION)["status_sha256"],
        "reference": described,
        "code": code_identity(),
    }
    _emit(json.dumps(summary, indent=2, sort_keys=True))
    return 0 if summary["equal_stocks"] == summary["stocks"] else 1


def cmd_measure(args: argparse.Namespace) -> int:
    parts_root = Path(args.reference)
    try:
        described = _describe_reference(parts_root)
    except reference.ReferenceMismatch as error:
        LOGGER.error("reference refused: %s", error)
        return 2
    codes = probe_codes()
    root = shared_data_root()
    status = maintained.current_generation(root, generation=PINNED_GENERATION)
    report: dict[str, Any] = {
        "codes": codes,
        "reference": described,
        "host": host_resources(),
        "code": code_identity(),
        "source_generation": {"generation": PINNED_GENERATION, "as_of": PINNED_ASOF, "status_sha256": status["status_sha256"]},
        "runs": {},
    }
    with scratch_runs.create_run(
        TASK,
        args.run,
        purpose="pattern-state.v1 20-stock probe: cost, workers equality, tail-window check (no outcome labels)",
        owner="pattern-state-shared",
        depends_on=[str(parts_root)],
    ) as run:
        first_build: Path | None = None
        for workers in args.workers:
            assert_producer_idle()
            out = run.path / f"w{workers}"
            before = resource_sample()
            built = state.build_generation(out, root=root, generation=PINNED_GENERATION, asof=PINNED_ASOF, codes=codes, workers=workers, batch=args.batch)
            parent = phase_receipt(f"build_w{workers}", before, resource_sample())
            entry = {**{k: v for k, v in built.items() if k != "batch_receipts"}, "workers_summary": _worker_summary(built), "parent_process": parent}
            if first_build is None:
                first_build = out
            else:
                entry["identical_to_workers_1"] = check.tables_equal(first_build, out)
            report["runs"][f"workers_{workers}"] = entry
            run.heartbeat(progress={"step": len(report["runs"]), "total": len(args.workers), "label": f"workers={workers}"})
            LOGGER.info("workers=%d wall=%.1fs", workers, built["wall_seconds"])
        compared = []
        parts = check.part_directories(parts_root, codes)
        started = time.perf_counter()
        tails: list[dict[str, Any]] = []
        for code in codes:
            prepared = state.read_prepared(root, PINNED_GENERATION, PINNED_ASOF, [code])[code]
            full = state.compute_stock(code, prepared, detail=True)
            compared.append(check.compare_stock(full, parts[code]))
            tails.extend(check.tail_check(code, prepared, full, sessions=n) for n in args.tails)
        report["pr17_equivalence"] = {**check.summarize(compared), "wall_seconds": time.perf_counter() - started}
        report["tail_window"] = {
            "windows": args.tails,
            "mismatching": [t for t in tails if t["differing_columns"] or not t["events_equal"]],
            "checked": len(tails),
        }
        (run.path / "measurement.json").write_text(json.dumps(report, indent=2, sort_keys=True, default=str), encoding="utf-8")
        run.mark("complete")
    _emit(json.dumps(report, indent=2, sort_keys=True, default=str))
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    assert_producer_idle()
    root = shared_data_root()
    status = maintained.current_generation(root, generation=args.generation)
    codes = args.codes or probe_codes()
    with scratch_runs.create_run(TASK, args.run, purpose="pattern-state.v1 build (not published)", owner="pattern-state-shared") as run:
        built = state.build_generation(
            run.path / "generation", root=root, generation=args.generation, asof=str(status["asof"]), codes=codes, workers=args.workers
        )
        document = {
            "definition": state.definition(built["columns"]),
            "source": {"family": maintained.FAMILY, "generation": args.generation, "asof": status["asof"], "status_sha256": status["status_sha256"]},
            "code": code_identity(),
            **{k: v for k, v in built.items() if k not in ("batch_receipts", "columns")},
        }
        (run.path / "generation" / "status.json").write_text(json.dumps(document, indent=2, sort_keys=True, default=str), encoding="utf-8")
        run.mark("complete")
    _emit(json.dumps(document, indent=2, sort_keys=True, default=str))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    compare = sub.add_parser("compare")
    compare.add_argument("--reference", required=True, help="PR17 parts directory (the run's phase-stock-result.json is expected beside it)")
    compare.add_argument("--expect-fingerprint", help="fingerprint pinned beforehand: a different one is refused; a match lets --all run without a run result")
    compare.add_argument("--codes", nargs="*")
    compare.add_argument("--all", action="store_true", help="every PR17 universe stock (1,942)")
    compare.add_argument("--workers", type=int, default=1)
    measure = sub.add_parser("measure")
    measure.add_argument("--reference", required=True, help="PR17 parts directory")
    measure.add_argument("--run", required=True)
    measure.add_argument("--workers", type=int, nargs="+", default=[1, 2, 4])
    measure.add_argument("--batch", type=int, default=4)
    measure.add_argument("--tails", type=int, nargs="+", default=[1000, 1500])
    build = sub.add_parser("build")
    build.add_argument("--run", required=True)
    build.add_argument("--generation", required=True)
    build.add_argument("--codes", nargs="*")
    build.add_argument("--workers", type=int, default=1)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    assert_producer_idle()
    return {"compare": cmd_compare, "measure": cmd_measure, "build": cmd_build}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
