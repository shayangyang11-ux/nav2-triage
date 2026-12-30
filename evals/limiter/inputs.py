"""Public experiment space. No knowledge of the patched implementations."""

from itertools import combinations, pairwise, product
from pathlib import Path
from random import Random

ROOT = Path(__file__).resolve().parent
BUDGET = 4
SPEED = tuple(range(-4, 5))
LIMIT = (1, 2, 3, 4)
OPTIONAL = (0, *LIMIT)
DOMAINS = {
    "axis": (SPEED, SPEED, LIMIT, LIMIT, OPTIONAL, OPTIONAL),
    "ramp": (SPEED, SPEED, SPEED, LIMIT),
}
TICKETS = {
    "axis": "After a tuning change, slowing a mobile base does not always respect the expected rate. Probe limit_first_derivative. Each row is [v0,target,neg_mag,pos_mag,min_pos_mag,max_neg_mag]. v0 is previous speed. The last four values are magnitudes for min_first_derivative_neg, max_first_derivative_pos, min_first_derivative_pos, max_first_derivative_neg respectively. Zero in either optional slot means omitted (NaN).",
    "ramp": "The velocity command sometimes keeps drifting past the requested speed. Probe limit_second_derivative. Each row is [v1,v0,target,jerk_magnitude]. v1 is older than v0. Jerk bounds are symmetric.",
}


def vectors(case):
    return product(*DOMAINS[case])


def validate(case, rows):
    if not isinstance(rows, list) or not 1 <= len(rows) <= BUDGET:
        raise ValueError("Invalid trial budget")
    for row in rows:
        if (
            not isinstance(row, list)
            or len(row) != len(DOMAINS[case])
            or any(
                type(v) is not int or v not in d for v, d in zip(row, DOMAINS[case], strict=True)
            )
        ):
            raise ValueError("Out-of-domain trial")
    if len(set(map(tuple, rows))) != len(rows):
        raise ValueError("Repeated trial")
    return rows


def features(case, row):
    # Generic input partitioning: pair coverage, boundary, sign, equality, trend.
    parts = list(row)
    velocity_count = 2 if case == "axis" else 3
    for v in row[:velocity_count]:
        parts.append((v > 0) - (v < 0))
    for a, b in pairwise(row[:velocity_count]):
        parts.append((b > a) - (b < a))
    if case == "axis":
        parts.extend([row[4] == 0, row[5] == 0, row[2] == row[3]])
    else:
        change = row[2] - 2 * row[1] + row[0]
        parts.append((change > 0) - (change < 0))
    return set(combinations(enumerate(parts), 2))


def enhanced(case, seed=0, *, budget=BUDGET):
    # Fixed deterministic pool. Never query the output oracle during selection.
    if budget not in (BUDGET, 2 * BUDGET):
        raise ValueError("Unsupported rule budget")
    rng = Random(seed)
    pool = {}
    while len(pool) < 128:
        row = tuple(rng.choice(d) for d in DOMAINS[case])
        pool[row] = features(case, row)
    chosen = []
    covered = set()
    for _ in range(budget):

        def priority(row, covered=covered):
            edges = sum(v in (d[0], 0, d[-1]) for v, d in zip(row, DOMAINS[case], strict=True))
            return len(pool[row] - covered), edges

        best = max(pool, key=priority)
        covered.update(pool.pop(best))
        chosen.append(list(best))
    return chosen
