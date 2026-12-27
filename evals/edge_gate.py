"""Paired offline detector evaluation. No promotion, deployment or training side effects."""

from dataclasses import asdict
from hashlib import sha256
from statistics import median

from edge.linear import LinearDetector, Model
from edge.sensing import Rules, ticks
from evals.edge_library import fingerprint
from evals.edge_shadow import dispatch
from evals.edge_timing import Label, score
from scripts.compare_edge import PIN, REFERENCE, encode

CANDIDATE = REFERENCE.with_name("logit-v2.json")
CANDIDATE_PIN = "9da2915072eb2b1f0f7dd6e42f97c85e9fd4ea385ab323563713e1bb2ddb4bac"
KINDS = ("header_repeated", "arrival_gap")
MODES = ("rules", "current", "candidate")
POLL = 100
RULE_MS = 400
MIN_DEVICES = 2


def replay(sample, review, detector):
    alerts = dispatch(detector, ticks(sample.frames, sample.odometry, 0, sample.length_ms, POLL))
    result = score(
        [Label(e.kind, e.start_ms, e.end_ms) for e in review.events],
        alerts,
        0,
        sample.length_ms,
        pre_ms=1000,
        post_ms=1000,
    )
    return {
        "delays_ms": [e.delay_ms for e in result.events],
        "false_alarms": [asdict(a) for a in result.false_alarms],
    }


def compare(candidate, baseline):
    worse = len(candidate["false_alarms"]) > len(baseline["false_alarms"])
    better = len(candidate["false_alarms"]) < len(baseline["false_alarms"])
    for new, old in zip(candidate["delays_ms"], baseline["delays_ms"], strict=True):
        if old is not None and (new is None or new > old + POLL):
            worse = True
        if new is not None and (old is None or new + POLL <= old):
            better = True
    return worse, better


def paired(sample, review, models):
    row = {
        "sample": fingerprint(sample),
        "recording": sample.recording,
        "archive": sample.archive,
        "device": sample.device,
        "origin": sample.origin,
        "case": sample.case,
        "revision": sample.revision,
        "length_ms": sample.length_ms,
        "limitations": list(sample.limitations),
        "review": fingerprint(review) if review else None,
        "verdict": review.verdict if review else "pending",
        "events": [],
        "scores": {},
        "flags": [],
    }
    if review:
        review.check(sample, review.previous)
    if not review or review.verdict == "uncertain" or sample.limitations:
        return row
    row["events"] = [e.model_dump() for e in review.events]
    detectors = {
        "rules": Rules(RULE_MS, RULE_MS),
        **{k: LinearDetector(v) for k, v in models.items()},
    }
    scores = row["scores"] = {name: replay(sample, review, d) for name, d in detectors.items()}
    flags = row["flags"]
    for name, result in scores.items():
        if None in result["delays_ms"]:
            flags.append(name + "_miss")
        if result["false_alarms"]:
            flags.append(name + "_false_alarm")
    for base in ("current", "rules"):
        worse, better = compare(scores["candidate"], scores[base])
        if worse:
            flags.append("regression_vs_" + base)
        if better and base == "current":
            flags.append("gain_vs_current")
    if any(scores[name] != scores["candidate"] for name in ("rules", "current")):
        flags.append("disagreement")
    return row


def summarize(rows):
    scored = [r for r in rows if r["scores"]]
    result = {}
    for name in MODES:
        by_kind = {}
        for kind in KINDS:
            delays = [
                d
                for r in scored
                for e, d in zip(r["events"], r["scores"][name]["delays_ms"], strict=True)
                if e["kind"] == kind
            ]
            hits = [d for d in delays if d is not None]
            by_kind[kind] = {
                "events": len(delays),
                "hits": len(hits),
                "median_ms": median(hits) if hits else None,
                "false_alarms": sum(
                    a["kind"] == kind for r in scored for a in r["scores"][name]["false_alarms"]
                ),
            }
        result[name] = by_kind
    return {"total": len(rows), "scored": len(scored), "detectors": result}


def gate(rows):
    reasons = []
    coverage = {}
    gain = False
    for r in rows:
        if any(flag.startswith("regression_vs_") for flag in r["flags"]):
            reasons.append("paired_regression")
        if r["origin"] != "field":
            continue
        if not r["scores"]:
            reasons.append("unresolved_field")
            continue
        seen = coverage.setdefault(r["device"], set())
        if r["verdict"] == "clean":
            seen.add("clean")
        seen.update(e["kind"] for e in r["events"])
        if "candidate_miss" in r["flags"] or "candidate_false_alarm" in r["flags"]:
            reasons.append("field_error")
        gain |= "gain_vs_current" in r["flags"]
    qualified = sorted(device for device, kinds in coverage.items() if kinds == {"clean", *KINDS})
    if len(qualified) < MIN_DEVICES:
        reasons.append("insufficient_field_devices")
    if not gain:
        reasons.append("no_field_gain")
    return {
        "status": "blocked" if reasons else "review_required",
        "reasons": sorted(set(reasons)),
        "qualified_devices": qualified,
        "minimum_devices": MIN_DEVICES,
        "tolerance_ms": POLL,
        "policy": "edge-admission/v1",
    }


def evaluate(pairs):
    models = {
        "current": Model.load(REFERENCE, PIN),
        "candidate": Model.load(CANDIDATE, CANDIDATE_PIN),
    }
    rows = []
    recordings = set()
    traces = set()
    for sample, review in pairs:
        if sample.recording in recordings or sample.trace in traces:
            raise ValueError("Duplicate recording or timing trace")
        recordings.add(sample.recording)
        traces.add(sample.trace)
        rows.append(paired(sample, review, models))
    if not rows:
        raise ValueError("No samples")
    rows.sort(key=lambda row: row["sample"])
    return {
        "schema_version": "edge-evaluation/v1",
        "gate": gate(rows),
        "poll_ms": POLL,
        "rules_ms": RULE_MS,
        "station_clock": "relative_mcap_log_ms",
        "simulation_clock": "relative_sim_ms",
        "training": "synthetic_only",
        "models": {k: {"version": m.version, "sha256": m.digest} for k, m in models.items()},
        "dataset_sha256": sha256(encode([[r["sample"], r["review"]] for r in rows])).hexdigest(),
        "groups": {
            g: summarize([r for r in rows if r["origin"] == g])
            for g in ("field", "lab", "simulation")
        },
        "rows": rows,
    }
