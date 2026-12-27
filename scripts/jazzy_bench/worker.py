"""Run one bounded input schedule inside a new network and PID namespace."""

import hashlib
import json
import os
import sys
from contextlib import ExitStack
from pathlib import Path

import adapter_after
import adapter_before
from monitor import TOPICS, Monitor, recording
from physics import MS, Platform


def run(data):
    bridge = data.pop("bridge", False)
    scans = {int(t): int(h) for t, h in data["timing"]["scans"]}
    adapter = None
    record = {}
    if "adapter" in data:
        if bridge:
            import bridge_after
            import bridge_before
            from bridge_relay import BridgeRelay

            module = {"before": bridge_before, "after": bridge_after}[data["adapter"]]
        else:
            module = {"before": adapter_before, "after": adapter_after}[data["adapter"]]
            adapter = module.ScanAdapter()
        groups = dict(zip(scans, data["batches"], strict=True))
        stimulus = {k: v for k, v in data.items() if k != "adapter"}
        record["adapter"] = {
            "revision": data["adapter"],
            "source_sha256": hashlib.sha256(Path(module.__file__).read_bytes()).hexdigest(),
            "stimulus_sha256": hashlib.sha256(
                json.dumps(stimulus, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest(),
        }
    probes = list(map(int, data["probes_ns"]))
    step = data["timing"]["tick_ms"] * MS
    timeout = int(data["timing"]["timeout_ns"])
    finish = probes[-1] + step
    first = min(scans)
    if (
        len(probes) != 2
        or probes[1] - probes[0] != step
        or not 20 * MS < first < probes[0]
        or max(scans) > finish
        or finish > 10_000 * MS
        or len(scans) > 500
        or any(t % MS for t in (*scans, *probes))
        or not 0 < timeout < 10**10
    ):
        raise ValueError("Schedule outside the Jazzy lockstep profile")
    with ExitStack() as stack:
        physics = Platform()
        nav = Monitor(timeout, stack)
        relay = BridgeRelay(module, stack) if bridge else None
        # Nav2 emits state on changes. Exercise no-data then first scan before the probes.
        physics.advance(10 * MS)
        nav.set_time(physics.time)
        nav.request()
        nav.recording = True
        positions = []
        velocities = []
        for tick in sorted({*scans, *probes, finish}):
            x = physics.advance(tick)
            nav.set_time(physics.time)
            if tick in scans:
                header = scans[tick]
                if adapter is not None:
                    header = adapter.forward(groups[tick], header)
                nav.scan(header, obstacle=data.get("obstacle", False) and tick > first, relay=relay)
            if tick == first:
                nav.request()
            if tick in probes:
                positions.append(x)
                velocity = nav.request()
                if velocity not in (0.0, 0.2):
                    raise RuntimeError("Unexpected velocity outside bench limits")
                physics.speed = velocity
                velocities.append(velocity)
            if tick == finish:
                positions.append(x)
        nav.drain(0.05)
        if not any(t >= first for t, _, _ in nav.states):
            raise RuntimeError("No observed Nav2 state after warmup")
        result = {
            **record,
            "topics": TOPICS,
            "params": nav.params,
            "states": nav.states,
            "x_m": positions,
            "velocity_m_s": velocities,
            "probe_ns": probes,
            "finish_ns": physics.time,
        }
    recording().rename("result.mcap")
    Path("motion.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    import socket

    if os.getpid() != 1 or {name for _, name in socket.if_nameindex()} != {"lo"}:
        raise SystemExit("Run only via the isolated bench launcher")
    run(json.load(sys.stdin))
