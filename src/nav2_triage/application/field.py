"""Compare a sealed diagnosis to independent motion notes after investigation."""

from typing import Literal

from nav2_triage.domain.cases import CaptureOrigin
from nav2_triage.domain.evidence import Preflight
from nav2_triage.domain.field import FieldCheck
from nav2_triage.domain.incident import Role
from nav2_triage.domain.verdict import Diagnosis


def check_field(
    capture: CaptureOrigin | None, snapshot: Preflight, diagnosis: Diagnosis | None
) -> FieldCheck | None:
    if not capture or not (ctx := capture.field_context):
        return None
    deployment = snapshot.deployment
    header = any(
        b.role == Role.OBSERVATION and b.clock.header_on_log_clock for b in snapshot.bindings
    )
    if (
        ctx.window != snapshot.window
        or int(snapshot.history_start_ns) != int(ctx.window.start_ns) - int(ctx.history_ns)
        or not deployment
        or ctx.goal_id != deployment.goal_id
        or ctx.software_version != deployment.software_version
        or ctx.investigation != deployment.investigation
        or ctx.source_timeout_ns != deployment.source_timeout_ns
        or ctx.observation_header_on_log_clock != header
    ):
        raise ValueError("Incident context differs from the investigation input")
    if not diagnosis:
        return None
    cautions: list[str] = []
    if capture.mode == "offline_replay":
        cautions.append("offline_replay")
    if ctx.reference and ctx.reference.source == "synthetic":
        cautions.append("synthetic_reference")
    if capture.findings:
        cautions.append("quality_findings")
    if diagnosis.decision.verdict == "inconclusive":
        cautions.append("diagnosis_inconclusive")
    odom = next(m for m in diagnosis.velocity_chain if m.role == Role.ODOMETRY)
    binding = next(b for b in snapshot.bindings if b.role == Role.ODOMETRY)
    observed: Literal["stopped", "moving", "unknown"] = "unknown"
    if capture.state != "completed":
        cautions.append("partial_capture")
    elif not snapshot.clock.comparable:
        cautions.append("time_not_comparable")
    elif not deployment.motion or deployment.motion.odometry_source != "measured":
        cautions.append("unverified_odometry")
    elif any(flag.endswith(":" + binding.topic) for flag in capture.findings if binding.topic):
        cautions.append("odometry_quality")
    elif odom.state in ("stopped", "moving"):
        observed = odom.state
    else:
        cautions.append("motion_unresolved")
    comparison: Literal["agrees", "conflicts", "insufficient", "unreferenced"]
    if not ctx.reference:
        comparison = "unreferenced"
    elif observed == "unknown":
        comparison = "insufficient"
    else:
        comparison = "agrees" if observed == ctx.reference.motion else "conflicts"
    anchor = next(
        (
            e.evidence_id
            for e in snapshot.evidence
            if e.role == Role.ODOMETRY
            and e.phase == "event"
            and (odom.onset_ns is None or e.sample.log_ns == odom.onset_ns)
        ),
        None,
    )
    history = sum(e.phase == "history" for e in snapshot.evidence)
    return FieldCheck(
        comparison=comparison,
        odometry=observed,
        onset_ns=odom.onset_ns if observed == "stopped" else None,
        evidence_id=anchor,
        event_messages=len(snapshot.evidence) - history,
        history_messages=history,
        cautions=tuple(cautions),
    )
