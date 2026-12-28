"""Exercise the shipped numerical process and short transactional lifecycle."""

import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from random import Random

import pytest
from pydantic import ValidationError

from nav2_triage.adapters.experiments import local
from nav2_triage.adapters.experiments.timing_worker import compute
from nav2_triage.adapters.storage.experiments import ExperimentStore
from nav2_triage.application.experiments.comparison import compare
from nav2_triage.application.experiments.contracts import (
    ExperimentRequest,
    TimingInput,
    TimingResult,
)
from nav2_triage.application.experiments.feedback import analyze
from nav2_triage.application.experiments.patterns import patterns
from nav2_triage.application.experiments.prepare import prepare
from nav2_triage.application.experiments.review import (
    check_environment,
    experiment_registry,
    review,
)
from nav2_triage.application.experiments.runtime import (
    Experiments,
    WorkerFailure,
    available_operations,
)
from nav2_triage.application.inspect import load_document
from nav2_triage.application.ports import InputError
from nav2_triage.application.storage import StoreError
from nav2_triage.bootstrap import local_runtime, main
from nav2_triage.domain.collector import fingerprint
from nav2_triage.domain.incident import Window
from nav2_triage.harness.policy import Halt
from nav2_triage.harness.protocol import Inspect
from nav2_triage.interfaces.experiment_report import save_experiment
from scripts.accept_capture import run


@pytest.fixture(scope="module")
def frozen(tmp_path_factory):
    folder = tmp_path_factory.mktemp("timing") / "demo"
    facts = run(folder)
    assert facts["timing"]["recent_arrival_stale_ticks"] == 49 and facts["eligible"] == 0
    request = load_document(folder / "experiment-request.json", ExperimentRequest)
    rt = local_runtime(folder / "workbench.sqlite")

    def compile_plan(req):
        return prepare(req, rt.bench, rt.archive(None), local.LocalTiming().engine())

    with pytest.raises(InputError, match="Case changed"):
        compile_plan(request.model_copy(update={"version": 1}))
    with pytest.raises(InputError, match="latest investigation"):
        compile_plan(request.model_copy(update={"run_id": "0" * 32}))
    with pytest.raises(ValidationError):
        ExperimentRequest.model_validate_json(
            json.dumps(request.model_dump() | {"command": "external"})
        )
    return compile_plan(request)


@pytest.fixture
def runtime(tmp_path):
    return Experiments(ExperimentStore(tmp_path / "experiments.sqlite"), local.LocalTiming())


def test_committed_outcome_and_deliberate_corruption(runtime, frozen, tmp_path):
    job = runtime.submit("one", frozen)
    assert runtime.ledger.pending() == (job,)
    assert runtime.submit("one", frozen) == job
    changed = frozen.plan.model_copy(update={"revision_id": "0" * 32})
    with pytest.raises(InputError, match="another plan"):
        runtime.submit("one", frozen.model_copy(update={"plan": changed}))
    receipt = runtime.run(job.experiment_id)
    assert receipt.status == "completed" and receipt.attempts == 1
    assert runtime.ledger.pending() == ()
    assert runtime.cancel(job.experiment_id) == runtime.run(job.experiment_id) == receipt
    target = tmp_path / "plot.html"
    save_experiment(target, receipt, frozen.timing)
    assert "49 / 81" in target.read_text(encoding="utf-8")
    with pytest.raises(InputError, match="overwrite"):
        save_experiment(target, receipt, frozen.timing)
    with closing(sqlite3.connect(runtime.ledger.path)) as db:
        db.execute("UPDATE experiments SET frozen='{}'")
        db.commit()
    with pytest.raises(StoreError, match="inconsistent"):
        runtime.status(job.experiment_id)


