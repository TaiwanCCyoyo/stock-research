"""Post-hoc cross-tab after examining 4506. Existing labels only, no outcomes or reclassification."""

import json
from pathlib import Path

import numpy as np
from wave7_read import Seventh
from wave_reader import Archive


def cross():
    with Seventh() as s, Archive(motion=False) as a:
        table = np.zeros((3, 4), np.int64)
        n = 0
        for code in s.codes:
            d = s.context(a, code)
            ok = (d.eligible & d.trend.notna()).to_numpy(bool)
            t = d.trend[ok].to_numpy(int)
            f = d.flat[ok].to_numpy(int)
            h = d.held_flat[ok].to_numpy(int)
            if np.any((h == 1) & (f != 1)):
                raise ValueError("invalid flat flag")
            k = np.select([f < 0, f == 0, h == 1], [0, 1, 3], default=2)
            table += np.bincount(4 * (t + 1) + k, minlength=12).reshape(3, 4)
            n += len(d)
        assert n == s.summary["daily_rows"] and table.sum() == s.summary["counts"]["known"]
        return dict(
            rows=n,
            source=s.folder.name,
            parent=a.folder.name,
            trend=["down", "neutral", "up"],
            area=["unknown", "not_flat", "flat_without_stay", "held_flat"],
            table=table.tolist(),
        )


if __name__ == "__main__":
    result = cross()
    print(result)
    Path(__file__).resolve().with_suffix(".json").write_text(json.dumps(result, indent=1))
