"""Active discrimination of timestamp behaviours on independent, reset input sequences."""

from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence

type Matrix = Mapping[str, tuple[int, ...]]
type Candidates = tuple[int, ...]
NAMES = (
    "preserve",
    "first_frame",
    "previous_frame",
    "arrival",
    "advance_100ms",
    "floor_100ms",
    "arrival_on_repeat",
)
QUANTUM = 100_000_000


def predictions(frames: Sequence[tuple[int, int]]) -> tuple[int, ...]:
    """Each input is (arrival_ns, acquisition_ns). Compare the final publication only."""
    arrival, last = frames[-1]
    first = frames[0][1]
    previous = frames[-2][1] if len(frames) > 1 else first
    adjusted = first
    for _, stamp in frames[1:]:
        adjusted = stamp if stamp > adjusted else adjusted + QUANTUM
    return (
        last,
        first,
        previous,
        arrival,
        adjusted,
        last // QUANTUM * QUANTUM,
        arrival if len(frames) > 1 and last <= previous else last,
    )


def remaining(matrix: Matrix, seen: Mapping[str, int]) -> Candidates:
    return tuple(
        i for i in range(len(NAMES)) if all(matrix[k][i] == value for k, value in seen.items())
    )


def conclusion(candidates: Candidates) -> str:
    if not candidates:
        return "conflict"
    if len(candidates) > 1:
        return "ambiguous"
    return NAMES[next(iter(candidates))]


def greedy(matrix: Matrix, options: tuple[str, ...], active: Candidates) -> str:
    """Strong myopic rule: minimize expected survivors with uniform hypothesis weights."""

    def score(key: str) -> tuple[int, int, str]:
        counts = Counter(matrix[key][i] for i in active)
        return sum(n * n for n in counts.values()), max(counts.values()), key

    return min(options, key=score)


def lookahead(matrix: Matrix, options: tuple[str, ...], active: Candidates) -> str:
    """Optimize a two-level decision tree, including different second choices per outcome."""

    def score(key: str) -> tuple[int, int, int, int, str]:
        groups: dict[int, list[int]] = defaultdict(list)
        for i in active:
            groups[matrix[key][i]].append(i)
        others = tuple(k for k in options if k != key)
        leaves: list[int] = []
        reread = 0
        for group in groups.values():
            if len(group) == 1 or not others:
                leaves.append(len(group))
                continue
            splits = [list(Counter(matrix[k][i] for i in group).values()) for k in others]
            best = min(splits, key=lambda sizes: (sum(n * n for n in sizes), max(sizes)))
            if len(best) > 1:
                reread += len(group)
            leaves.extend(best)
        return (
            sum(n * n for n in leaves),
            max(leaves),
            reread,
            sum(len(group) ** 2 for group in groups.values()),
            key,
        )

    return min(options, key=score)


def choose(matrix: Matrix, seen: Mapping[str, int], *, forward: bool) -> str:
    active = remaining(matrix, seen)
    if len(active) <= 1 or len(seen) >= 2:
        return conclusion(active)
    informative = tuple(
        k for k, row in matrix.items() if k not in seen and len({row[i] for i in active}) > 1
    )
    if not informative:
        return "ambiguous"
    return (lookahead if forward and not seen else greedy)(matrix, informative, active)