def test_comparison_is_bound_to_the_original_receipt(runtime, frozen):
    job = runtime.submit("controls", frozen)
    with pytest.raises(InputError, match="completed"):
        compare(job, frozen.timing)
    completed = runtime.run(job.experiment_id)
    data = frozen.timing
    comparison = compare(completed, data)
    assert comparison.baseline == completed.result
    assert comparison.repeated_scans == 9
    assert comparison.candidate.max_age_ns == "160000000"
    assert comparison.blackout.first_stale_ns == "2110000000"
    assert comparison == compare(*_read_comparison(runtime, job.experiment_id))
    assert runtime.status(job.experiment_id) == completed
    with pytest.raises(InputError, match="differs"):
        compare(completed, data.model_copy(update={"scans": data.scans[1:]}))
    with pytest.raises(StoreError, match="blocked"):
        review(frozen, completed, allow=lambda name, scope: name != "inspect_repeat_control")
    with pytest.raises(StoreError, match="blocked"):
        review(frozen, completed, allow=lambda name, scope: name != "inspect_timing_patterns")
    with pytest.raises(InputError, match="completed"):
        patterns(job, data)
    with pytest.raises(InputError, match="differs"):
        patterns(completed, data.model_copy(update={"scans": data.scans[1:]}))
    snapshot = review(frozen, completed)
    summary = snapshot.results["inspect_timing_patterns"]
    assert summary.get("root_cause_verified") == "no"
    assert summary.get("repeated_header") == "49"
    assert "offset_ns" not in summary.model_dump_json()
    assert snapshot.results["inspect_repeat_control"].get("repair_verified") == "no"
    assert all(t.permission == "read_snapshot" for t in snapshot.tools)


@pytest.mark.parametrize(
    ("name", "origin", "status"),
    [
        ("stale", "investigation_lead", "supported"),
        ("tf", "experiment_probe", "conflict"),
    ],
)
def test_from_archived_investigation(tmp_path, name, origin, status):
    path = tmp_path / "workbench.sqlite"
    rt = local_runtime(path)
    with rt.queue.owner(False):
        case = rt.bench.create(
            Path(__file__).resolve().parents[2] / "examples" / "investigation" / f"{name}.json",
            name,
        )
        rt.queue.admit("start", case.revisions[0].revision_id, 1, "original", None)
        rt.execute(rt.queue.claim())
        detail = rt.queue.detail(case.case_id)
        req = ExperimentRequest(
            schema_version="experiment-request/v1",
            template="scan_freshness/v1",
            case_id=case.case_id,
            version=detail.case.version,
            run_id=detail.selected_run_id,
        )
        frozen = prepare(req, rt.bench, rt.archive(None), rt.experiments.runner.engine())
        job = rt.experiments.run(rt.experiments.submit("bound", frozen).experiment_id)
        result = analyze(job, frozen.timing).feedback
        assert (result.origin, result.assessment) == (origin, status)
        assert rt.queue.detail(case.case_id).case == detail.case
    restored = local_runtime(path)
    assert analyze(*_read_comparison(restored.experiments, job.experiment_id)).feedback == result


def test_feedback_is_bound_replayable_and_private(frozen, runtime):
    job = runtime.submit("feedback", frozen)
    with pytest.raises(InputError, match="completed"):
        analyze(job, frozen.timing)
    completed = runtime.run(job.experiment_id)
    result = analyze(completed, frozen.timing)
    anchor = result.feedback.anchor
    assert anchor and result.feedback.comparison_sha256 == fingerprint(result.comparison)
    assert result.feedback.patterns_sha256 == fingerprint(result.profile)
    with pytest.raises(StoreError, match="blocked"):
        review(frozen, completed, allow=lambda name, s: name != "inspect_hypothesis_review")
    snapshot = review(frozen, completed)
    tool = snapshot.results["inspect_hypothesis_review"]
    assert tool.get("assessment") == result.feedback.assessment
    assert tool.get("root_cause_verified") == "no"
    assert all(
        ref not in snapshot.model_dump_json()
        for ref in (anchor.monitor_id, anchor.scan_id, anchor.previous_scan_id)
    )
    with pytest.raises(ValidationError, match="Monitor event"):
        bad = frozen.model_dump()
        bad["plan"]["anchor"]["observed_age_ns"] = "600000000"
        type(frozen).model_validate(bad)
    assert analyze(*_read_comparison(runtime, job.experiment_id)) == result
    assert runtime.run(job.experiment_id) == completed
    assert runtime.ledger.pending() == ()


