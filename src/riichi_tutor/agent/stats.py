"""評測與自進化共用的統計工具。"""
from __future__ import annotations

import math
import random
import statistics


def paired_bootstrap(a, b, n: int = 4000, seed: int = 0) -> dict:
    """同一批案例在兩種條件下的差（a − b）的平均與 95% 信賴區間。"""
    rng = random.Random(seed)
    diffs = [x - y for x, y in zip(a, b)]
    size = len(diffs)
    means = sorted(sum(rng.choices(diffs, k=size)) / size for _ in range(n))
    return {"mean_diff": round(statistics.mean(diffs), 4),
            "ci95": [round(means[int(0.025 * n)], 4), round(means[int(0.975 * n) - 1], 4)]}


def wilson_lower(success: float, total: int, z: float = 1.96) -> float:
    """比例的 Wilson 信賴下界：樣本少時自動保守。"""
    if not total:
        return 0.0
    p = success / total
    centre = p + z * z / (2 * total)
    margin = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total))
    return (centre - margin) / (1 + z * z / total)


def wilson_upper(success: float, total: int, z: float = 1.96) -> float:
    return 1 - wilson_lower(total - success, total, z)
