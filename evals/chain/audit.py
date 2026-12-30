"""Post-run grading only. Scenario labels never enter the read registry."""

import json
from copy import deepcopy

from .capture import CODE, ROOT, sha
from .fixture import CHANGES, REPEATS, deployment
from .inquiry import GAPS, TOOLS, Rules, investigate

ARCHIVE = ROOT / "observed.json"
PIN = "3a42f30843c4e926518209feece6acb29a93334917e52ad49b2116f2ca679a53"
# Independent labels set from the injected changes, not from a policy's prediction.
EXPECTED = {
    "a": ("delivered", {"traffic"}),
    "b": ("input_topic", {"traffic", "controller", "smoother"}),
    "c": ("output_type", {"traffic", "driver", "smoother"}),
    "d": ("inactive", {"traffic", "controller", "smoother", "supervisor"}),
    "e": ("output_topic", {"traffic", "smoother", "driver"}),
    "f": ("input_type", {"traffic", "controller", "smoother"}),
    "g": ("silent", {"traffic", "controller"}),
    "missing": ("unresolved", {"traffic", "driver"}),
    "mixed": ("conflict", {"traffic", "driver"}),
}


def load(path=ARCHIVE):
    if path.is_symlink() or path.stat().st_size > 131072:
        raise ValueError("Invalid capture")
    if path.resolve() == ARCHIVE.resolve() and sha(path) != PIN:
        raise ValueError("Changed benchmark")
    data = json.loads(path.read_bytes())
    if data["runner"] != {name: sha(ROOT / name) for name in CODE}:
        raise ValueError("Capture code changed")
    traces = data["traces"]
    if set(traces) != {f"{arm}{rep}" for arm in CHANGES for rep in range(REPEATS)}:
        raise ValueError("Missing or unexpected arm")
    for name, s in traces.items():
        arm = name[0]
        cfg = deployment(arm)
        c, m, d = cfg["controller"], cfg["smoother"], cfg["driver"]
        graph = {
            "controller": [c["output"], c["type"]],
            "driver": [d["input"], d["type"]],
            "input": [m["input"], m["type"]],
            "output": [m["output"], m["type"]],
        }
        if s["files"] != cfg or s["graph"] != graph:
            raise ValueError("Deployment and graph disagree")
        expected_state = "inactive" if arm == "d" else "active"
        matches = [int(arm not in "bf"), int(arm not in "ce")]
        if s["state"] != expected_state or s["matched"] != matches:
            raise ValueError("Unstable endpoints or lifecycle")
        counts = s["traffic"]
        if set(counts) != {"sent", "filtered", "received"} or any(
            type(n) is not int or not 0 <= n <= 100 for n in counts.values()
        ):
            raise ValueError("Invalid counts")
        if (
            counts["sent"] != (0 if arm == "g" else 10)
            or bool(counts["filtered"]) != (arm in "ace")
            or bool(counts["received"]) != (arm == "a")
        ):
            raise ValueError("Intervention did not reproduce")
    return data


def situations(data):
    traces = data["traces"]
    for key, s in sorted(traces.items()):
        yield key, key[0], s
    missing = deepcopy(traces["e0"])
    del missing["files"]["driver"]
    yield "missing", "missing", missing
    mixed = deepcopy(traces["c0"])
    mixed["files"]["driver"] = deepcopy(traces["a0"]["files"]["driver"])
    yield "mixed", "mixed", mixed


def grade(result, arm):
    expected, required = EXPECTED[arm]
    enough = required <= set(result["references"])
    passed = result["status"] == "completed" and result["claim"] == expected and enough
    return dict(
        **result,
        passed=passed,
        under_evidenced=not enough,
        overclaim=not passed and result["claim"] not in GAPS | {None},
        extra_reads=len(set(result["order"]) - required),
    )


def evaluate(data, factory):
    rows = {key: grade(investigate(s, factory()), arm) for key, arm, s in situations(data)}
    main = [r for k, r in rows.items() if k not in ("missing", "mixed")]
    return dict(
        lab_passed=sum(r["passed"] for r in main),
        lab_reads=sum(len(r["order"]) for r in main),
        lab_extra=sum(r["extra_reads"] for r in main),
        handoff_passed=sum(rows[k]["passed"] for k in ("missing", "mixed")),
        overclaims=sum(r["overclaim"] for r in rows.values()),
        failed_runs=sum(r["status"] != "completed" for r in rows.values()),
        rows=rows,
    )


def benchmark(path=ARCHIVE):
    data = load(path)
    return dict(
        capture=sha(path),
        packages=data["packages"],
        binary=data["binary"],
        policies={
            "fixed": evaluate(data, lambda: Rules(fixed=True)),
            "adaptive": evaluate(data, Rules),
        },
        tools=TOOLS,
    )
