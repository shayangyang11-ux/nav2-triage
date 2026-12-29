"""Offline K7 replay. Classify measured messages before comparing against arm labels."""

import argparse
import hashlib
import json
import re
from pathlib import Path

from .protocol import ARMS, CODE, FILES, REPEATS, REVISIONS, SOURCE, WINDOW_MS, digest, schedule

BASE = Path(__file__).resolve().parent
IMPLEMENTATIONS = {
    **{label: files[SOURCE] for label, files in FILES.items()},
    "grid_only": "9e6159f644bb7fcb205ae0e8e43836afd1ca44b8219cad9b1a640a3bb7d89304",
    "full_only": "412dbf5e23764a513e56c5e5185893da9ff87943dc2d41691077dedb094b89d3",
}
INITIAL = [
    ["grid", "map", 0, 0, 3, 2, [0, 100, 0, 0, 0, 0]],
    ["raw", "map", 0, 0, 3, 2, [0, 254, 0, 0, 0, 0]],
]
DELTA = [
    ["grid_update", "map", 2, 1, 1, 1, [99]],
    ["raw_update", "map", 2, 1, 1, 1, [253]],
]
REDUNDANT = [
    ["grid", "map", 0, 0, 3, 2, [0, 100, 0, 0, 0, 99]],
    ["raw", "map", 0, 0, 3, 2, [0, 254, 0, 0, 0, 253]],
]
RESIZE = [
    ["grid", "map", 0, 0, 4, 2, [0, 0, 0, 0, 0, 0, 0, 100]],
    ["raw", "map", 0, 0, 4, 2, [0, 0, 0, 0, 0, 0, 0, 254]],
]
EXPECTED = {
    "before": {"early": "ok", "late": "missing_both"},
    "after": {"early": "ok", "late": "ok"},
    "grid_only": {"early": "ok", "late": "missing_raw"},
    "full_only": {"early": "full_instead_of_delta", "late": "full_instead_of_delta"},
}


def same(a, b):
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def samples(events, late):
    order = (
        ["initial", "join", "delta", "resize"] if late else ["join", "initial", "delta", "resize"]
    )
    if not isinstance(events, list) or len(events) != len(order):
        return None
    result = []
    for phase, event in zip(order, events, strict=True):
        if not isinstance(event, dict):
            return None
        if phase == "join":
            if not same(event, {"join": [1] * 4}):
                return None
            continue
        count = 0 if late and phase == "initial" else 1
        ms = event.get("elapsed_ms")
        messages = event.get("samples")
        if (
            event.get("phase") != phase
            or not same(event.get("matches"), [[count] * 4] * 2)
            or type(ms) is not int
            or ms < WINDOW_MS
            or not isinstance(messages, list)
        ):
            return None
        result.append(sorted(messages, key=json.dumps))
    return result


def classify(row):
    if "error" in row or row.get("rmw") != "rmw_fastrtps_cpp":
        return "inconclusive"
    observations = samples(row.get("events"), row["mode"] == "late")
    if observations is None:
        return "inconclusive"
    initial, delta, resize = observations
    if not same(resize, RESIZE):
        return "recovery_failed"
    if same(initial, INITIAL) and same(delta, REDUNDANT):
        return "full_instead_of_delta"
    if not same(delta, DELTA):
        return "bad_delta"
    if not initial:
        return "missing_both"
    if same(initial, INITIAL[:1]):
        return "missing_raw"
    return "ok" if same(initial, INITIAL) else "bad_initial"


def evaluate(root: Path):
    capture = (root / "capture.json").read_bytes()
    meta = json.loads(capture)
    raw = (root / "trials.jsonl").read_bytes()
    expected = {
        "schema": "k7-capture/1",
        "revisions": REVISIONS,
        "sources": FILES,
        "runner": {name: digest(BASE / name) for name in CODE},
        "implementations": IMPLEMENTATIONS,
        "trials": hashlib.sha256(raw).hexdigest(),
    }
    for key, value in expected.items():
        if meta.get(key) != value:
            raise ValueError(f"Evidence mismatch: {key}")
    binaries = meta["binaries"]
    if (
        set(binaries) != set(ARMS)
        or len(set(binaries.values())) != len(ARMS)
        or any(not re.fullmatch("[0-9a-f]{64}", v) for v in binaries.values())
    ):
        raise ValueError("Missing or reused binary")
    rows = []
    trials = [json.loads(line) for line in raw.splitlines()]
    for spec, trial in zip(schedule(), trials, strict=True):
        if (
            not all(same(trial.get(k), v) for k, v in spec.items())
            or trial.get("binary") != binaries[spec["arm"]]
        ):
            raise ValueError(f"Wrong trial identity: {spec}")
        outcome = classify(trial)
        expected_outcome = EXPECTED[spec["arm"]][spec["mode"]]
        rows.append(
            dict(
                spec,
                outcome=outcome,
                expected=expected_outcome,
                matched=outcome == expected_outcome,
            )
        )
    return {
        "schema": "k7-review/1",
        "capture": hashlib.sha256(capture).hexdigest(),
        "passed": all(row["matched"] for row in rows),
        "inconclusive": sum(row["outcome"] == "inconclusive" for row in rows),
        "accepted_repairs": [
            a for a in ARMS if all(row["outcome"] == "ok" for row in rows if row["arm"] == a)
        ],
        "matched_pairs": {
            a: sum(
                all(row["matched"] for row in rows if row["arm"] == a and row["repeat"] == i)
                for i in range(REPEATS)
            )
            for a in ARMS
        },
        "trials": rows,
    }, trials


def run(root: Path, verify: bool, html: Path | None = None):
    review, trials = evaluate(root)
    data = (json.dumps(review, indent=2) + "\n").encode()
    target = root / "review.json"
    if verify:
        if target.read_bytes() != data:
            raise ValueError("Review differs from replay")
    else:
        with target.open("xb") as out:
            out.write(data)
    if html:
        from .view import render

        page = render(review, trials)
        with html.open("x", encoding="utf-8") as out:
            out.write(page)
    print(json.dumps({k: v for k, v in review.items() if k != "trials"}, indent=2))
    return review["passed"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--html", type=Path, help="Export a standalone review to a new file")
    args = parser.parse_args()
    raise SystemExit(0 if run(args.root, args.verify, args.html) else 1)
