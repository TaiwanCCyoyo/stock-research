"""Version 6C. Walk-forward historical peers. Only reference columns may enter a shape model."""

import argparse
from collections import deque
from pathlib import Path
from typing import Any, cast

import numpy as np
import pandas as pd
from numpy.typing import NDArray
from wave6_calibrate import DEF, write
from wave6_input import Job, restore, unpack
from wave6_scales import Floats
from wave_paths import evidence_input
from wave_reader import CUTOFF, TASK, Archive, location, verify

from research_core import scratch_runs
from research_core.live_producer import assert_producer_idle
from research_core.research_measurement_v1 import phase_receipt, resource_sample
from research_core.run_receipt import InputSpec, changed_results, code_identity, fingerprint_inputs, write_run_receipt

SCALE_RUN = "astra-wave6-20261218-a"
PEER_RUN = "astra-wave6-peers-20261218-a"
VERSION = "astra-peers.6c"
KEYS = ("own", "market", "fixed2", "fixed3", "fixed4", "heat_only", "eff_only", "peer")
FILES = ["scales.parquet", "calibration_only.parquet", "report.json"]


def states(job: Job):
    c, _ = restore(job)
    a = pd.Series(job[3])
    v = a / a.rolling(128).median()
    e = pd.Series(c).diff().abs().rolling(64).sum() / a.rolling(64).sum()
    return np.stack((v, e))


def group(x: pd.Series):
    return np.clip(np.ceil(x.rank(pct=True, method="average").to_numpy() * 5) - 1, 0, 4).astype(int)


def factor(u: Floats, g: NDArray[np.int_], n: int):
    x = np.ones(n)
    base = np.quantile(u, 0.90)
    if base <= 0:
        raise ValueError("degenerate peer sample")
    for i in range(n):
        subset = u[g == i]
        if len(subset):
            x[i] = 1 + len(subset) / (len(subset) + 128) * (np.quantile(subset, 0.90) / base - 1)
    return x


