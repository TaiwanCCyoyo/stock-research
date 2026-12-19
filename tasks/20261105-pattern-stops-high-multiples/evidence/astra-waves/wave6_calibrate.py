"""Causal cross-stock scale calibration. Only the just-finished directionless excursion is evaluated."""

import argparse
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any, cast

import numpy as np
import pandas as pd
from wave6_input import H, ScaleRow, scale_rows, unpack
from wave6_scales import MEMORY, QUANTILE
from wave_paths import evidence_input
from wave_reader import CUTOFF, TASK, V3, Archive

from research_core import scratch_runs
from research_core.live_producer import assert_producer_idle
from research_core.research_measurement_v1 import host_resources, phase_receipt, resource_sample
from research_core.run_receipt import InputSpec, changed_results, code_identity, fingerprint_inputs, write_run_receipt

HERE = Path(__file__).resolve().parent
METHODS = ["own", "market", "mix", "fixed2", "fixed4"]
DEF = "astra-reverse-scale.6a"


def write(path: Path, data: dict[str, Any]):
    with path.open("x", encoding="utf8") as h:
        json.dump(data, h, ensure_ascii=False, indent=1, default=str)


def panel(raw: Sequence[ScaleRow], codes: Sequence[str], cal: pd.DatetimeIndex) -> pd.DataFrame:
    n = len(codes)
    assert len(raw) == n and [row[0] for row in raw] == list(codes)
    y = np.stack([q[1] for q in raw])
    ok = np.stack([q[2] for q in raw])
    a = np.stack([q[3] for q in raw])
    symbols = np.array(codes)
    out = []
    stats = ["Code", "origin", "checked", "atr", "own", "market", "observed"]
    for s in range(0, len(cal) - H, H):
        if s < MEMORY - 1:
            continue
        batch = y[:, s - MEMORY + 1 : s + 1]
        # Pool every eligible historic sequence BEFORE inspecting the next window.
        valid = ok[:, s] & np.isfinite(batch).all(axis=1) & (a[:, s] > 0)
        if not valid.any():
            continue
        bank = batch[valid, :]
        mine = np.quantile(bank, QUANTILE, axis=1)
        common = float(np.quantile(bank, QUANTILE))
        observed = y[valid, s + H]
        out.append(
            pd.DataFrame(
                dict(Code=symbols[valid], origin=cal[s], checked=cal[s + H], atr=a[valid, s], own=mine, market=common, observed=observed),
                columns=pd.Index(stats),
            )
        )
    return pd.concat(out, ignore_index=True)


def score(t: pd.DataFrame) -> dict[str, Any]:
    d = t[t.observed.notna()].copy()
    d["mix"] = (d.own + d.market) / 2
    d["fixed2"] = 2.0
    d["fixed4"] = 4.0
    d["year"] = d.checked.dt.year
    losses = {}
    for m in METHODS:
        err = d.observed - d[m]
        loss = np.where(err >= 0, 0.9 * err, -0.1 * err)
        d[m + "_loss"] = loss
        d[m + "_covered"] = err <= 1e-10
        losses[m] = dict(loss=float(loss.mean()), coverage=float(d[m + "_covered"].mean()), median=float(cast(pd.Series, d[m]).median()))
    d["diff"] = d.own_loss - d.market_loss
    annual = cast(pd.DataFrame, d.groupby("year")[["diff"] + [k + "_loss" for k in METHODS]].mean())
    annual["n"] = d.groupby("year").size()
    per = d.groupby("Code")["diff"].agg(["mean", "size"])
    ix = np.random.default_rng(20261218).integers(0, len(annual), size=(2000, len(annual)))
    z = np.asarray(annual["n"])

    def band(m: str):
        value = (annual[m + "_loss"] - annual.market_loss).to_numpy()
        return np.quantile((value * z)[ix].sum(1) / z[ix].sum(1), [0.025, 0.975]).tolist()

    median = d.groupby("Code")["own"].median()
    width = d.groupby("Code")["own"].quantile(0.75) - d.groupby("Code")["own"].quantile(0.25)

    def quantiles(a: pd.Series):
        return np.quantile(a, [0.1, 0.5, 0.9]).tolist()

    return dict(
        starts=len(t),
        known=len(d),
        missing=len(t) - len(d),
        sessions=d.origin.nunique(),
        stocks=len(per),
        stocks_better=int((per["mean"] < 0).sum()),
        years_better=int((annual["diff"] < 0).sum()),
        methods=losses,
        interval={m: band(m) for m in METHODS if m != "market"},
        own_minus_market=float(d["diff"].mean()),
        years=annual.reset_index().to_dict("records"),
        median_per_code_q10_50_90=quantiles(cast(pd.Series, median)),
        per_code_iqr_q10_50_90=quantiles(cast(pd.Series, width)),
        observations_per_code=quantiles(cast(pd.Series, per["size"])),
    )


