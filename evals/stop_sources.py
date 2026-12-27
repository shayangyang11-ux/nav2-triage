"""Normalize a verified Jazzy fixture. Only probe observations enter the inquiry."""

from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.experiments.bench import MotionTrace
from nav2_triage.application.experiments.repair import adapter_inputs
from nav2_triage.application.experiments.simulation_review import read_trial
from nav2_triage.application.inspect import load_document
from nav2_triage.application.stop_inquiry import Inquiry, Reading, digest
from nav2_triage.domain.collector import fingerprint
from nav2_triage.domain.incident import Role
from scripts.run_jazzy import verified_batch


def reading(source, origin, observations):
    states = {state for state, _ in observations}
    values = tuple(
        (f"{key}_{i}", str(value))
        for i, (_, row) in enumerate(observations, 1)
        for key, value in row.items()
    )
    return Reading(source, next(iter(states)) if len(states) == 1 else "mixed", origin, values)


def normalize(rows, motion, stimulus, recording):
    header = fingerprint(motion)
    timeout = round(motion.params["source_timeout"] * 1e9)
    guard = motion.params["Guard.radius"]
    inputs = dict(stimulus.timing.scans)
    scans = rows[Role.OBSERVATION]
    if tuple(inputs) != tuple(s.log_ns for s in scans) or len(inputs) != len(scans):
        raise ValueError("Input and output frames are not one-to-one")
    channels = {k: [] for k in ("command", "motion", "monitor", "scan", "ingress")}
    for i, t in enumerate(motion.probe_ns):
        (request,) = (s for s in rows[Role.UPSTREAM] if int(s.log_ns) == t)
        (output,) = (s for s in rows[Role.OUTPUT] if int(s.log_ns) == t)
        event = next(s for s in reversed(rows[Role.MONITOR]) if int(s.log_ns) <= t)
        scan = next(s for s in reversed(scans) if int(s.log_ns) <= t)
        before = int(inputs[scan.log_ns])
        stored = int(scan.header_ns)
        age, gap, incoming = t - stored, t - int(scan.log_ns), t - before
        nearest = scan.scan.nearest_m
        if min(age, gap, incoming) < 0 or not request.velocity.linear_x_m_s:
            raise ValueError("Unsupported clock or command")
        speed = output.velocity.linear_x_m_s
        response = (
            "pass" if output.velocity == request.velocity else "blocked" if speed == 0 else "mixed"
        )
        channels["command"].append(
            (
                response,
                dict(
                    tick_ns=t,
                    request=request.ordinal,
                    output=output.ordinal,
                    requested_m_s=request.velocity.linear_x_m_s,
                    output_m_s=speed,
                ),
            )
        )
        travel = motion.x_m[i + 1] - motion.x_m[i]
        channels["motion"].append(
            (
                "still" if abs(travel) <= 1e-7 else "moving",
                dict(tick_ns=t, travel_um=round(travel * 1e6)),
            )
        )
        status = {(0, ""): "clear", (1, "invalid source"): "invalid", (1, "Guard"): "guard"}.get(
            (event.monitor.action_type, event.monitor.polygon_name), "other"
        )
        channels["monitor"].append(
            (status, dict(tick_ns=t, state_ns=event.log_ns, ordinal=event.ordinal, action=status))
        )
        condition = (
            "gap"
            if gap > timeout
            else "expired"
            if age > timeout
            else "near"
            if nearest <= guard
            else "fresh"
        )
        channels["scan"].append(
            (
                condition,
                dict(
                    tick_ns=t,
                    ordinal=scan.ordinal,
                    age_ns=age,
                    gap_ns=gap,
                    nearest_mm=round(nearest * 1000),
                    radius_mm=round(guard * 1000),
                    timeout_ns=timeout,
                ),
            )
        )
        input_state = (
            "fresh_changed"
            if incoming <= timeout and before != stored
            else "old_preserved"
            if incoming > timeout and before == stored
            else "other"
        )
        channels["ingress"].append(
            (
                input_state,
                dict(
                    tick_ns=t,
                    arrival_ns=scan.log_ns,
                    input_age_ns=incoming,
                    stamp_delta_ns=stored - before,
                ),
            )
        )
    sources = dict(
        command=recording,
        motion=header,
        monitor=recording,
        scan=digest(recording, header),
        ingress=digest(recording, header, fingerprint(stimulus)),
    )
    return Inquiry(
        min(int(scans[0].log_ns), int(rows[Role.MONITOR][0].log_ns)),
        motion.finish_ns,
        tuple(reading(k, sources[k], v) for k, v in channels.items()),
    )


def bench(root):
    plan, index, receipt = verified_batch(root, repair=True)
    if receipt.status != "passed":
        raise ValueError("Expected a verified reference campaign")
    folder = root / "captures"
    for i, (trial, capture, adapter) in enumerate(
        zip(plan.trials, index.captures, adapter_inputs(plan), strict=True)
    ):
        motion = load_document(folder / f"trial-{i}.json", MotionTrace)
        if (
            fingerprint(motion) != receipt.motion_sha256[i]
            or not motion.adapter
            or motion.adapter.stimulus_sha256 != fingerprint(adapter.stimulus)
        ):
            raise ValueError("Changed motion or input evidence")
        rows = read_trial(folder, index, capture, trial, McapReader(), repair=True)
        case = normalize(rows, motion, adapter.stimulus, capture.recording_sha256)
        provenance = dict(
            recording_sha256=capture.recording_sha256,
            motion_sha256=fingerprint(motion),
            stimulus_sha256=fingerprint(adapter.stimulus),
        )
        yield case, provenance, trial.case, trial.arm
