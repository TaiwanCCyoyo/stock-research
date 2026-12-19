"""Per-stock expanding, shrunk response to completed nondirectional moves. No execution or trading returns."""

import argparse
from pathlib import Path
from typing import Any, cast

import numpy as np
import pandas as pd
from wave6_calibrate import DEF, HERE, write
from wave6_peers import FILES, PEER_RUN, SCALE_RUN, VERSION
from wave_paths import evidence_input
from wave_reader import CUTOFF, TASK, location, verify

from research_core import scratch_runs
from research_core.live_producer import assert_producer_idle
from research_core.research_measurement_v1 import phase_receipt, resource_sample
from research_core.run_receipt import InputSpec, changed_results, code_identity, fingerprint_inputs, write_run_receipt

RESULT = "astra-wave6-memory-20261218-a"
MODEL = "astra-memory.6d"
KEYS = ["fixed", "peers", "individual", "misplaced", "combined"]


def estimate(obs: pd.DataFrame, peers: pd.DataFrame) -> pd.DataFrame:
    groups = {t: d.sort_values("Code") for t, d in peers.groupby("origin")}
    history: dict[str, tuple[int, float]] = {}
    panels = []
    last = None
    for t, g in obs.groupby("origin", sort=True):
        if last is not None and last > t:
            raise ValueError("check unavailable")
        last = g.checked.iat[0]
        if last <= t or g.checked.nunique() != 1:
            raise ValueError("invalid check timing")
        if t in groups:
            d = groups[t].copy()
            if set(d.Code) != set(g.Code):
                raise ValueError("interval mismatch")
            values = np.array([history.get(c, (0, 0.0)) for c in d.Code])
            n = values[:, 0]
            bias = (128 + values[:, 1]) / (128 + n)
            d["n"] = n.astype(int)
            d["bias"] = bias
            d["fixed"] = 3.0
            d["peers"] = 3 * d.peer / d.market
            d["individual"] = 3 * bias
            d["misplaced"] = d.peers * np.roll(bias, 1)
            d["combined"] = d.peers * bias
            panels.append(d)
        # Nothing from this period is visible until the next origin.
        actual = g[g.observed.notna()]
        mean = float(actual.observed.mean())
        if not mean > 0:
            continue
        for code, y in zip(actual.Code, actual.observed, strict=True):
            n0, s = history.get(code, (0, 0.0))
            history[code] = (n0 + 1, s + float(y) / mean)
    return pd.concat(panels, ignore_index=True)


def summarize(obs: pd.DataFrame) -> dict[str, Any]:
    d = obs[obs.observed.notna()].copy()
    d["year"] = d.checked.dt.year
    metrics = {}
    for k in KEYS:
        delta = d.observed - d[k]
        d[k + "_loss"] = np.where(delta >= 0, 0.9 * delta, -0.1 * delta)
        metrics[k] = dict(loss=float(d[k + "_loss"].mean()), coverage=float((delta <= 1e-10).mean()))
    block = cast(pd.DataFrame, d.groupby("year")[[k + "_loss" for k in KEYS]].mean())
    block["n"] = d.groupby("year").size()
    n = block.n.to_numpy()
    ix = np.random.default_rng(20261218).integers(0, len(n), (2000, len(n)))
    comparisons = {}
    for k in KEYS[:-1]:
        diff = d.combined_loss - d[k + "_loss"]
        years = block.combined_loss - block[k + "_loss"]
        sums = years.to_numpy() * n
        comparisons[k] = dict(
            delta=float(diff.mean()),
            relative_reduction=float(-diff.mean() / metrics[k]["loss"]),
            better_stocks=int((diff.groupby(d.Code).mean() < 0).sum()),
            years=int((years < 0).sum()),
            interval=np.quantile(sums[ix].sum(1) / n[ix].sum(1), [0.025, 0.975]).tolist(),
        )
    return dict(
        n=len(d),
        missing=len(obs) - len(d),
        stocks=d.Code.nunique(),
        metrics=metrics,
        comparisons=comparisons,
        scale=np.quantile(d.combined, [0.1, 0.5, 0.9]).tolist(),
        bias=np.quantile(d.bias, [0.1, 0.5, 0.9]).tolist(),
        annual=block.reset_index().to_dict("records"),
    )


def evaluate(r: scratch_runs.ScratchRun, s: Path, p: Path, header: dict[str, Any]):
    files = [s / "calibration_only.parquet", p / "peers.parquet", HERE / "wave6_memory.py", evidence_input("wave6_memory_plan.md")]
    fp = fingerprint_inputs([InputSpec(x.name, x, live_producer=False) for x in files])
    identity = code_identity()
    start = resource_sample()
    obs = pd.read_parquet(files[0])
    peers = pd.read_parquet(files[1])
    predicted = estimate(obs, peers)
    merged = predicted.merge(obs, how="left", on=["Code", "origin"], validate="one_to_one")
    if merged.checked.isna().any() or len(merged) != len(peers):
        raise ValueError("bad join")
    test = merged.checked.dt.year >= 2018
    main = summarize(cast(pd.DataFrame, merged[test]))
    prior = summarize(cast(pd.DataFrame, merged[~test]))
    if main["n"] != 176230:
        raise ValueError("population changed")
    root = r.path
    predicted.to_parquet(root / "profiles.parquet", compression="zstd", index=False)
    t1 = resource_sample()
    pd.testing.assert_frame_equal(predicted, pd.read_parquet(root / "profiles.parquet"), check_exact=True)
    dates = predicted.origin.unique()
    for cut in dates[[0, len(dates) // 2, -1]]:
        short = cast(pd.DataFrame, obs[obs.origin <= cut].copy())
        short.loc[short.origin == cut, "observed"] = np.nan
        alt = estimate(short, cast(pd.DataFrame, peers[peers.origin <= cut]))
        pd.testing.assert_frame_equal(predicted[predicted.origin <= cut].reset_index(drop=True), alt, check_exact=True)
    write(
        root / "report.json",
        dict(
            definition=MODEL,
            as_of=CUTOFF,
            parents=[s.name, p.name],
            generation=header["generation"],
            main=main,
            prior=prior,
            timing=[phase_receipt("compute_store", start, t1), phase_receipt("prefix_parity", t1, resource_sample())],
        ),
    )
    path = root / "run-receipt.json"
    write_run_receipt(
        path,
        run_id=root.name,
        definition=MODEL,
        expected_code=identity,
        inputs=fp,
        parameters=dict(
            generation=header["generation"],
            as_of=CUTOFF,
            shrink=128,
            parents=[s.name, p.name],
            project="Local diagnostic. Commit identifies dependencies only.",
        ),
        results={k: root / k for k in ("profiles.parquet", "report.json")},
    )
    if changed_results(path):
        raise ValueError("receipt")
    r.mark("complete")
    print(main["metrics"], main["comparisons"], main["scale"])
    print("earlier", prior["metrics"])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", required=True)
    arg = parser.parse_args()
    assert_producer_idle()
    s, p = location(SCALE_RUN), location(PEER_RUN)
    source = verify(s, DEF, FILES)
    header = verify(p, VERSION, ["peers.parquet", "report.json"])
    if header["parent"] != s.name or source["generation"] != header["generation"]:
        raise ValueError("mixed inputs")
    with scratch_runs.create_run(
        TASK, arg.run, owner="astra-wave6", purpose="Assess stock-specific memory without directional labels", depends_on=[str(s), str(p)]
    ) as r:
        try:
            evaluate(r, s, p, header)
        except Exception:
            r.mark("abandoned", reason="validation failed")
            raise


if __name__ == "__main__":
    main()