def process(a: Archive, run: scratch_runs.ScratchRun):
    identity = code_identity()
    files = [a.folder / "daily.parquet", a.folder / "run-receipt.json"] + [
        evidence_input(f)
        for f in ("wave6_plan.md", "wave6_input.md", "wave6_probe.json", "wave6_scales.py", "wave6_input.py", "wave6_calibrate.py", "wave_reader.py")
    ]
    fp = fingerprint_inputs([InputSpec(f.name, f, live_producer=False) for f in files])
    measure = json.loads((HERE / "wave6_probe.json").read_bytes())
    if not measure["parity"] or measure["generation"] != a.report["generation"]:
        raise ValueError("not measured")
    host = host_resources()
    if (host["physical_available_bytes"] or 0) < 3 * 1024**3:
        raise MemoryError("insufficient free RAM")
    phases = []
    start = resource_sample()
    raw = []
    for code in a.codes:
        raw.append(scale_rows(unpack(a, code)))
    phases.append(phase_receipt("read_scales", start, resource_sample()))
    start = resource_sample()
    data = panel(raw, a.codes, a.calendar)
    phases.append(phase_receipt("cross_section", start, resource_sample()))
    start = resource_sample()
    res = score(data)
    # Separate reference data available at the origin and audit-only magnitudes at the check date.
    r = run.path
    scales = data[["Code", "origin", "atr", "own", "market"]].copy()
    observed = data[["Code", "origin", "checked", "observed"]]
    scales.to_parquet(r / "scales.parquet", compression="zstd", index=False)
    observed.to_parquet(r / "calibration_only.parquet", compression="zstd", index=False)
    phases.append(phase_receipt("score_store", start, resource_sample()))
    start = resource_sample()
    if not scales.equals(pd.read_parquet(r / "scales.parquet")) or not observed.equals(pd.read_parquet(r / "calibration_only.parquet")):
        raise ValueError("parquet readback")
    phases.append(phase_receipt("readback", start, resource_sample()))
    print({k: v for k, v in res.items() if k not in ("years", "interval")}, flush=True)
    print(res["interval"])
    write(
        r / "report.json",
        dict(
            definition=DEF,
            parent=V3,
            generation=a.report["generation"],
            as_of=CUTOFF,
            summary=res,
            phases=phases,
            host=host,
            measurement=measure,
            limits=dict(workers=1, in_flight=1, ram_budget_bytes=3 * 1024**3),
        ),
    )
    path = r / "run-receipt.json"
    write_run_receipt(
        path,
        run_id=r.name,
        definition=DEF,
        expected_code=identity,
        inputs=fp,
        parameters=dict(
            parent=V3,
            generation=a.report["generation"],
            cutoff=CUTOFF,
            horizon=H,
            memory=MEMORY,
            quantile=QUANTILE,
            scope="Local exploratory scripts, project dependencies identified by Git commit. See input stats. No outcome labels.",
        ),
        results={k: r / k for k in ("scales.parquet", "calibration_only.parquet", "report.json")},
    )
    if changed_results(path):
        raise ValueError("changed results")
    print(r, flush=True)
    run.mark("complete")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", required=True)
    args = parser.parse_args()
    assert_producer_idle()
    with Archive(motion=False) as a:
        if len(a.codes) != 1942 or len(a.calendar) != 4110:
            raise ValueError("PR17 identity")
        with scratch_runs.create_run(
            TASK,
            args.run,
            purpose="Price-only reversal-scale percentiles and magnitude calibration. Local WP0.",
            owner="astra-wave6",
            depends_on=[str(a.folder)],
        ) as run:
            try:
                process(a, run)
            except Exception:
                run.mark("abandoned", reason="Failed before full verification")
                raise


if __name__ == "__main__":
    main()
