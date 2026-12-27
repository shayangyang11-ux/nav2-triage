"""Exercise the recording lifecycle using only the packaged synthetic incident."""

import argparse
import json
from contextlib import ExitStack
from functools import partial
from pathlib import Path

from mcap.reader import make_reader
from mcap.writer import CompressionType, Writer

from edge import collector_guard as guard
from edge.recording import Session
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.collector import prepare_task
from nav2_triage.application.collector_quality import review_capture
from nav2_triage.application.inspect import inspect_incident
from nav2_triage.application.preflight import preflight

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "examples/collector"
SOURCE = ROOT / "examples/investigation/stale.json"


class Replay:
    """Preserve the original CDR, ROS schemas and timestamps for the selected topics."""

    def __init__(self, folder, task, *, gap=False):
        self.gap = gap
        self.withheld = 0
        self.observation = next(
            (c["topic"] for c in task["channels"] if c["role"] == "observation"), None
        )
        self.folder = folder
        self.selected = {item["topic"]: item["message_type"] for item in task["channels"]}
        self.now = 0
        self.stack = ExitStack()
        self.channels = {}
        self.excluded = 0

    def __enter__(self):
        try:
            source = self.stack.enter_context(SOURCE.with_suffix(".mcap").open("rb"))
            self.reader = make_reader(source, validate_crcs=True)
            return self
        except BaseException:
            self.stack.close()
            raise

    def pump(self, session):
        start = None
        for schema, channel, message in self.reader.iter_messages(log_time_order=True):
            if start is None:
                start = message.log_time
            self.now = message.log_time - start
            if not session.active():
                return
            if channel.topic not in self.selected:
                self.excluded += 1
                continue
            guard.require(
                schema is not None
                and schema.encoding == "ros2msg"
                and channel.message_encoding == "cdr"
                and schema.name == self.selected[channel.topic],
                "invalid_source_channel",
            )
            if (
                self.gap
                and channel.topic == self.observation
                and 600_000_000 <= self.now < 1_100_000_000
            ):
                self.withheld += 1
                continue
            write = partial(self.write, schema, channel, message.publish_time, message.sequence)
            session.accept(channel.topic, message.data, message.log_time, write)
        session.stop("replay_end")

    def write(self, schema, channel, publish_time, sequence, topic, data, stamp):
        if not self.channels:
            bag = self.folder / "bag"
            bag.mkdir()
            stream = self.stack.enter_context((bag / "replay.mcap").open("xb"))
            self.writer = Writer(stream, compression=CompressionType.NONE, enable_data_crcs=True)
            self.writer.start(profile="ros2", library="nav2-triage offline replay")
            self.stack.callback(self.writer.finish)
        if channel.id not in self.channels:
            sid = self.writer.register_schema(schema.name, schema.encoding, schema.data)
            self.channels[channel.id] = self.writer.register_channel(
                topic, "cdr", sid, channel.metadata
            )
        self.writer.add_message(self.channels[channel.id], stamp, data, publish_time, sequence)

    def __exit__(self, *exc):
        self.stack.close()


def replay(folder, *, window=False, gap=False):
    window = window or gap
    folder.mkdir(exist_ok=False, parents=True)
    path = folder / "task.json"
    policy = SITE / "policy.json"
    receipt = prepare_task(SITE / "request.json", SITE / "target.json", policy, None, path)
    task = guard.read(path)
    guard.verify_assignment(task, guard.read(policy), receipt)
    backend = Replay(folder, task, gap=gap)
    config = guard.read(SITE / ("window-gap.json" if gap else "window.json")) if window else None
    session = Session(
        folder, task, receipt, "offline_replay", clock=lambda: backend.now, window=config
    )
    status = session.run(backend)
    if status["state"] != "completed":
        raise RuntimeError(f"Replay failed: {status['reason']}")
    review = review_capture(folder)
    if gap and (not review.quality.window or review.quality.window.trigger != "arrival_gap"):
        raise RuntimeError("Expected a receive gap trigger")
    manifest = guard.read(SOURCE)
    manifest["incident_id"] = "d4-synthetic-window" if window else "d2-synthetic-replay"
    if gap:
        manifest["incident_id"] = "ea01-synthetic-receive-gap"
    if window:
        manifest["window"] = {"start_ns": status["first_log_ns"], "end_ns": status["last_log_ns"]}
        manifest["history_ns"] = "0"
    manifest["recording"] = status["artifact"]["path"]
    manifest["topics"] = {item["role"]: item["topic"] for item in task["channels"]}
    output = folder / "manifest.json"
    with output.open("x", encoding="utf-8") as stream:
        json.dump(manifest, stream, indent=2)
    reader = McapReader()
    inspection = inspect_incident(output, reader)
    observed = {item.topic: item.file.message_count for item in inspection.channels}
    if (
        observed != status["counts"]
        or inspection.recording_sha256 != status["artifact"]["sha256"]
        or any(item.decode_status != "sample_ok" for item in inspection.channels)
    ):
        raise RuntimeError("MCAP readback failed")
    result = preflight(output, reader)
    with (folder / "preflight.json").open("x", encoding="utf-8") as stream:
        stream.write(result.model_dump_json(indent=2) + "\n")
    return {
        **({"synthetic_withheld": backend.withheld, "trigger": "arrival_gap"} if gap else {}),
        "mode": status["mode"],
        "state": status["state"],
        "stored": sum(observed.values()),
        "excluded": backend.excluded,
        "channels": len(observed),
        "readback": "verified",
        "preflight": result.status,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--window", action="store_true", help="Replay the incident window example")
    parser.add_argument(
        "--gap", action="store_true", help="Withhold five synthetic observation frames"
    )
    args = parser.parse_args()
    print(json.dumps(replay(args.output, window=args.window, gap=args.gap), indent=2))