def test_feedback_without_anchor_keeps_legacy_digest(runtime, frozen):
    plan = frozen.plan.model_copy(update={"anchor": None})
    assert "anchor" not in plan.model_dump()
    legacy = frozen.model_copy(update={"plan": plan})
    result = runtime.run(runtime.submit("legacy", legacy).experiment_id)
    feedback = analyze(result, legacy.timing).feedback
    assert feedback.assessment == "insufficient" and feedback.reason == "no_anchor"
    assert feedback.anchor is None and feedback.adjusted_age_ns is None


@pytest.mark.parametrize(
    ("pairs", "at", "state", "end", "status", "reason"),
    [
        (
            [(100, 100), (120, 100), (140, 100), (160, 100)],
            135,
            "stale",
            161,
            "supported",
            "repeat_cleared",
        ),
        (
            [(100, 100), (120, 100), (140, 100), (160, 100)],
            125,
            "stale",
            161,
            "insufficient",
            "grid_missed_event",
        ),
        (
            [(100, 100), (120, 100), (140, 100), (160, 100)],
            115,
            "fresh",
            161,
            "conflict",
            "event_fresh",
        ),
        (
            [(100, 100), (120, 100), (140, 100), (160, 100)],
            135,
            "uncertain",
            161,
            "insufficient",
            "uncertain_observation",
        ),
        ([(100, 100), (130, 105), (150, 125)], 135, "stale", 161, "conflict", "header_advanced"),
        ([(100, 100), (120, 100)], 135, "stale", 161, "partial", "mixed_window"),
        ([(100, 70), (120, 70)], 135, "stale", 161, "partial", "residual_timeout"),
        ([(100, 95), (120, 95)], 135, "stale", 161, "partial", "near_threshold"),
        ([(100, 100), (120, 90)], 135, "stale", 161, "insufficient", "clock_regression"),
        ([(80, 80), (100, 80)], 115, "stale", 121, "insufficient", "unverified_control"),
        ([(100, 70)], 115, "stale", 161, "insufficient", "missing_history"),
    ],
)
def test_event_feedback_cases(frozen, runtime, pairs, at, state, end, status, reason):
    def ns(ms):
        return str(ms * 1_000_000)

    data = TimingInput(
        window=Window(start_ns=ns(100), end_ns=ns(end)),
        tick_ms=10,
        timeout_ns=ns(20),
        scans=tuple((ns(t), ns(h)) for t, h in pairs),
    )
    prior = [h for t, h in pairs if t < at]
    anchor = frozen.plan.anchor.model_copy(
        update={
            "event_ns": ns(at),
            "scan_state": state,
            "alignment_ns": ns(1),
            "observed_age_ns": ns(at - prior[-1]),
            "previous_scan_id": frozen.plan.anchor.previous_scan_id if len(prior) > 1 else None,
        }
    )
    plan = frozen.plan.model_copy(
        update={
            "anchor": anchor,
            "window": data.window,
            "timeout_ns": data.timeout_ns,
            "scan_count": len(pairs),
            "timing_sha256": fingerprint(data),
        }
    )
    trial = type(frozen)(plan=plan, timing=data)
    job = runtime.run(runtime.submit("event", trial).experiment_id)
    answer = analyze(job, data).feedback
    assert (answer.assessment, answer.reason) == (status, reason)
    assert answer.stop == "await_operator" and not answer.root_cause_verified


def _read_comparison(runtime, identity):
    job, frozen = runtime.ledger.read(identity)
    return job, frozen.timing


