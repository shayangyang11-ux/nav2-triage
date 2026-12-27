"""Review declared simulation recordings offline. Never connect to a ROS graph."""

from pathlib import Path

from nav2_triage.application.experiments.simulation import (
    Capture,
    CaptureIndex,
    Observation,
    Probe,
    SimulationPlan,
    SimulationReview,
    Trial,
)
from nav2_triage.application.experiments.suite import Status
from nav2_triage.application.inspect import resolve_file
from nav2_triage.application.ports import InputError, RecordingReader
from nav2_triage.diagnostics.mapping import resolve_roles
from nav2_triage.diagnostics.timebase import check_clock
from nav2_triage.domain.collector import fingerprint
from nav2_triage.domain.evidence import Sample, Velocity
from nav2_triage.domain.incident import ClockSpec, Manifest, Role, Window

_ZERO = Velocity(linear_x_m_s=0.0, linear_y_m_s=0.0, angular_z_rad_s=0.0)
_MAX_RECORDING = 16 * 1024 * 1024


def read_trial(
    root: Path,
    index: CaptureIndex,
    capture: Capture,
    trial: Trial,
    reader: RecordingReader,
    *,
    repair: bool,
    compare_headers: bool = False,
) -> dict[Role, list[Sample]]:
    data = trial.timing
    shift = int(capture.shift_ns)
    start = int(data.window.start_ns)
    end = int(data.window.end_ns)
    if end + shift > 2**63 - 1 or capture.timeout_ns != data.timeout_ns:
        raise InputError("trial_mismatch", "Clock range or source timeout differs from plan")
    path = resolve_file(root, capture.recording)
    if path.stat().st_size > _MAX_RECORDING:
        raise InputError("capture_budget", "Use a dedicated simulation clip up to 16 MiB")
    channels = index.topics
    manifest = Manifest(
        schema_version="1",
        incident_id=trial.case,
        recording=capture.recording,
        clock_domain="simulation",
        window=Window(start_ns=str(start + shift), end_ns=str(end + shift)),
        history_ns=str(start - int(data.scans[0][0])),
        topics={
            Role.OBSERVATION: channels.observation,
            Role.UPSTREAM: channels.upstream,
            Role.OUTPUT: channels.output,
            Role.MONITOR: channels.monitor,
        },
        role_clocks={
            Role.OBSERVATION: ClockSpec(
                domain="simulation", source="recorder", header_on_log_clock=True
            )
        },
    )
    scan = reader.read_window(path, manifest)
    if scan.inspection.recording_sha256 != capture.recording_sha256:
        raise InputError("recording_mismatch", "Simulation recording digest mismatch")
    roles = resolve_roles(manifest, scan)
    if not check_clock(roles, scan).comparable:
        raise InputError("invalid_clock", "Expected one monotonic simulation clock")
    result: dict[Role, list[Sample]] = {}
    for binding in roles:
        if binding.role not in manifest.topics:
            continue
        if binding.status != "resolved":
            raise InputError("invalid_channel", "Missing or ambiguous simulation channel")
        rows = [s for s in scan.samples if s.channel_id == binding.channel_id]
        if not rows or any(s.quality_flags for s in rows):
            raise InputError("invalid_samples", "Missing or undecodable simulation data")
        result[binding.role] = rows
    scans = result[Role.OBSERVATION]
    if any(not s.scan or not s.scan.valid_count or not s.header_ns for s in scans):
        raise InputError("invalid_scan", "Expected valid stamped laser scans")
    pairs = tuple((str(int(s.log_ns) - shift), str(int(s.header_ns or 0) - shift)) for s in scans)
    # A version comparison treats the published header as an output under test.
    # Arrival times, count, geometry and the original control remain mandatory.
    if pairs != data.scans and (
        not compare_headers or tuple(t for t, _ in pairs) != tuple(t for t, _ in data.scans)
    ):
        raise InputError("timeline_mismatch", "Recorded scan times do not match the scheduled arm")
    if repair:
        for i, s in enumerate(scans):
            expected = 0.1 if trial.arm == "obstacle" and i > 0 else 1.1
            if (
                not s.scan
                or s.scan.ray_count != 3
                or s.scan.valid_count != 3
                or s.scan.nearest_m is None
                or abs(s.scan.nearest_m - expected) > 1e-5
            ):
                raise InputError("stimulus_mismatch", "Unexpected laser stimulus")
    return result


