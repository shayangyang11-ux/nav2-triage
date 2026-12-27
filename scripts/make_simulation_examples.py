"""Generate small synthetic CDR recordings. Does not run a simulator or publish to ROS."""

from hashlib import sha256
from pathlib import Path

from mcap.writer import CompressionType
from mcap_ros2.writer import Writer

from nav2_triage.application.experiments.simulation import (
    Capture,
    CaptureIndex,
    Channels,
    Trial,
    plan,
)
from nav2_triage.application.experiments.suite import TimingSuite
from nav2_triage.application.inspect import load_document
from nav2_triage.domain.collector import fingerprint
from scripts.make_incidents import SCAN, TWIST, VECTOR, header, twist

ROOT = Path(__file__).resolve().parents[1] / "examples/regression"
CHANNELS = Channels(
    observation="/bench/laser",
    upstream="/bench/request",
    output="/bench/command",
    monitor="/bench/state",
)


def clip(
    path: Path, trial: Trial, shift: int, *, stop: bool, speed: float = 0.2, omit_last: bool = False
) -> Capture:
    with path.open("wb") as stream:
        writer = Writer(stream, compression=CompressionType.NONE)
        laser = writer.register_msgdef("sensor_msgs/msg/LaserScan", SCAN)
        command = writer.register_msgdef("geometry_msgs/msg/Twist", TWIST + VECTOR)
        monitor = writer.register_msgdef(
            "nav2_msgs/msg/CollisionMonitorState", "uint8 action_type\nstring polygon_name\n"
        )
        messages = []
        for arrival, stamp in trial.timing.scans:
            messages.append(
                (
                    int(arrival) + shift,
                    CHANNELS.observation,
                    laser,
                    dict(
                        header=header(int(stamp) + shift, "laser"),
                        angle_min=-0.1,
                        angle_max=0.1,
                        angle_increment=0.1,
                        range_min=0.05,
                        range_max=10.0,
                        ranges=[1.2, 1.1, 1.2],
                        intensities=[],
                    ),
                )
            )
        for i, tick in enumerate(trial.probes_ns):
            when = int(tick) + shift
            messages.append((when, CHANNELS.upstream, command, twist(speed)))
            if not i:
                messages.append(
                    (
                        when,
                        CHANNELS.monitor,
                        monitor,
                        dict(action_type=int(stop), polygon_name="invalid source" if stop else ""),
                    )
                )
            if not (i and omit_last):
                messages.append((when, CHANNELS.output, command, twist(0.0 if stop else speed)))
        for t, topic, schema, value in sorted(messages, key=lambda x: x[0]):
            writer.write_message(topic, schema, value, log_time=t, publish_time=t)
        writer.finish()
    return Capture(
        case=trial.case,
        arm=trial.arm,
        recording=path.name,
        recording_sha256=sha256(path.read_bytes()).hexdigest(),
        shift_ns=str(shift),
        timeout_ns=trial.timing.timeout_ns,
    )


def build(folder: Path) -> None:
    schedule = plan(load_document(ROOT / "scans.json", TimingSuite))
    folder.mkdir(parents=True, exist_ok=True)
    items = tuple(
        clip(
            folder / f"{trial.case}-{trial.arm}.mcap",
            trial,
            (i + 1) * 10**9,
            stop=trial.arm in ("original", "blackout"),
        )
        for i, trial in enumerate(schedule.trials)
    )
    index = CaptureIndex(
        schema_version="scan-captures/v1",
        plan_sha256=fingerprint(schedule),
        origin="synthetic",
        clock="simulation",
        simulator="fixture-v1",
        nav2="unavailable",
        environment_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
        topics=CHANNELS,
        captures=items,
    )
    (folder / "captures.json").write_text(
        index.model_dump_json(indent=2) + "\n", encoding="utf-8", newline="\n"
    )


if __name__ == "__main__":
    build(ROOT / "simulation")