@pytest.mark.parametrize(
    ("pairs", "end", "finding", "remaining"),
    [
        ([(100, 100), (120, 120), (140, 140)], 161, "not_reproduced", 0),
        ([(100, 100)], 161, "no_repeat", 4),
        ([(100, 100), (120, 100)], 161, "partial", 2),
        ([(100, 100), (120, 100), (140, 100)], 161, "cleared", 0),
        ([(100, 70), (120, 70)], 161, "unchanged", 7),
        ([(80, 80), (100, 80)], 121, "short_window", 0),
        ([(100, 100), (120, 100), (140, 110)], 161, "clock_regression", 3),
    ],
)
def test_repeat_controls(frozen, runtime, pairs, end, finding, remaining):
    def ns(ms):
        return str(ms * 1_000_000)

    data = TimingInput(
        window=Window(start_ns=ns(100), end_ns=ns(end)),
        tick_ms=10,
        timeout_ns=ns(20),
        scans=tuple((ns(a), ns(h)) for a, h in pairs),
    )
    plan = frozen.plan.model_copy(
        update={
            "anchor": None,
            "window": data.window,
            "timeout_ns": data.timeout_ns,
            "scan_count": len(pairs),
            "timing_sha256": fingerprint(data),
        }
    )
    trial = frozen.model_copy(update={"plan": plan, "timing": data})
    job = runtime.run(runtime.submit("grid", trial).experiment_id)
    control = compare(job, data)
    assert control.finding == finding
    assert control.normal.stale_ticks == 0
    assert control.candidate.stale_ticks == remaining
    assert control.blackout.stale_ticks == (4 if end == 161 else 0)
    assert control.candidate.arrival_gap_ticks == control.baseline.arrival_gap_ticks


def test_cli_control_uses_the_reviewed_receipt(runtime, frozen, monkeypatch, capsys):
    job = runtime.submit("cli", frozen)
    capsys.readouterr()

    def invoke(operation, *options):
        argv = [
            "nav2-triage",
            "experiment",
            operation,
            job.experiment_id,
            "--ledger",
            str(runtime.ledger.path),
            "--json",
            *options,
        ]
        monkeypatch.setattr(sys, "argv", argv)
        code = main()
        output = capsys.readouterr()
        assert not output.err
        return code, json.loads(output.out)

    _, snapshot = invoke("status")
    plan = ("--expect-plan", snapshot["plan_sha256"])
    sequence = ("--expect-sequence", str(len(snapshot["events"])))
    assert invoke("run", *sequence)[1]["code"] == "usage"
    for op in ("cancel", "recover", "run"):
        code, failure = invoke(op, "--expect-plan", "0" * 64, *sequence)
        assert code == 2 and failure["code"] == "plan_changed"
        code, failure = invoke(op, *plan, "--expect-sequence", "2")
        assert code == 2 and failure["code"] == "stale_experiment"
    assert runtime.status(job.experiment_id) == job
    assert invoke("cancel", *plan, *sequence)[1]["status"] == "cancelled"
    assert invoke("run", *plan, *sequence)[1]["code"] == "stale_experiment"
    assert invoke("run")[1]["attempts"] == 0


