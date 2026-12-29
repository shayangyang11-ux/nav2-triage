"""Replay the three recordings with the project reader, stamp tracing and D01."""

import argparse
import json
import re
from itertools import pairwise
from pathlib import Path

from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.preflight import preflight
from nav2_triage.diagnostics.baseline import diagnose
from nav2_triage.diagnostics.stamp_trace import trace_stamps
from nav2_triage.domain.evidence import Sample
from nav2_triage.domain.incident import Manifest, Role, Window
from nav2_triage.domain.verdict import Rules
from scripts.smoother_bench.capture import BASE, CODE
from scripts.smoother_bench.protocol import (
    ARMS,
    FILES,
    HZ,
    INPUT,
    OPTION,
    PERIOD_NS,
    REVISIONS,
    TOPICS,
    TYPE,
    digest,
)
from scripts.smoother_bench.view import render

MS = 1_000_000


def encode(obj):
    return (
        json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"
    ).encode()


def validate_capture(meta):
    if (
        meta["schema"] != "smoother-capture/1"
        or meta["revisions"] != REVISIONS
        or meta["sources"] != FILES
        or meta["runner"] != {name: digest(BASE / name) for name in CODE}
        or set(meta["arms"]) != set(ARMS)
    ):
        raise ValueError("Capture does not match this experiment revision")
    arms = meta["arms"]
    for name, (version, option) in ARMS.items():
        arm = arms[name]
        params = dict(
            enable_stamped_cmd_vel=True,
            smoothing_frequency=HZ,
            feedback="OPEN_LOOP",
            use_sim_time=False,
        )
        if option is not None:
            params[OPTION] = option
        if (
            arm["revision"] != REVISIONS[version]
            or encode(arm["parameters"]) != encode(params)
            or not re.fullmatch("[0-9a-f]{64}", arm["binary"])
        ):
            raise ValueError(f"{name}: invalid deployment or parameter readback")
    if (
        arms["default"]["binary"] != arms["enabled"]["binary"]
        or arms["parent"]["binary"] == arms["enabled"]["binary"]
        or len({a["recording"] for a in arms.values()}) != 3
    ):
        raise ValueError("Expected two builds and three distinct recordings")


def manifest(clip: Path, name: str, arm: dict):
    reader = McapReader()
    if clip.stat().st_size > 2**22 or digest(clip) != arm["recording"]:
        raise ValueError(f"{name}: recording size or digest mismatch")
    doc = Manifest.model_validate_json(
        encode(
            dict(
                schema_version="1",
                incident_id="smoother-" + name,
                recording=clip.name,
                expected_recording_sha256=arm["recording"],
                window=dict(start_ns="0", end_ns=str(2**64)),
                clock_domain="system",
                deployment=dict(config_id=name, software_version=arm["revision"]),
                topics=TOPICS,
                role_clocks={
                    r: dict(domain="system", source="local", header_on_log_clock=True)
                    for r in TOPICS
                },
            )
        )
    )
    summary = reader.inspect(clip, doc)
    if (
        len(summary.channels) != 2
        or {c.topic for c in summary.channels} != set(TOPICS.values())
        or any(c.message_type != TYPE or c.decode_status != "sample_ok" for c in summary.channels)
        or summary.file_stats.message_count > 512
    ):
        raise ValueError(f"{name}: unexpected channels or missing samples")
    window = Window(
        start_ns=summary.file_stats.first_ns, end_ns=str(int(summary.file_stats.last_ns) + 1)
    )
    return doc.model_copy(update={"window": window}).model_dump(mode="json", exclude_none=True)


def track(rows: list[Sample]):
    if any(
        s.header_ns is None
        or not 0 < int(s.header_ns) <= int(s.log_ns)
        or not s.velocity
        or s.velocity.linear_y_m_s
        or s.velocity.angular_z_rad_s
        or s.quality_flags
        for s in rows
    ):
        raise ValueError("Invalid timestamp or velocity")
    if any(
        int(a.log_ns) >= int(b.log_ns) or int(a.header_ns) > int(b.header_ns)
        for a, b in pairwise(rows)
    ):
        raise ValueError("Recording order or header regression")


