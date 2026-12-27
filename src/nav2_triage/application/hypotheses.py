"""Reduce any committed prefix to the same candidate set used at publication."""

from typing import Literal

from nav2_triage.diagnostics.followup import Signal
from nav2_triage.domain.evidence import Digest
from nav2_triage.domain.incident import Contract
from nav2_triage.harness.protocol import Receipt


class Hypothesis(Contract):
    name: Literal["scan_timeout", "scan_delivery", "tf_lookup"]
    status: Literal["supported", "counterevidence", "lead", "unresolved"]
    signal: (
        Signal
        | Literal[
            "fresh",
            "stale",
            "missing",
            "disabled",
            "uncertain",
            "not_checked",
            "log_unavailable",
            "tf_covered",
            "tf_unresolved",
        ]
    )
    evidence_ids: tuple[Digest, ...]
    next_check: Literal[
        "verify_source_settings", "capture_scan_delivery", "replay_tf", "capture_tf"
    ]


def reduce_hypotheses(receipts: dict[str, Receipt], log_available: bool) -> tuple[Hypothesis, ...]:
    """Same reducer for the live receipt prefix and independently verified final report."""
    obs = receipts["inspect_observation"].result
    state = obs.get("scan")
    timeout = Hypothesis(
        name="scan_timeout",
        status="supported"
        if state == "stale"
        else "counterevidence"
        if state == "fresh"
        else "unresolved",
        signal="frame_unverified"
        if "scan_frame_mismatch" in obs.quality_flags
        else state
        if state in ("stale", "fresh", "missing", "disabled")
        else "uncertain",
        evidence_ids=obs.evidence_ids,
        next_check="verify_source_settings",
    )
    history = receipts.get("inspect_scan_history")
    tf = receipts.get("inspect_tf_log")
    delivery = Hypothesis(
        name="scan_delivery",
        status="unresolved",
        signal="not_checked",
        evidence_ids=(),
        next_check="capture_scan_delivery",
    )
    transform = Hypothesis(
        name="tf_lookup",
        status="unresolved",
        signal="not_checked" if log_available else "log_unavailable",
        evidence_ids=(),
        next_check="capture_tf",
    )
    if history:
        signal = history.result.get("finding")
        if signal not in (
            "first_after_event",
            "repeated_stamp",
            "advancing_stamp",
            "history_unclear",
        ):
            raise ValueError("Invalid history finding")
        delivery = Hypothesis(
            name="scan_delivery",
            status="lead" if signal in ("first_after_event", "repeated_stamp") else "unresolved",
            signal=signal,
            evidence_ids=history.result.evidence_ids,
            next_check="capture_scan_delivery",
        )
    if chain := receipts.get("inspect_tf_chain"):
        covered = chain.result.get("tf_result") == "available"
        transform = Hypothesis(
            name="tf_lookup",
            status="counterevidence" if covered else "unresolved",
            signal="tf_covered" if covered else "tf_unresolved",
            evidence_ids=chain.result.evidence_ids,
            next_check="replay_tf" if covered else "capture_tf",
        )
    if tf:
        signal = tf.result.get("finding")
        if signal not in ("tf_error_nearby", "no_matching_log", "frame_unverified"):
            raise ValueError("Invalid transform finding")
        transform = Hypothesis(
            name="tf_lookup",
            status="lead" if signal == "tf_error_nearby" else "unresolved",
            signal=signal,
            evidence_ids=tf.result.evidence_ids,
            next_check="replay_tf" if signal == "tf_error_nearby" else "capture_tf",
        )
    return timeout, delivery, transform