def test_interrupted_at_limit_only_offers_cancel(runtime, frozen, monkeypatch):
    job = runtime.submit("attempts", frozen)

    def interrupt(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(runtime.runner, "execute", interrupt)
    for operation in ("run", "resume"):
        assert operation in available_operations(job)
        job = runtime.act(
            job.experiment_id, operation, sequence=len(job.events), digest=job.plan_sha256
        )
        assert job.status == "interrupted"
    assert available_operations(job) == ("cancel",)
    with pytest.raises(InputError) as rejected:
        runtime.run(job.experiment_id, resume=True)
    assert rejected.value.code == "attempt_limit"
    assert not available_operations(runtime.cancel(job.experiment_id))


def test_reconcile_does_not_dispatch_or_steal_live_owner(runtime, frozen, monkeypatch):
    identity = runtime.submit("restart", frozen).experiment_id

    def crash(data, cancelled, *, expected):
        with pytest.raises(StoreError, match="owns"):
            runtime.recover(identity)
        raise SystemExit(1)

    with monkeypatch.context() as m:
        m.setattr(runtime.runner, "execute", crash)
        with pytest.raises(SystemExit):
            runtime.run(identity)
    assert runtime.status(identity).status == "running"
    with pytest.raises(InputError, match="Recover"):
        runtime.run(identity)
    assert runtime.recover(identity).status == "interrupted"
    with pytest.raises(InputError, match="resume"):
        runtime.run(identity)
    receipt = runtime.run(identity, resume=True)
    assert receipt.status == "completed" and receipt.attempts == 2
    assert [e.status for e in receipt.events] == [
        "queued",
        "running",
        "interrupted",
        "running",
        "completed",
    ]


def test_cancellation_commit_wins_even_with_output(runtime, frozen, monkeypatch):
    first = runtime.submit("first", frozen).experiment_id
    assert runtime.cancel(first).status == "cancelled"
    assert runtime.run(first).attempts == 0
    identity = runtime.submit("second", frozen).experiment_id

    def late(data, cancelled, *, expected):
        assert runtime.cancel(identity).status == "cancelling" and cancelled()
        return TimingResult.model_validate(compute(data.model_dump()))

    monkeypatch.setattr(runtime.runner, "execute", late)
    receipt = runtime.run(identity)
    assert receipt.status == "cancelled" and receipt.result is None


def test_deadline_and_engine_drift(runtime, frozen, monkeypatch):
    identity = runtime.submit("timeout", frozen).experiment_id
    monkeypatch.setattr(local, "TIME_LIMIT_MS", 0)
    assert runtime.run(identity).status == "timed_out"
    second = runtime.submit("changed", frozen).experiment_id
    engine = runtime.runner.engine().model_copy(update={"worker_sha256": "a" * 64})
    monkeypatch.setattr(runtime.runner, "engine", lambda: engine)
    job = runtime.run(second)
    assert job.events[-1].issue == "engine_changed" and job.attempts == 0


def test_fail_closed_on_wrong_result(runtime, frozen, monkeypatch):
    identity = runtime.submit("wrong", frozen).experiment_id

    def incorrect(data, cancelled, *, expected):
        result = TimingResult.model_validate(compute(data.model_dump()))
        return result.model_copy(update={"max_age_ns": "1"})

    monkeypatch.setattr(runtime.runner, "execute", incorrect)
    job = runtime.run(identity)
    assert job.status == "failed" and job.events[-1].issue == "invalid_output"

    def failed(data, cancelled, *, expected):
        raise WorkerFailure("worker_error")

    monkeypatch.setattr(runtime.runner, "execute", failed)
    assert runtime.run(runtime.submit("crash", frozen).experiment_id).status == "failed"


def test_arrival_gap_equality_and_invalid_history():
    data = TimingInput(
        window=Window(start_ns="100000000", end_ns="150000000"),
        tick_ms=10,
        timeout_ns="10000000",
        scans=(("100000000", "100000000"), ("130000000", "100000000")),
    )
    result = local.LocalTiming().execute(data, lambda: False)
    assert result.matches(data) and result.first_stale_ns == "120000000"
    assert result.arrival_gap_ticks == 1 and result.recent_arrival_stale_ticks == 2
    for bad in (
        {"scans": data.scans * 2},
        {"timeout_ns": "0"},
        {"scans": (("100", "101"),)},
        {"window": Window(start_ns="1", end_ns="9000000000000"), "scans": (("1", "1"),)},
    ):
        with pytest.raises(ValidationError):
            TimingInput.model_validate(data.model_dump() | bad)


def test_interval_verifier_agrees_on_irregular_samples():
    rng = Random(14)
    for _ in range(80):
        arrivals = sorted(rng.sample(range(1, 1000), 40))
        timing = TimingInput(
            window=Window(start_ns="500000000", end_ns="1000000000"),
            tick_ms=rng.choice([10, 20, 50]),
            timeout_ns=str(rng.randint(1, 200) * 1000000),
            scans=tuple((str(t * 1000000), str(rng.randint(1, t) * 1000000)) for t in arrivals),
        )
        assert TimingResult.model_validate(compute(timing.model_dump())).matches(timing)


def test_proposal_is_read_only_scoped_and_pinned(runtime, frozen):
    proposal = review(frozen)
    assert not runtime.ledger.path.exists()
    assert proposal.results["inspect_execution_limits"].get("dispatch") == "operator_only"
    assert all(t.permission == "read_snapshot" for t in proposal.tools)
    assert all(
        value not in proposal.model_dump_json()
        for value in (
            frozen.plan.request.case_id,
            frozen.plan.request.run_id,
            frozen.plan.recording_sha256,
            frozen.plan.engine.worker_sha256,
        )
    )
    with pytest.raises(StoreError, match="blocked"):
        review(frozen, allow=lambda name, scope: False)
    with pytest.raises(InputError, match="Preview"):
        runtime.submit("preview", frozen, expected_plan="e" * 64)
    assert not runtime.ledger.path.exists()
    queued = runtime.submit("preview", frozen, expected_plan=proposal.plan_sha256)
    scope, registry = experiment_registry(frozen)
    new_scope, _ = experiment_registry(frozen, queued)
    assert scope != new_scope
    for name, arguments, error in [
        ("run_experiment", scope, "tool_denied"),
        ("preview_scan_freshness", new_scope, "scope_denied"),
    ]:
        with pytest.raises(Halt, match=error):
            registry.resolve(
                Inspect(kind="inspect", tool=name, arguments=arguments),
                scope,
                registry.specs,
                lambda *_: True,
            )
    assert review(frozen, queued).results["inspect_timing_result"].get("state") == "queued"
    other = queued.model_copy(update={"plan": queued.plan.model_copy(update={"scan_count": 19})})
    with pytest.raises(InputError, match="differ"):
        review(frozen, other)


def test_environment_check_and_second_lock_check(runtime, frozen, monkeypatch):
    monkeypatch.delenv("PROCESSOR_ARCHITECTURE", raising=False)
    monkeypatch.delenv("PROCESSOR_ARCHITEW6432", raising=False)
    assert runtime.runner.engine() == frozen.plan.engine
    assert check_environment(runtime.runner).verified
    engine = frozen.plan.engine
    assert engine.sandbox and not engine.sandbox.network_isolated
    other = engine.sandbox.model_copy(update={"interpreter_sha256": "0" * 64})
    with pytest.raises(WorkerFailure, match="engine_changed"):
        runtime.runner.execute(
            frozen.timing, lambda: False, expected=engine.model_copy(update={"sandbox": other})
        )


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Job Object")
def test_windows_reaps_live_child_when_last_job_handle_closes():
    # Only the disposable sleeper created by this test belongs to the job.
    with subprocess.Popen(
        [str(local._PYTHON), "-I", "-S", "-B", "-c", "import time; time.sleep(20)"]
    ) as proc:
        try:
            with local.job_limits(proc.pid, 128, 2):
                with pytest.raises(subprocess.TimeoutExpired):
                    proc.wait(timeout=0.15)
            # A job close may produce exit code zero. Check lifetime, not exit code.
            proc.wait(timeout=3)
        finally:
            if proc.poll() is None:
                proc.kill()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Job Object")
def test_job_assignment_failure_blocks_all_input(runtime, frozen, monkeypatch):
    def denied(*args):
        raise OSError("test assignment refused")

    def unexpected(*args):
        pytest.fail("Input sent without process limits")

    monkeypatch.setattr(local, "job_limits", denied)
    monkeypatch.setattr(local, "_write", unexpected)
    identity = runtime.submit("guard", frozen).experiment_id
    outcome = runtime.run(identity)
    assert outcome.status == "failed" and outcome.events[-1].issue == "sandbox_unavailable"
    assert not check_environment(runtime.runner).verified
