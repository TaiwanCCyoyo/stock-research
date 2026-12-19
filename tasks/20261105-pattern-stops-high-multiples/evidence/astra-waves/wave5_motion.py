"""One-step-deleted directional movement. No market access and no calendar cutoff assumption."""

import math
from collections.abc import Sequence

import numpy as np
from numpy.typing import NDArray


def deleted(steps: NDArray[np.float64]) -> float:
    # steps already oriented towards destination. Keep the residual sign.
    if len(steps) < 3:
        return 0.0
    biggest = int(np.argmax(steps))
    remaining = np.concatenate((steps[:biggest], steps[biggest + 1 :]))
    square = float(remaining @ remaining)
    return float(remaining.sum()) / math.sqrt(square) if square else 0.0


def motion(c: NDArray[np.float64], nodes: Sequence[int | np.int64]) -> tuple[float, ...]:
    if len(nodes) != 4 or nodes[0] < 0 or nodes[-1] >= len(c) or any(i >= j for i, j in zip(nodes, nodes[1:])):
        raise ValueError("four ordered indices required")
    values = []
    for i, j in zip(nodes, nodes[1:]):
        arc = c[i : j + 1]
        if not np.isfinite(arc).all():
            raise ValueError("missing path")
        steps = np.diff(arc) * np.sign(arc[-1] - arc[0])
        values.append(deleted(steps))
    return tuple(values)


def passed(values: Sequence[float]) -> bool:
    return min(values) > 1 + 1e-9
