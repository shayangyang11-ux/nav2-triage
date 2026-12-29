"""Reconcile frozen input proposals with two compiled versions and matched controls."""

import gzip
import json
from collections import Counter

from .capture import CODE, VERSIONS, sha, sources
from .inputs import DOMAINS, ROOT, enhanced, validate, vectors

PIN = "4e13513ad10fa93648cc743a9a1996677093b8f6aab182b40525fd46eb29b7cb"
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


def compare(plans, folder=ROOT / "archive"):
    report, grids, pin = load(folder)
    if plans is not None and (
        plans.keys() != DOMAINS.keys()
        or any(p["status"] != "completed" or not p["usage"] for p in plans.values())
    ):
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
        rules = [evaluate(case, enhanced(case, i), grid) for i in range(SEEDS)]
        strategies = {"enhanced": rules[0]}
        if plans is not None:
            strategies["agent"] = evaluate(case, plans[case]["runs"], grid)
        coverage = {name: set(s["first"]) for name, s in strategies.items()}
        cases[case] = dict(
            tests={v: report["cases"][case][v]["tests"] for v in VERSIONS},
            total=len(grid),
            triggers=dict(counts),
            reference=evaluate(case, [list(row) for row in minimal.values()], grid)["trials"],
            strategies=strategies,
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
