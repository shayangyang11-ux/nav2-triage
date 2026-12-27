"""Terminate only a disposable synthetic replay child, then verify the surviving prefix."""

import argparse
import json
import multiprocessing
import os
from pathlib import Path

from mcap.reader import make_reader

from edge import collector_guard as guard
from edge.recording import Session
from nav2_triage.adapters.recording.recovery import recover_mcap
from nav2_triage.application.collector import prepare_task
from nav2_triage.application.recovery import recover_capture
from scripts.replay_collector import SITE, SOURCE, Replay


def _child(folder, task, receipt):
    class Interrupted(Replay):
        submitted = 0

        def write(self, *args):
            super().write(*args)
            self.submitted += 1
            if self.submitted == 36:
                self.writer.flush()
            if self.submitted == 51:
                # Deliberately bypass finalizers in this isolated test process only.
                os._exit(71)

    source = Interrupted(folder, task)
    session = Session(folder, task, receipt, "offline_replay", clock=lambda: source.now)
    session.run(source)


def _rows(path, topics):
    with path.open("rb") as stream:
        return [
            (c.topic, s.name, m.data, m.log_time, m.publish_time, m.sequence)
            for s, c, m in make_reader(stream, validate_crcs=True).iter_messages(
                log_time_order=False
            )
            if c.topic in topics
        ]


def demonstrate(folder):
    source = folder / "interrupted"
    folder.mkdir(exist_ok=False, parents=True)
    source.mkdir()
    path = folder / "task.json"
    receipt = prepare_task(
        SITE / "request.json", SITE / "target.json", SITE / "policy.json", None, path
    )
    task = guard.read(path)
    guard.verify_assignment(task, guard.read(SITE / "policy.json"), receipt)
    child = multiprocessing.get_context("spawn").Process(
        target=_child, args=(source, task, receipt)
    )
    child.start()
    child.join(20)
    if child.is_alive():
        child.kill()
        child.join(3)
    if child.exitcode != 71:
        raise RuntimeError("Synthetic worker did not reach the intended interruption")
    target = folder / "recovered"
    result = recover_capture(source, path, target, recover_mcap)
    original = _rows(SOURCE.with_suffix(".mcap"), result.data.counts)
    recovered = _rows(target / result.data.artifact.path, result.data.counts)
    if len(recovered) != 36 or recovered != original[:36]:
        raise RuntimeError("Recovered records differ from the flushed prefix")
    return {
        "mode": result.mode,
        "state": result.state,
        "worker_exit": child.exitcode,
        "submitted": 51,
        "flushed": 36,
        "verified": len(recovered),
        "method": result.data.method,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    print(json.dumps(demonstrate(parser.parse_args().output), indent=2))
