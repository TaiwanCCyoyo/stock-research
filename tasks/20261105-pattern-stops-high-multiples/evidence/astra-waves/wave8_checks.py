"""Run the V8 synthetic checks and comparisons without inputs or generated files."""

import argparse
import json
import sys
from itertools import islice
from pathlib import Path
from typing import cast

import numpy as np

# Allow a clean checkout and isolated Python without relying on PYTHONPATH.
sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from wave6_scales import Turn
from wave8 import Job, gates, supplement, synthetic
from wave8_blind import cases, check_generator
from wave8_eval import Report, align, evaluate
from wave8_second import cases as second


def checks():
    count = 0
    for gen in (cases, second):
        for case in islice(gen(), 0, None, 17):
            b = case["b"]
            job, _ = synthetic(b)
            _, f, s = gates(job)
            for end in (268, 365, 461, len(b[0]) - 3):
                small, _ = synthetic(b[:, :end])
                _, u, v = gates(small)
                np.testing.assert_equal(f[:, :end], u)
                np.testing.assert_equal(s[:, :end], v)
                np.testing.assert_equal(supplement(job, f)[:, :end], supplement(small, u))
                count += 1
            reflected: Job = (job[0], 10000 - job[1], job[2], job[3], 10000 - job[4], -job[5], -job[6], job[7], 10000 - job[8])
            for expected, got in zip((f, s), gates(reflected)[1:]):
                got[0] *= -1
                np.testing.assert_allclose(got, expected, atol=1e-7)
                assert not np.any((expected[9] == 1) & (expected[8] < 2))
            gap = cast(Job, (job[0], *(x.copy() for x in job[1:])))
            gap[3][400:408] = False
            for z, cut in zip(gates(gap)[1:], gates(cast(Job, (job[0], *(x[408:] for x in job[1:]))))[1:]):
                assert np.isnan(z[:, 405:414]).all()
                cut[1] += 408
                np.testing.assert_equal(z[:, 408:], cut)
    return count


def check_scores(result: dict[str, Report]):
    assert result["8A"]["main"]["methods"]["strict"]["tp"] == 226
    assert result["8B"]["new"]["methods"]["b"]["tp"] == 185
    expected = {
        "first": ((408, 1056), [(343, 1341, 15), (339, 733, 15), (338, 532, 24)], [[244, 223, 139], [407, 296, 145]]),
        "second": ((480, 1372), [(351, 1390, 18), (335, 645, 20), (333, 422, 31)], [[232, 183, 62], [410, 266, 100]]),
    }
    for name, (totals, counts, at20) in expected.items():
        c = result["8C"][name]
        d = result["8D"][name]
        assert (c["groups"], c["cases"], c["major"], c["minor"]) == (48, 192, *totals)
        for k, key in enumerate(("six", "joint", "four")):
            m = c["methods"][key]
            assert (m["tp"], m["fp"], m["lag"]) == counts[k]
            assert m["tp"] + m["fn"] == c["major"]
            for j, total in enumerate(totals):
                for i, grid in enumerate(d["raw"]):
                    valid, excluded, *hits = grid[j]
                    assert valid + excluded == total
                    if not excluded:
                        assert hits[k] == m["hits"][j][i]
                assert d["raw"][1][j][2:] == at20[j]
        diff = np.array(at20[0]) / totals[0] - np.array(at20[1]) / totals[1]
        np.testing.assert_allclose(d["separation"][1], [*diff, diff[1] - diff[0], diff[1] - diff[2]])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="Print all four comparisons as JSON.")
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError("Enable Python assertions for synthetic checks")
    check_generator()
    # A signal before the latent date cannot count, even if its center is close.
    assert not align([(20, 1)], [Turn(18, 19, 1, 2.0)], 5)
    assert len(align([(20, 1), (23, 1)], [Turn(21, 25, 1, 2.0)], 5)) == 1
    assert checks() == 96
    result = evaluate()
    check_scores(result)
    if args.json:
        print(json.dumps(result, allow_nan=False))
        return
    print("PASS 96 prefixes, reflection, gap resets, matching, V6 timing and V8 counts")
    for phase, suite, method in (("8A", "main", "strict"), ("8B", "new", "b")):
        scores = result[phase][suite]["methods"]
        print(phase, method, "F1 vs two units", round(scores[method]["f1"], 3), round(scores["six"]["f1"], 3))
    for name, c in result["8C"].items():
        print("8C", name, "method TP FP FN F1 median_lag")
        for key in ("six", "joint", "four"):
            m = c["methods"][key]
            print(key, m["tp"], m["fp"], m["fn"], round(m["f1"], 3), m["lag"])
        d = result["8D"][name]
        print("8D day 20 separation (pp): two, joint, four, joint-two, joint-four")
        print(np.round(np.array(d["separation"][1]) * 100, 2))
        print("joint-two 95% interval (pp)", np.round(np.array(d["ci"])[:, 1, 3] * 100, 2))


if __name__ == "__main__":
    main()
