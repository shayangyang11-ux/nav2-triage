"""Expose counts from the original publisher only, limited to attempted stimuli."""

import json
from hashlib import sha256

from evals.p3.program import CHANNELS, ROOT, compile_plan

SEED_SHA = "56865cf229a364770a3f0633ac15999726279f6242278a85aba6a77260d04789"
TRACE_SHA = "ce29ef6ade34e01fc9dde01ad53c9bdb4ad608f14fab3753b5e3d68055e55d3c"
PHASES = ("initial", "delta", "resize")
POLICIES = ("general", "investigator")


def pinned(name, sha):
    data = (ROOT / name).read_bytes()
    if sha256(data).hexdigest() != sha:
        raise ValueError("Unrecognized K7 evidence")
    return data


def seeds():
    frozen = json.loads(pinned("frozen/plans.json", SEED_SHA))
    return {k: frozen[k]["runs"] for k in POLICIES}


def old_counts():
    rows = pinned("k7/trials.jsonl", TRACE_SHA).splitlines()
    by_mode = {"early": [], "late": []}
    for line in rows:
        row = json.loads(line)
        if row["arm"] != "before":
            continue
        if "error" in row or row["repeat"] != len(by_mode[row["mode"]]):
            raise ValueError("Incomplete publisher trace")
        counts = {}
        for event in row["events"]:
            if "phase" in event:
                counts[event["phase"]] = [
                    sum(msg[0] == c for msg in event["samples"]) for c in CHANNELS
                ]
        if tuple(counts) != PHASES:
            raise ValueError("Wrong observation windows")
        by_mode[row["mode"]].append(counts)
    if any(len(rows) != 5 or any(r != rows[0] for r in rows) for rows in by_mode.values()):
        raise ValueError("Only unanimous five-run counts can be summarized")
    return {key: rows[0] for key, rows in by_mode.items()}


def observe(runs, counts):
    observed = []
    for ops, program in zip(runs, compile_plan(runs), strict=True):
        limit = 3 if "resize" in ops else 2 if "edit" in ops else 1
        observed.append({p: counts[program.mode][p] for p in PHASES[:limit]})
    return observed


def identifiers(runs):
    return {
        f"r{i}.{check.phase}.{'expect' if check.present else 'absent'}_{check.channel}": (
            program.mode,
            check,
        )
        for i, program in enumerate(compile_plan(runs), 1)
        for check in program.checks
    }
