"""Opus CLI. No outcome columns. Use the interpreter from this project's venv."""

import argparse
import json
from pathlib import Path
from typing import cast

import numpy as np
import pandas as pd
from wave_reader import V3, V5, Archive, location, signal


def audit(a: Archive) -> None:
    from wave3_stock import FLAGS, totals
    from wave5_history import KEYS

    from research_core.pattern_stops_events_v1 import cooled_days

    motion = json.loads((location(V5) / "report.json").read_bytes())
    rows = 0
    keys = [s + "_" + k for s in ("w", "m") for k in KEYS]
    counts = np.zeros((len(keys), 4), dtype=np.int64)
    phase = np.zeros((len(FLAGS), 5), dtype=np.int64)
    for idx, c in enumerate(a.codes):
        # Read every stock and all 92 columns once. Verify all flags and aggregates.
        d = a.stock(c)
        if not np.isin(d[FLAGS].to_numpy(), [-1, 0, 1]).all():
            raise ValueError("tri-state " + c)
        if (d.eligible & ~d.quality).any():
            raise ValueError("bad eligibility")
        if cast(pd.Timestamp, (d["Date"] if "Date" in d else d.index).max()) > cast(pd.Timestamp, pd.Timestamp("2026-10-12")):
            raise ValueError("post cutoff")
        rows += len(d)
        vals = totals(d)
        phase[:, :4] += vals
        phase[:, 4] += vals[:, 3] > 0
        for side in ("w", "m"):
            f = d[side + "_all"] == 1
            if (
                not (d.loc[f, side + "_left"] < d.loc[f, side + "_neck"]).all()
                or not (d.loc[f, side + "_neck"] < d.loc[f, side + "_right"]).all()
                or not (d.loc[f, side + "_right"] < d.index[f]).all()
            ):
                raise ValueError("date order")
            js = d[[side + "_" + k for k in ("J1", "J2", "J3")]]
            if not np.array_equal(js.notna().all(axis=1), f):
                raise ValueError("J alignment")
            if not np.array_equal((js > 1 + 1e-9).all(axis=1), d[side + "_J"] == 1):
                raise ValueError("J mismatch")
        data = {k: d[k].to_numpy() == 1 for k in FLAGS + ["w_J", "m_J"]}
        eligible = d.eligible.to_numpy()
        for j, k in enumerate(keys):
            s = k[:2]
            if k.endswith("_other"):
                hit = data[s + "all"] & ~data[s + "J"]
            elif k.endswith("older_legs"):
                hit = (d[s + "J1"].to_numpy() > 1 + 1e-9) & (d[s + "J2"].to_numpy() > 1 + 1e-9)
            elif k in data:
                hit = data[k]
            else:
                hit = data[k[:-2]] & data[s + "J"]
            cool = int(cooled_days(hit, eligible).sum())
            counts[j] += [int(hit.sum()), int((hit & eligible).sum()), cool, int(cool > 0)]
        if (idx + 1) % 500 == 0:
            print(idx + 1, flush=True)
    for table, names, cols, rep in [
        (counts, keys, ["raw", "qualified", "cooled", "stocks"], motion),
        (phase, FLAGS, ["raw", "qualified", "unknown_eligible", "cooled", "stocks"], a.report),
    ]:
        for k, row in zip(names, table, strict=True):
            expected = [rep["counts"][k][name] for name in cols]
            if row.tolist() != expected:
                raise ValueError(str((k, row, expected)))
    print(json.dumps(dict(rows=rows, stocks=len(a.codes), primary=len(FLAGS), motion=len(keys), status="verified")))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["audit", "stock", "totals"])
    parser.add_argument("--code", default="4506")
    parser.add_argument("--flags", nargs="+", default=["w_J"])
    parser.add_argument("--until", default="2026-10-12")
    parser.add_argument("--main", type=Path, default=location(V3))
    parser.add_argument("--motion", type=Path, default=location(V5))
    parser.add_argument("--events", action="store_true")
    args = parser.parse_args()
    if args.action == "audit" and (args.main != location(V3) or args.motion != location(V5)):
        raise ValueError("audit is tied to the original release")
    with Archive(args.main, args.motion) as a:
        if args.action == "audit":
            audit(a)
        elif args.action == "totals":
            for r in (a.report, json.loads((args.motion / "report.json").read_bytes())):
                for name, row in r["counts"].items():
                    print(name, row["raw"], row["qualified"], row["cooled"], row["stocks"])
        else:
            d = a.stock(args.code).loc[: args.until]
            columns = list(dict.fromkeys(["eligible", "pos60", "pos250", "pos500", "large", "medium", "small", "flat", "held_flat", "higher", *args.flags]))
            if args.events:
                d = d[signal(d, *args.flags)]
            print(d[columns].tail(12).round(3).to_string())


if __name__ == "__main__":
    main()
