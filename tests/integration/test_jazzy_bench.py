"""Native worker boundaries tested offline. A simulated receipt never counts as a live run."""

import json
from pathlib import Path

import pytest

from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.experiments.bench import AdapterRecord, MotionTrace, check_motion
from nav2_triage.application.experiments.repair import adapter_inputs, check_adapters, repair_plan
from nav2_triage.application.experiments.simulation import CaptureIndex, plan
from nav2_triage.application.experiments.simulation_review import review
from nav2_triage.application.experiments.suite import TimingSuite
from nav2_triage.application.inspect import load_document
from nav2_triage.application.ports import InputError
from nav2_triage.domain.collector import fingerprint
from scripts import run_jazzy
from scripts.jazzy_bench import adapter_after, adapter_before

ROOT = Path(__file__).resolve().parents[2] / "examples/regression"
SUITE = load_document(ROOT / "scans.json", TimingSuite)
PLAN = plan(SUITE)


def test_worker_never_receives_expectations(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(
        run_jazzy.subprocess, "run", lambda command, **kw: calls.append((command, kw))
    )
    run_jazzy.execute(PLAN, tmp_path)
    ((command, kwargs),) = calls
    assert not kwargs.get("shell")
    assert command[-1] == str(tmp_path)
    trials = json.loads(kwargs["input"])
    assert len(trials) == 8
    assert all(set(row) == {"timing", "probes_ns"} for row in trials)


def test_repair_uses_identical_inputs_and_preserves_real_staleness():
    schedule = repair_plan(SUITE)
    inputs = adapter_inputs(schedule)
    assert len(inputs) == 12
    for offset in (0, 6):
        before, after, normal, blackout, delayed, obstacle = inputs[offset : offset + 6]
        assert before.stimulus == after.stimulus
        assert delayed.stimulus.timing == schedule.trials[offset].timing
        assert obstacle.stimulus.obstacle and not normal.stimulus.obstacle
        assert len(blackout.stimulus.timing.scans) == 1
    for trial, data in zip(schedule.trials, inputs, strict=True):
        assert set(data.payload()) == {"adapter", "timing", "probes_ns", "batches", "obstacle"}
        module = adapter_before if data.adapter == "before" else adapter_after
        instance = module.ScanAdapter()
        observed = tuple(
            (arrival, str(instance.forward(batch, int(stamp))))
            for (arrival, stamp), batch in zip(
                data.stimulus.timing.scans, data.stimulus.batches, strict=True
            )
        )
        assert observed == trial.timing.scans


def test_repair_rejects_substitution_and_guard_changes():
    schedule = repair_plan(SUITE)
    sources = {"before": "a" * 64, "after": "b" * 64}
    params = {
        "Guard.type": "circle",
        "Guard.action_type": "stop",
        "Guard.radius": 0.15,
        "Guard.min_points": 1,
        "polygons": ["Guard"],
    }
    template = example()[1][0]
    traces = tuple(
        template.model_copy(
            update={
                "params": params,
                "adapter": AdapterRecord(
                    revision=data.adapter,
                    source_sha256=sources[data.adapter],
                    stimulus_sha256=fingerprint(data.stimulus),
                ),
            }
        )
        for data in adapter_inputs(schedule)
    )
    check_adapters(schedule, traces, sources)
    for change, code in (
        ({"adapter": traces[0].adapter}, "adapter_mismatch"),
        ({"adapter": traces[3].adapter}, "adapter_mismatch"),
        ({"params": {**params, "Guard.radius": 0.01}}, "guard_changed"),
        ({"params": {**params, "source_timeout": 4.0}}, "guard_changed"),
    ):
        altered = traces[1].model_copy(update=change)
        with pytest.raises(InputError) as exc:
            check_adapters(schedule, (traces[0], altered, *traces[2:]), sources)
        assert exc.value.code == code


def example():
    folder = ROOT / "simulation"
    index = load_document(folder / "captures.json", CaptureIndex)
    report = review(PLAN, index, folder, McapReader())
    traces = []
    observations = []
    for trial, row, capture in zip(PLAN.trials, report.observations, index.captures, strict=True):
        # Normalize the public fixtures' shifted axes for the numerical check only.
        probes = tuple(
            p.model_copy(update={"tick_ns": str(int(p.tick_ns) - int(capture.shift_ns))})
            for p in row.probes
        )
        observations.append(row.model_copy(update={"probes": probes}))
        dt = trial.timing.tick_ms / 1000
        speed = probes[0].output.linear_x_m_s
        ticks = tuple(int(p.tick_ns) for p in probes)
        traces.append(
            MotionTrace(
                topics=index.topics,
                params={"use_sim_time": True, "source_timeout": int(trial.timing.timeout_ns) / 1e9},
                states=tuple(
                    (int(p.tick_ns), p.monitor.action_type, p.monitor.polygon_name) for p in probes
                ),
                x_m=(0.0, speed * dt, 2 * speed * dt),
                velocity_m_s=(speed, speed),
                probe_ns=ticks,
                finish_ns=ticks[1] + trial.timing.tick_ms * 1000000,
            )
        )
    return report.model_copy(update={"observations": tuple(observations)}), tuple(traces)


def test_synthetic_evidence_blocked():
    report, traces = example()
    with pytest.raises(InputError, match="external"):
        check_motion(PLAN, report, traces)


@pytest.mark.parametrize(
    "tamper",
    [
        {"x_m": (0.0, 0.0, 0.0)},
        {"probe_ns": (0, 1)},
        {"states": ()},
        {"params": {}},
        {"velocity_m_s": (0.0, 0.0), "x_m": (0.0, 0.0, 0.0)},
    ],
)
def test_motion_check_rejects_wrong_evidence(tamper):
    report, traces = example()
    test_input = report.model_copy(update={"origin": "external_simulation"})
    assert check_motion(PLAN, test_input, traces).displacement_mm == pytest.approx(
        [0, 4, 4, 0, 0, 8, 8, 0]
    )
    altered = traces[1].model_copy(update=tamper)
    with pytest.raises(InputError):
        check_motion(PLAN, test_input, (traces[0], altered, *traces[2:]))
