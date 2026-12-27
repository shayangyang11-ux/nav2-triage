"""EA-004. Exercise spawned workers and real pipe failures without a live robot."""

import json
import multiprocessing
import os
import time
from functools import partial
from hashlib import sha256

import pytest

from edge.runtime import Budget, Runtime
from edge.sensing import Tick
from edge.worker import RESPONSE, Worker
from scripts.compare_edge import PIN, REFERENCE
from scripts.retain_edge import unpack_demo
from scripts.run_edge import run


def broken(conn, model, *, mode):
    with conn:
        conn.send_bytes(bytes.fromhex(model.digest))
        conn.recv_bytes()
        conn.send_bytes(RESPONSE.pack(0, 0, 0, 0, 0))
        conn.recv_bytes()
        conn.send_bytes(RESPONSE.pack(1, 1, 1, 0, 0))
        conn.recv_bytes()
        if mode == "deadline":
            time.sleep(30)
        elif mode == "protocol_error":
            conn.send_bytes(RESPONSE.pack(1, 2, 1, 0, 0))
        else:
            os._exit(9)


@pytest.mark.parametrize("mode", ["deadline", "worker_lost", "protocol_error"])
def test_discard_prefix_break_circuit_and_restart(mode):
    attempts = []

    def startup(model, timeout):
        if attempts:
            return Worker(model, timeout)
        attempts.append(1)
        return Worker(model, timeout, target=partial(broken, mode=mode))

    with Runtime(Budget(deadline_ms=400, cooldown_ms=1000), factory=startup) as rt:
        rt.switch(REFERENCE, PIN)
        session = rt.begin()
        session.offer(Tick(0, 1, None))
        session.offer(Tick(10, 2, 1))
        result = rt.finish()
        assert result["failure"] == mode and not session.alerts
        assert result["completed"] == 1 and result["abandoned"] == 1
        assert result["pid"] not in [p.pid for p in multiprocessing.active_children()]
        assert not rt.begin().offer(Tick(20, None, 1))
        assert rt.finish()["failure"] == "circuit_open"
        rt.retry_at = time.monotonic() - 1
        assert rt.begin().offer(Tick(0, 1, None))
        assert rt.finish()["failure"] is None


def test_swap_warmup_rejection_and_rollback(tmp_path):
    path = tmp_path / "candidate.json"
    params = json.loads(REFERENCE.read_bytes())
    params.update(version="0.2.0", bias=-80)
    content = json.dumps(params).encode()
    path.write_bytes(content)
    digest = sha256(content).hexdigest()

    def factory(model, timeout):
        if model.version == "0.2.0" and reject:
            raise TimeoutError
        return Worker(model, timeout)

    reject = True
    with Runtime(factory=factory) as rt:
        rt.switch(REFERENCE, PIN)
        rt.begin()
        with pytest.raises(RuntimeError):
            rt.switch(path, digest)
        initial = rt.finish()
        assert initial["digest"] == PIN and initial["pid"] != os.getpid()
        with pytest.raises(ValueError):
            rt.switch(path, PIN)
        with pytest.raises(TimeoutError):
            rt.switch(path, digest)
        rt.begin()
        assert rt.finish()["pid"] == initial["pid"]
        reject = False
        rt.switch(path, digest)
        rt.begin()
        assert rt.finish()["digest"] == digest
        rt.rollback()
        rt.begin()
        assert rt.finish()["digest"] == PIN
    with pytest.raises(RuntimeError):
        rt.begin()


def test_budget_and_offline_evidence_survive_overload(tmp_path):
    with pytest.raises(ValueError):
        Budget(queue_size=True)
    demo = tmp_path / "demo"
    demo.mkdir()
    unpack_demo(demo)
    good = run([demo], tmp_path / "good", REFERENCE, PIN)
    assert good["failed"] == 0
    sessions = good["sessions"]
    assert sessions[0]["stats"]["pid"] == sessions[1]["stats"]["pid"]
    for s in sessions:
        assert [a["kind"] for a in s["alerts"]] == ["header_repeated", "arrival_gap"]
        assert s["stats"]["received"] == s["stats"]["completed"]
        assert s["stats"]["p95_submit_to_reply_ns"] > 0
    degraded = run(
        [demo],
        tmp_path / "degraded",
        REFERENCE,
        PIN,
        budget=Budget(queue_size=1, cooldown_ms=60000),
    )
    assert degraded["failed"] == 2
    first, second = degraded["sessions"]
    assert first["stats"]["failure"] == "queue_full"
    assert first["stats"]["queue_high_water"] == 1
    assert first["stats"]["rejected"] > 0
    assert first["alerts"] is second["alerts"] is None
    assert second["stats"]["failure"] == "circuit_open"
    assert good["evaluation_sha256"] == degraded["evaluation_sha256"]
    assert degraded["rules"]["retained"] == 4


def test_startup_failure_and_invalid_model(tmp_path):
    def failed(*args):
        raise TimeoutError

    with Runtime(factory=failed) as rt:
        rt.switch(REFERENCE, PIN)
        assert not rt.begin().offer(Tick(1, None, None))
        assert rt.finish()["failure"] == "startup_failed"
    demo = tmp_path / "demo"
    demo.mkdir()
    unpack_demo(demo)
    result = run([demo], tmp_path / "missing", REFERENCE, "0" * 64)
    assert result["failed"] == 2 and result["rules"]["retained"] == 4
    assert all(row["stats"]["failure"] == "model_unavailable" for row in result["sessions"])