def measure(path: Path, enabled: bool):
    snapshot = preflight(path, McapReader())
    trace = trace_stamps(snapshot, Rules())
    if not trace.comparable:
        raise ValueError("Clock not comparable")
    inputs = [e.sample for e in snapshot.evidence if e.role == Role.UPSTREAM]
    outputs = [e.sample for e in snapshot.evidence if e.role == Role.SMOOTHED]
    track(inputs)
    track(outputs)
    if tuple(s.velocity.linear_x_m_s for s in inputs) != INPUT or not 143 <= len(outputs) <= 157:
        raise ValueError("Missing or unexpected stimulus / output coverage")
    start = int(inputs[0].header_ns)
    jitter = max(abs(int(s.header_ns) - start - i * PERIOD_NS) for i, s in enumerate(inputs))
    gaps = [int(b.log_ns) - int(a.log_ns) for a, b in pairwise(outputs)]
    if (
        jitter > 10 * MS
        or max(gaps) > 45 * MS
        or not 0 <= int(outputs[0].log_ns) - start <= 45 * MS
        or abs(int(outputs[-1].log_ns) - start - len(INPUT) * PERIOD_NS) > 45 * MS
    ):
        raise ValueError("Timing outside bench tolerance")
    # Require a settled response on each plateau, independent of the header policy.
    for i in range(0, len(INPUT), 6):
        end = start + (i + 6) * PERIOD_NS
        plateau = [s.velocity.linear_x_m_s for s in outputs if end - 80 * MS <= int(s.log_ns) < end]
        if len(plateau) < 2 or any(abs(x - INPUT[i]) > 1e-6 for x in plateau):
            raise ValueError(f"Missing settled response at step {i // 6 + 1}")
    pairs = [(a, b) for a, b in pairwise(outputs) if a.header_ns == b.header_ns]
    changed = [(a, b) for a, b in pairs if a.velocity != b.velocity]
    if sum(p.count for p in trace.paths if p.trigger == "changed") != len(changed) or sum(
        p.count for p in trace.paths
    ) != len(pairs):
        raise ValueError("Trace counts disagree with observed frame pairs")
    age = [int(s.log_ns) - int(s.header_ns) for s in outputs]
    copied = {s.header_ns for s in outputs} == {s.header_ns for s in inputs}
    policy = (not pairs and max(age) < PERIOD_NS // 2) if enabled else (copied and bool(changed))
    verdict = diagnose(snapshot).decision.verdict
    stats = dict(
        inputs=len(inputs),
        outputs=len(outputs),
        same_stamp=len(pairs),
        changed=len(changed),
        max_age_ns=max(age),
        input_jitter_ns=jitter,
        max_gap_ns=max(gaps),
        stop_verdict=verdict,
        passed=policy and verdict == "inconclusive",
        paths=[
            dict(
                trigger=p.trigger,
                outcome=p.outcome,
                count=p.count,
                ordinals=[p.stages[-1].first.ordinal, p.stages[-1].second.ordinal],
            )
            for p in trace.paths
        ],
    )
    points = [((int(s.log_ns) - start) / MS, a / MS) for s, a in zip(outputs, age, strict=True)]
    return stats, points


def artifact(path: Path, data: bytes, verify: bool):
    if path.exists() or verify:
        if path.read_bytes() != data:
            raise ValueError(f"Recomputed result differs: {path.name}")
    else:
        with path.open("xb") as stream:
            stream.write(data)


def evaluate(root: Path, verify: bool = False):
    source = root / "capture.json"
    meta = json.loads(source.read_bytes())
    validate_capture(meta)
    data = {}
    charts = {}
    for name, (_, enabled) in ARMS.items():
        folder = root / name
        doc = manifest(folder / "motion.mcap", name, meta["arms"][name])
        path = folder / "manifest.json"
        artifact(path, encode(doc), verify)
        data[name], charts[name] = measure(path, bool(enabled))
    report = dict(
        schema="smoother-review/1",
        capture_sha256=digest(source),
        arms=data,
        passed=all(row["passed"] for row in data.values()),
    )
    artifact(root / "review.json", encode(report), verify)
    artifact(root / "review.html", render(report, charts).encode(), verify)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    result = evaluate(args.root, args.verify)
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["passed"] else 1)
