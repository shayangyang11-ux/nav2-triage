"""Translate one verified monitor event into a bounded Nav2 Jazzy lookup."""

from nav2_triage.diagnostics.configuration import review_parameters
from nav2_triage.diagnostics.followup import nearby_logs
from nav2_triage.diagnostics.rigid import compose
from nav2_triage.diagnostics.transform_tree import Entry, Tree
from nav2_triage.domain.evidence import Preflight
from nav2_triage.domain.incident import Role
from nav2_triage.domain.transforms import (
    LookupStatus,
    Pose,
    TransformLeg,
    TransformRef,
    TransformReview,
)
from nav2_triage.domain.verdict import Observation, Rules


def review_transforms(report: Preflight, obs: Observation, rules: Rules) -> TransformReview:
    deployment = report.deployment
    spec = deployment.investigation if deployment else None
    query = deployment.transform_query if deployment else None
    settings = report.parameters.settings if report.parameters else None
    config = review_parameters(report, obs.monitor)
    refs: list[str] = []
    cutoff: str | None = None
    log_id: str | None = None

    def result(
        status: LookupStatus, legs: tuple[TransformLeg, ...] = (), pose: Pose | None = None
    ) -> TransformReview:
        for leg in legs:
            for step in leg.steps:
                refs.extend(ref.evidence_id for ref in step.refs)
            refs.extend(ref.evidence_id for ref in leg.conflicts)
        return TransformReview(
            nearby_log_id=log_id,
            status=status,
            mode="unknown"
            if not settings or settings.base_shift_correction is None
            else "fixed_frame"
            if settings.base_shift_correction
            else "latest_common",
            cutoff_ns=cutoff,
            tolerance_ns=settings.transform_tolerance_ns if settings else None,
            legs=legs,
            pose=pose,
            evidence_ids=tuple(dict.fromkeys(refs)),
        )

    if not report.clock.comparable:
        return result("unverified_clock")
    if not (
        query
        and spec
        and settings
        and settings.base_shift_correction is not None
        and config
        and config.status in ("consistent", "limited")
        and obs.monitor
        and obs.monitor.action_type == 1
        and obs.monitor.polygon_name == "invalid source"
        and obs.state == "fresh"
    ):
        return result("missing_context")
    rows = {e.evidence_id: e for e in report.evidence}
    event, scan = (rows[k] for k in obs.evidence_ids[:2])
    cutoff = event.sample.log_ns
    refs.extend([event.evidence_id, scan.evidence_id])
    if (
        not scan.sample.scan_frame_matches
        or not scan.sample.header_ns
        or not scan.clock.header_on_log_clock
    ):
        return result("missing_context")
    source_ns = int(scan.sample.header_ns)
    log_id = next(
        (
            e.evidence_id
            for e in reversed(nearby_logs(report, int(cutoff), rules))
            if e.sample.tf_log_match
        ),
        None,
    )
    if log_id:
        refs.append(log_id)
    if settings.base_shift_correction:
        if not settings.odom_frame or query.target_time_ns is None:
            return result("missing_context")
        if not source_ns <= int(query.target_time_ns) <= int(cutoff):
            return result("invalid_query")
    elif query.target_time_ns is not None:
        return result("invalid_query")

    entries: list[Entry] = []
    for e in report.evidence:
        if e.role not in (Role.TF, Role.TF_STATIC) or int(e.sample.log_ns) >= int(cutoff):
            continue
        static = e.role == Role.TF_STATIC
        if not static and not e.clock.header_on_log_clock:
            refs.append(e.evidence_id)
            return result("unverified_clock")
        if e.sample.transforms is None:
            refs.append(e.evidence_id)
            return result("invalid_data")
        for i, value in enumerate(e.sample.transforms):
            if not static and value.stamp_ns == "0":
                refs.append(e.evidence_id)
                return result("invalid_data")
            entries.append(Entry(value, TransformRef(evidence_id=e.evidence_id, index=i), static))
    if not entries:
        return result("missing_tf")
    tree = Tree(entries)
    gap = int(query.max_interpolation_gap_ns)
    if not settings.base_shift_correction:
        latest = tree.lookup(spec.source_frame, spec.target_frame, None, gap)
        return result(latest.status, (latest,), latest.pose)
    assert settings.odom_frame and query.target_time_ns
    left = tree.lookup(spec.source_frame, settings.odom_frame, source_ns, gap)
    right = tree.lookup(settings.odom_frame, spec.target_frame, int(query.target_time_ns), gap)
    if left.pose and right.pose:
        return result("available", (left, right), compose(right.pose, left.pose))
    return result(left.status if not left.pose else right.status, (left, right))
