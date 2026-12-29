"""Display projections of verified observations. Never assign IDs to interpolated data."""

from typing import Literal

from nav2_triage.application.ports import InputError
from nav2_triage.application.preflight import locate
from nav2_triage.application.workbench.jobs import Runtime
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.control_chain import DEFAULT_CHAIN, Role
from nav2_triage.domain.evidence import Digest, Evidence, RunId
from nav2_triage.domain.incident import Nanoseconds, Window
from nav2_triage.domain.stamp_integrity import StampFinding
from nav2_triage.domain.stamp_trace import StampTrace

Metric = Literal["linear_x", "linear_y", "angular_z", "steering"]


class Record(Contract):
    evidence_id: Digest
    role: Role
    topic: str
    log_ns: Nanoseconds
    phase: Literal["history", "event"]
    value: float | None
    onset: bool
    flagged: bool


class Track(Contract):
    role: Role
    status: str
    points: tuple[Digest | None, ...]


class StampLink(Contract):
    finding: StampFinding
    before_id: Digest | None
    after_id: Digest


class Timeline(Contract):
    run_id: RunId
    revision_id: RunId
    window: Window
    comparable: bool
    blockers: tuple[str, ...]
    stamp_links: tuple[StampLink, ...]
    stamp_trace: StampTrace | None
    records: tuple[Record, ...]
    tracks: tuple[Track, ...]
    focus_id: Digest | None
    instruction: str | None


def _value(item: Evidence, metric: Metric) -> float | None:
    v = item.sample.velocity
    drive = item.sample.drive
    if metric == "steering":
        return drive.steering_angle_rad if drive else None
    if metric == "linear_x" and drive:
        return drive.speed_m_s
    if v:
        return {
            "linear_x": v.linear_x_m_s,
            "linear_y": v.linear_y_m_s,
            "angular_z": v.angular_z_rad_s,
        }[metric]
    return None


def _points(rows: list[Record], window: Window, pixels: int, gap: int) -> tuple[str | None, ...]:
    # Keep first, last, extrema and the diagnostic marker in original chronological order.
    start = int(window.start_ns)
    span = int(window.end_ns) - start
    ids: list[str | None] = []
    group: list[Record] = []
    column = -1
    previous = None

    def flush() -> None:
        if not group:
            return
        keep = {0, len(group) - 1}
        keep.add(min(range(len(group)), key=lambda i: group[i].value or 0))
        keep.add(max(range(len(group)), key=lambda i: group[i].value or 0))
        ids.extend(r.evidence_id for i, r in enumerate(group) if i in keep or r.onset)
        group.clear()

    for row in rows:
        t = int(row.log_ns)
        x = (t - start) * pixels // span
        broken = row.value is None or (previous is not None and t - previous > gap)
        if x != column or broken:
            flush()
        if broken and ids and ids[-1] is not None:
            ids.append(None)
        if row.value is not None:
            group.append(row)
        column = x
        previous = t
    flush()
    return tuple(ids)


def lookup(runtime: Runtime, run_id: str, evidence_id: str) -> Evidence:
    snapshot = runtime.queue.snapshot(run_id)
    if snapshot.status != "completed":
        raise InputError("no_result", "Only completed investigations publish evidence")
    case = runtime.bench.repository.get(snapshot.case_id)
    revision = next(r for r in case.revisions if r.revision_id == snapshot.revision_id)
    package = runtime.bench.files.inspect(revision.material)

    item = locate(package.manifest, runtime.bench.reader, run_id, evidence_id)
    if item.input_sha256 != revision.material.input_sha256:
        raise InputError("snapshot_changed", "Evidence input mismatch")
    return item


def timeline(runtime: Runtime, run_id: str, metric: Metric, pixels: int) -> Timeline:
    snapshot = runtime.queue.snapshot(run_id)
    if snapshot.status != "completed":
        raise InputError("no_result", "Only completed investigations publish evidence")
    report = runtime.bench.report(snapshot.case_id, run_id, runtime.archive(None))
    diag = report.diagnosis
    if diag is None:
        raise InputError("no_result", "Diagnosis unavailable")
    chain = diag.deployment.control_chain if diag.deployment else DEFAULT_CHAIN
    onset = {m.role: m.onset_ns for m in diag.velocity_chain}
    bindings = {b.role: b for b in diag.bindings}
    rows = tuple(
        Record(
            evidence_id=e.evidence_id,
            role=e.role,
            topic=e.topic,
            log_ns=e.sample.log_ns,
            phase=e.phase,
            value=_value(e, metric),
            onset=onset.get(e.role) == e.sample.log_ns,
            flagged=bool(e.sample.quality_flags),
        )
        for e in sorted(report.snapshot.evidence, key=lambda e: int(e.sample.log_ns))
    )
    tracks = tuple(
        Track(
            role=role,
            status=bindings[role].status,
            points=_points(
                [r for r in rows if r.role == role and r.phase == "event"],
                diag.window,
                pixels,
                int(diag.rules.max_gap_ns),
            ),
        )
        for role in chain
    )
    focus = next(
        (r for role in (Role.OUTPUT, *chain) for r in rows if r.onset and r.role == role), None
    )
    if focus is None:
        focus = next((r for r in rows if r.phase == "event"), rows[0] if rows else None)
    ids = {(e.role.value, str(e.sample.ordinal)): e.evidence_id for e in report.snapshot.evidence}
    links = tuple(
        StampLink(
            finding=f,
            before_id=ids[f.signal, f.before.index] if f.before else None,
            after_id=ids[f.signal, f.after.index],
        )
        for f in report.snapshot.clock.stamp_findings
    )
    return Timeline(
        stamp_links=links,
        stamp_trace=report.stamp_trace,
        run_id=run_id,
        revision_id=snapshot.revision_id,
        window=diag.window,
        comparable=report.snapshot.clock.comparable,
        blockers=report.snapshot.clock.blockers,
        records=rows,
        tracks=tracks,
        focus_id=focus.evidence_id if focus else None,
        instruction=report.capture_plan.instruction if report.capture_plan else None,
    )
