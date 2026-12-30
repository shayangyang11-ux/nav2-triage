"""Reconcile frozen input proposals with two compiled versions and matched controls."""

import gzip
import json
from collections import Counter

from .capture import CODE, VERSIONS, sha, sources
from .inputs import BUDGET, DOMAINS, ROOT, enhanced, validate, vectors

PIN = "a0cd41861fa308300b6b42a45a5cca96ffe245fa63f867538cba0448c1011b9e"
SEEDS = 128


def load(folder):
    raw = (folder / "capture.json").read_bytes()
    if folder.resolve() == (ROOT / "archive").resolve() and sha(raw) != PIN:
        raise ValueError("Bundled capture changed")
    report = json.loads(raw)
    if report["sources"] != sources() or report["runner"] != {
        k: sha((ROOT / k).read_bytes()) for k in CODE
    }:
        raise ValueError("Source mismatch")
    baseline = (ROOT / "archive/capture.json").read_bytes()
    if sha(baseline) != PIN:
        raise ValueError("Invalid reference")
    expected = json.loads(baseline)["cases"]
    measurements = {}
    for case in DOMAINS:
        versions = []
        for version in VERSIONS:
            rec = report["cases"][case][version]
            reference = expected[case][version]
            if rec["tests"] != reference["tests"] or rec["values"] != reference["values"]:
                raise ValueError("Non-equivalent capture")
            with gzip.open(folder / f"{case}-{version}.gz") as stream:
                data = stream.read(1024 * 1024)
            if sha(data) != rec["values"]:
                raise ValueError("Invalid measurements")
            versions.append([tuple(map(float, line.split())) for line in data.splitlines()])
        measurements[case] = {
            row: (old, new) for row, old, new in zip(vectors(case), *versions, strict=True)
        }
    return report, measurements, sha(raw)


def trigger(case, row, sample):
    (old, reference), (new, control) = sample
    if case == "axis":
        prev, target, _, _, forward, reverse = row
        if (
            prev < 0
            and target > prev
            and not reverse
            and old != reference
            and new == control == reference
        ):
            return "explicit" if forward else "inherited"
    else:
        _, prev, target, _ = row
        lo, hi = sorted((prev, target))
        if all(lo <= v <= hi for v in (new, reference, control)):
            if target == prev and old != target:
                return "hold"
            if (old - target) * (target - prev) > 0:
                return "cross"
    return None


def evaluate(case, rows, grid):
    results = []
    first = {}
    for n, row in enumerate(validate(case, rows), 1):
        sample = grid[tuple(row)]
        category = trigger(case, row, sample)
        if category:
            first.setdefault(category, n)
        results.append(dict(row=row, condition=category, before=sample[0], after=sample[1]))
    return dict(first=first, trials=results)


def paired_rules(case, grid, agent):
    """Hold the first four trials fixed. Spend four more on rules or a frozen proposal."""
    rules = []
    outcomes = Counter()
    expanded = []
    for seed in range(SEEDS):
        rows = enhanced(case, seed, budget=2 * BUDGET)
        base = evaluate(case, rows[:BUDGET], grid)
        more = evaluate(case, rows[BUDGET:], grid)
        rules.append(base)
        eight = set(base["first"]) | set(more["first"])
        expanded.append(eight)
        if agent is not None:
            mixed = set(base["first"]) | set(agent["first"])
            # Incomparable sets are not ties, even when the counts match.
            if mixed == eight:
                outcomes["same"] += 1
            elif mixed > eight:
                outcomes["gain"] += 1
            elif mixed < eight:
                outcomes["loss"] += 1
            else:
                outcomes["tradeoff"] += 1
        if seed == 0:
            continuation = more["trials"]
    union = None if agent is None else sorted(set(rules[0]["first"]) | set(agent["first"]))
    return rules, dict(
        continuation=continuation,
        rules_only=sorted(expanded[0]),
        hybrid=union,
        rules_any=sum(bool(hits) for hits in expanded),
        outcomes={k: outcomes[k] for k in ("gain", "same", "loss", "tradeoff")}
        if agent is not None
        else None,
    )


def proposal(case, plan, grid):
    if not plan["usage"]:
        raise ValueError("Unmetered proposal")
    if plan["status"] == "completed":
        return evaluate(case, plan["runs"], grid)
    if (
        plan["status"] == "failed"
        and plan["reason"] in ("step_limit", "correction_limit")
        and plan["runs"] is None
    ):
        # Count zero extra coverage for the delivered workflow, without inventing trials.
        return dict(first={}, trials=[], unavailable=plan["reason"])
    raise ValueError("Unverified campaign failure")


def compare(plans, folder=ROOT / "archive"):
    report, grids, pin = load(folder)
    if plans is not None and plans.keys() != DOMAINS.keys():
        raise ValueError("Incomplete campaign")
    cases = {}
    for case, grid in grids.items():
        counts = Counter()
        minimal = {}
        for row, sample in grid.items():
            key = trigger(case, row, sample)
            if key:
                counts[key] += 1
                if key not in minimal or sum(map(abs, row)) < sum(map(abs, minimal[key])):
                    minimal[key] = row
        agent = proposal(case, plans[case], grid) if plans is not None else None
        rules, paired = paired_rules(case, grid, agent)
        strategies = {"enhanced": rules[0]}
        if agent is not None:
            strategies["agent"] = agent
        coverage = {name: set(s["first"]) for name, s in strategies.items()}
        cases[case] = dict(
            tests={v: report["cases"][case][v]["tests"] for v in VERSIONS},
            total=len(grid),
            triggers=dict(counts),
            reference=evaluate(case, [list(row) for row in minimal.values()], grid)["trials"],
            strategies=strategies,
            paired=paired,
            rule_seeds=dict(
                total=SEEDS,
                any=sum(bool(r["first"]) for r in rules),
                **{key: sum(key in r["first"] for r in rules) for key in counts},
            ),
            exclusive={
                k: sorted(cov - coverage["agent" if k == "enhanced" else "enhanced"])
                for k, cov in coverage.items()
            }
            if plans is not None
            else None,
        )
    return dict(
        capture=pin,
        compiler=report["compiler"],
        sources=report["sources"],
        cases=cases,
        plans=plans,
    )
