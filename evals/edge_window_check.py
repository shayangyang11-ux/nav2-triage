"""Project NT-013's first-trigger window onto independent timing challenges."""

import json

from edge.collector_guard import read
from edge.sensing import Rules
from evals.edge_shadow import dispatch
from nav2_triage.domain.retention import WindowConfig


def policy(path):
    config = WindowConfig.model_validate_json(json.dumps(read(path)))
    if config.repeat_role != "observation":
        raise ValueError("Expected an observation-triggered capture window")
    return config


def project(case, config):
    stream = case.stream()
    alerts = dispatch(Rules(config.repeat_ms, config.silence_ms), stream)
    first = alerts[0] if alerts else None
    result = {"trigger_ms": first.at_ms if first else None, "bounds_ms": None, "issues": []}
    if first:
        left = max(0, first.at_ms - config.pre_ms)
        right = min(case.length_ms, first.at_ms + config.post_ms)
        result["bounds_ms"] = [left, right]
    if not case.kind:
        if first:
            result["issues"].append("healthy_trigger")
        return result
    if not first:
        result["issues"].append("no_trigger")
        return result
    if first.kind != case.kind or not case.start_ms <= first.at_ms < case.end_ms:
        result["issues"].append("outside_event")
    scans = [tick.at_ms for tick in stream if tick.stamp_ms is not None]
    before = max(t for t in scans if t < case.start_ms)
    after = min(t for t in scans if t >= case.end_ms)
    result.update(before_ms=before, recovery_ms=after)
    if not left <= before < right:
        result["issues"].append("missed_prior")
    if not left <= after < right:
        result["issues"].append("missed_recovery")
    return result