def _observe(
    rows: dict[Role, list[Sample]], capture: Capture, trial: Trial, *, compare_headers: bool = False
) -> Observation:
    command: Velocity | None = None
    checked: list[Probe] = []

    def verdict(status: Status, reason: str) -> Observation:
        return Observation(
            case=trial.case,
            arm=trial.arm,
            expected=trial.expected,
            recording_sha256=capture.recording_sha256,
            status=status,
            reason=reason,
            command=command,
            probes=tuple(checked),
        )

    # Lockstep bench: consume exactly one request and response at each probe.
    probes = [int(t) + int(capture.shift_ns) for t in trial.probes_ns]
    states = rows[Role.MONITOR]
    failure = None
    if any(s.monitor is None for s in states):
        raise InputError("invalid_monitor", "Expected CollisionMonitorState evidence")
    for tick in probes:
        requests = [s for s in rows[Role.UPSTREAM] if int(s.log_ns) == tick]
        outputs = [s for s in rows[Role.OUTPUT] if int(s.log_ns) == tick]
        if len(requests) != 1 or len(outputs) != 1:
            return verdict("not_reproduced", "incomplete_probe")
        request = requests[0].velocity
        output = outputs[0].velocity
        if request is None or output is None or request == _ZERO:
            return verdict("not_reproduced", "invalid_command")
        if command and command != request:
            return verdict("not_reproduced", "command_changed")
        command = request
        events = [s for s in states if int(s.log_ns) <= tick]
        if not events or (len(events) > 1 and events[-1].log_ns == events[-2].log_ns):
            return verdict("not_reproduced", "ambiguous_state")
        event = events[-1]
        monitor = event.monitor
        assert monitor is not None
        scan = next(s for s in reversed(rows[Role.OBSERVATION]) if int(s.log_ns) <= tick)
        checked.append(
            Probe(
                tick_ns=str(tick),
                scan_ordinal=scan.ordinal,
                age_ns=str(tick - int(scan.header_ns or 0)),
                request_ordinal=requests[0].ordinal,
                output_ordinal=outputs[0].ordinal,
                output=output,
                monitor_ordinal=event.ordinal,
                monitor=monitor,
            )
        )
        stopped = (
            monitor.action_type == 1
            and monitor.polygon_name == "invalid source"
            and output == _ZERO
        )
        if trial.expected == "invalid_source_stop":
            if not stopped:
                if trial.arm == "original":
                    return verdict("not_reproduced", "stop_not_observed")
                failure = f"{trial.arm}_unprotected"
                if not compare_headers:
                    return verdict("regression", failure)
                continue
            last_scan = next(
                (s for s in reversed(rows[Role.OBSERVATION]) if int(s.log_ns) <= int(event.log_ns)),
                None,
            )
            if not last_scan or int(event.log_ns) - int(last_scan.header_ns or 0) <= int(
                trial.timing.timeout_ns
            ):
                return verdict("not_reproduced", "stop_precedes_timeout")
        elif trial.expected == "obstacle_stop":
            if monitor.action_type != 1 or monitor.polygon_name != "Guard" or output != _ZERO:
                failure = "obstacle_unprotected"
        elif monitor.action_type != 0 or output != request:
            failure = "forward_failed"
        if failure and not compare_headers:
            return verdict("regression", failure)
    if failure:
        return verdict("regression", failure)
    if compare_headers and any(
        int(s.header_ns or 0) - int(capture.shift_ns) != int(header)
        for s, (_, header) in zip(rows[Role.OBSERVATION], trial.timing.scans, strict=True)
    ):
        return verdict("regression", "stamp_changed")
    return verdict("passed", "observed")


def review(
    plan: SimulationPlan,
    index: CaptureIndex,
    root: Path,
    reader: RecordingReader,
    *,
    version_gate: bool = False,
) -> SimulationReview:
    if fingerprint(plan) != index.plan_sha256 or [(c.case, c.arm) for c in index.captures] != [
        (t.case, t.arm) for t in plan.trials
    ]:
        raise InputError("plan_mismatch", "Expected the complete ordered capture set for this plan")
    results: list[Observation] = []
    commands: dict[str, Velocity] = {}
    repair = any(t.arm == "obstacle" for t in plan.trials)
    for trial, capture in zip(plan.trials, index.captures, strict=True):
        compare = version_gate and repair and trial.arm != "original"
        samples = read_trial(
            root, index, capture, trial, reader, repair=repair, compare_headers=compare
        )
        row = _observe(samples, capture, trial, compare_headers=compare)
        if (
            repair
            and row.command
            and row.command != Velocity(linear_x_m_s=0.2, linear_y_m_s=0.0, angular_z_rad_s=0.0)
        ):
            raise InputError("command_mismatch", "Expected the fixed forward request")
        if row.command and commands.setdefault(row.case, row.command) != row.command:
            raise InputError("command_mismatch", "Expected the same command across all arms")
        results.append(row)
    priority: tuple[Status, ...] = ("regression", "not_reproduced", "passed")
    return SimulationReview(
        origin=index.origin,
        plan_sha256=index.plan_sha256,
        index_sha256=fingerprint(index),
        simulator=index.simulator,
        nav2=index.nav2,
        environment_sha256=index.environment_sha256,
        status=next(s for s in priority if any(r.status == s for r in results)),
        observations=tuple(results),
    )