def forecast(df: pd.DataFrame) -> pd.DataFrame:
    # Each record goes into the estimation pool only when its check date is reached.
    history: deque[tuple[pd.Timestamp, Floats]] = deque(maxlen=32)
    results = []
    for key, d in df.groupby("origin", sort=True):
        t = cast(pd.Timestamp, key)
        x = d.copy()
        if not x.checked.nunique() == 1 or x.checked.iat[0] <= t:
            raise ValueError("wrong check date")
        if history and history[-1][0] > t:
            raise ValueError("unavailable observation")
        v = group(x.heat)
        e = group(x.eff)
        x["cell"] = 5 * v + e
        if len(history) == 32:
            rows = np.concatenate([r for _, r in history])
            u = rows[:, 0]
            g = rows[:, 1].astype(int)
            x["heat_only"] = x.market * factor(u, g // 5, 5)[v]
            x["eff_only"] = x.market * factor(u, g % 5, 5)[e]
            x["peer"] = x.market * factor(u, g, 25)[5 * v + e]
            x["training_n"] = np.bincount(g, minlength=25)[5 * v + e]
            results.append(x)
        # Current outcome is not a feature or a membership test.
        u = (x.observed / x.market).to_numpy()
        history.append((x.checked.iat[0], np.stack((u, x.cell.to_numpy()), axis=1)[np.isfinite(u)]))
    return pd.concat(results, ignore_index=True)


def summarize(table: pd.DataFrame) -> dict[str, Any]:
    d = table[table.observed.notna()].copy()
    d["year"] = d.checked.dt.year
    metrics = {}
    for key in KEYS:
        if key.startswith("fixed"):
            d[key] = float(key[-1])
        diff = d.observed - d[key]
        d[key + "_loss"] = np.where(diff >= 0, 0.9 * diff, -0.1 * diff)
        metrics[key] = dict(loss=float(d[key + "_loss"].mean()), coverage=float((diff <= 1e-10).mean()))
    annual = cast(pd.DataFrame, d.groupby("year")[[k + "_loss" for k in KEYS]].mean())
    annual["n"] = d.groupby("year").size()
    n = annual.n.to_numpy()
    ix = np.random.default_rng(20261218).integers(0, len(n), size=(2000, len(n)))
    comparisons = {}
    for k in KEYS[:-1]:
        delta = d.peer_loss - d[k + "_loss"]
        by_stock = delta.groupby(d.Code).mean()
        yearly = annual.peer_loss - annual[k + "_loss"]
        ci = np.quantile((yearly.to_numpy() * n)[ix].sum(axis=1) / n[ix].sum(axis=1), [0.025, 0.975])
        comparisons[k] = dict(
            mean_difference=float(delta.mean()),
            improvement=float(-delta.mean() / metrics[k]["loss"]),
            better_stocks=int((by_stock < 0).sum()),
            better_years=int((yearly < 0).sum()),
            interval=ci.tolist(),
        )
    cells = []
    for cell, f in d.groupby("cell"):
        cells.append(
            dict(
                cell=int(cast(int, cell)),
                n=len(f),
                median_scale=float(f.peer.median()),
                median_market=float(f.market.median()),
                median_factor=float((f.peer / f.market).median()),
                coverage=float((f.observed <= f.peer + 1e-10).mean()),
            )
        )
    return dict(
        n=len(d),
        missing=len(table) - len(d),
        stocks=d.Code.nunique(),
        periods=d.origin.nunique(),
        metrics=metrics,
        comparisons=comparisons,
        annual=annual.reset_index().to_dict("records"),
        cells=cells,
    )


def prepare(a: Archive, root: Path) -> pd.DataFrame:
    known = pd.read_parquet(root / "scales.parquet")
    diag = pd.read_parquet(root / "calibration_only.parquet")
    t = known.merge(diag, on=["Code", "origin"], how="left", validate="one_to_one")
    if t.checked.isna().any():
        raise ValueError("lost calibration dates")
    ids = t.Code.map(a.groups).to_numpy()
    days = a.calendar.get_indexer(t.origin)
    if np.any(days < 0) or not np.array_equal(a.calendar.get_indexer(t.checked), days + 16):
        raise ValueError("calendar")
    features = np.stack([states(unpack(a, c)) for c in a.codes])
    t["heat"] = features[ids, 0, days]
    t["eff"] = features[ids, 1, days]
    if not np.isfinite(t[["heat", "eff"]].to_numpy()).all():
        raise ValueError("missing feature")
    return t


def run_archive(a: Archive, run: scratch_runs.ScratchRun, root: Path):
    start = resource_sample()
    identity = code_identity()
    files = [root / k for k in FILES] + [a.folder / "daily.parquet"] + [evidence_input(k) for k in ("wave6_peer_plan.md", "wave6_input.py", "wave6_peers.py")]
    fp = fingerprint_inputs([InputSpec(p.name, p, live_producer=False) for p in files])
    labels = prepare(a, root)
    t1 = resource_sample()
    pred = forecast(labels)
    late = pred.checked.dt.year >= 2018
    main = summarize(cast(pd.DataFrame, pred[late]))
    prior = summarize(cast(pd.DataFrame, pred[~late]))
    stored = pred.drop(columns=["checked", "observed"])
    p = run.path
    stored.to_parquet(p / "peers.parquet", compression="zstd", index=False)
    t2 = resource_sample()
    pd.testing.assert_frame_equal(stored, pd.read_parquet(p / "peers.parquet"), check_exact=True)
    # Mutate the check column from a mid-history point onward; all forecasts through that origin must match.
    cut = stored.origin.unique()[len(stored.origin.unique()) // 2]
    sub = cast(pd.DataFrame, labels[labels.origin <= cut].copy())
    sub.loc[sub.origin == cut, "observed"] = np.nan
    verify_cut = forecast(sub).drop(columns=["checked", "observed"])
    pd.testing.assert_frame_equal(stored[stored.origin <= cut].reset_index(drop=True), verify_cut, check_exact=True)
    t3 = resource_sample()
    write(
        p / "report.json",
        dict(
            definition=VERSION,
            as_of=CUTOFF,
            generation=a.report["generation"],
            parent=root.name,
            main=main,
            prior=prior,
            timing=[phase_receipt("input", start, t1), phase_receipt("predict", t1, t2), phase_receipt("verify", t2, t3)],
            prefix_test=str(cut),
        ),
    )
    receipt = p / "run-receipt.json"
    write_run_receipt(
        receipt,
        run_id=p.name,
        definition=VERSION,
        inputs=fp,
        expected_code=identity,
        parameters=dict(
            parent=root.name, as_of=CUTOFF, blocks=32, shrink=128, bins=5, workers=1, scope="WP0 local, code commit identifies project dependencies only"
        ),
        results={k: p / k for k in ("report.json", "peers.parquet")},
    )
    if changed_results(receipt):
        raise ValueError("bad receipt")
    for z in (main, prior):
        print(z["n"], z["stocks"], z["metrics"])
        print({k: z["comparisons"][k] for k in ["market", "fixed3"]})
    run.mark("complete")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", required=True)
    args = parser.parse_args()
    assert_producer_idle()
    root = location(SCALE_RUN)
    ref = verify(root, DEF, FILES)
    with Archive(motion=False) as a:
        if ref["parent"] != a.folder.name or ref["generation"] != a.report["generation"]:
            raise ValueError("archive mismatch")
        with scratch_runs.create_run(
            TASK, args.run, owner="astra-wave6", purpose="Directional-neutral peer scales; prices only", depends_on=[str(a.folder), str(root)]
        ) as run:
            try:
                run_archive(a, run, root)
            except Exception:
                run.mark("abandoned", reason="failed validation")
                raise


if __name__ == "__main__":
    main()
