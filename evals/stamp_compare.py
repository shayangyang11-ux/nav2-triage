"""Separate evidence selection, accepted decisions and reserved-control checks."""

from dataclasses import replace
from itertools import combinations, permutations

from evals.stamp_inquiry import Selector, run, summary
from nav2_triage.diagnostics.stamp_hypotheses import NAMES, choose, greedy, predictions, remaining


def next_check(panel, row):
    """Use only the visible prefix. Never use the withheld answer to pick a rescue test."""
    if row["refuted_by"] or row["assessment"] == "conflict":
        return dict(kind="audit_alignment")
    seen = {s["probe"]: int(s["published_ns"]) for s in row["history"]}
    table = panel.table
    active = remaining(table, seen)
    if not active:
        return dict(kind="audit_alignment")
    if len(active) == 1:
        return dict(kind="none" if row["verified_unique"] else "review_submission")
    options = tuple(k for k in table if k not in seen and len({table[k][i] for i in active}) > 1)
    frames = None
    kind = "archive"
    if not options:
        # Optional inputs for a separate isolated reproduction, never executed here.
        kind = "new_replay"
        sequences = {
            "fresh": ((1010, 1000), (1290, 1234), (1540, 1513)),
            "repeat": ((1010, 1000), (1290, 1234), (1540, 1234)),
        }
        table = {
            k: predictions([(a * 1000000, s * 1000000) for a, s in seq])
            for k, seq in sequences.items()
        }
        options = tuple(table)
    key = greedy(table, options, active)
    if kind == "new_replay":
        frames = sequences[key]
    return dict(
        kind=kind,
        probe=key,
        inputs_ms=frames,
        predictions_ns={NAMES[i]: str(table[key][i]) for i in active},
    )


def describe(panel):
    return dict(
        label=panel.label,
        binding=panel.binding,
        identity=panel.identity,
        source_count=len(panel.probes) + len(panel.controls),
        predictions_ns={k: [str(v) for v in row] for k, row in panel.table.items()},
        evidence=[
            dict(
                sha256=p.evidence_sha256,
                published_ns=p.published_ns,
                frames=p.frames,
                control=i >= len(panel.probes),
            )
            for i, p in enumerate(panel.probes + panel.controls)
        ],
    )


def order_check(panel):
    """Enumerate all 24 assignments of opaque probe IDs, without running another provider."""
    if len(panel.probes) != 4:
        raise ValueError("Only four-probe masks support order sweeps")
    trials = list(permutations(panel.probes))
    results = {}
    for key in ("greedy", "lookahead"):
        resolved = 0
        for order in trials:
            table = {f"p{i}": p.predict() for i, p in enumerate(order)}
            seen = {}
            while (item := choose(table, seen, forward=key == "lookahead")) in table:
                seen[item] = int(order[int(item[1:])].published_ns)
            if item in NAMES and all(
                p.predict()[NAMES.index(item)] == int(p.published_ns)
                for p in panel.probes + panel.controls
            ):
                resolved += 1
        results[key] = resolved
    return results


def evaluate(panels, live=None, *, stress=False):
    policies = {}
    for key in ("greedy", "lookahead"):
        rows = [run(p, Selector(p.table, key == "lookahead")) for p in panels]
        if any(r["status"] != "completed" for r in rows):
            raise ValueError("Incomplete local strategy")
        policies[key] = dict(rows=rows, summary=summary(rows))
    if live is not None:
        policies["deepseek"] = dict(rows=live, summary=summary(live))
    for strategy in policies.values():
        for panel, row in zip(panels, strategy["rows"], strict=False):
            row["followup"] = next_check(panel, row)
    masks = []
    if stress:
        for n, panel in enumerate(panels):
            for hidden in combinations(range(len(panel.probes)), 2):
                reduced = replace(
                    panel,
                    probes=tuple(p for i, p in enumerate(panel.probes) if i not in hidden),
                    controls=panel.controls + tuple(panel.probes[i] for i in hidden),
                )
                result = {}
                keys = [f"p{i}" for i in range(len(panel.probes)) if i not in hidden]
                sweep = order_check(reduced)
                for key in ("greedy", "lookahead"):
                    r = run(reduced, Selector(reduced.table, key == "lookahead"))
                    if r["status"] != "completed":
                        raise ValueError("Incomplete stress test")
                    result[key] = dict(
                        assessment=r["assessment"],
                        unique=r["verified_unique"],
                        inspections=len(r["history"]),
                        order_matches=sweep[key],
                        probes=[keys[int(h["probe"][1:])] for h in r["history"]],
                        remaining=r["history"][-1]["remaining"] if r["history"] else list(NAMES),
                    )
                masks.append(dict(panel=n, hidden=hidden, **result))
    return dict(
        schema_version="stamp-comparison/v1",
        scope="archived_demo" if stress else "operator_declared",
        hypotheses=NAMES,
        panels=[describe(p) for p in panels],
        policies=policies,
        masks=masks,
        deployment_authorized=False,
    )
