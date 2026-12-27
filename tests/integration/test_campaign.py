"""Offline checkpoint and feedback checks. No Gazebo, network or ROS."""

import json
import time
from threading import Event

import pytest
from pydantic import ValidationError

from nav2_triage.adapters.models.navigation import OfflinePlanner, RemotePlanner
from nav2_triage.adapters.storage.campaigns import CampaignStore
from nav2_triage.application.experiments.campaign import Campaign, Round, interpret, select_pair
from nav2_triage.application.experiments.dispatcher import Dispatcher
from nav2_triage.application.experiments.feedback import HypothesisReview
from nav2_triage.application.experiments.guidance import decide, observe
from nav2_triage.application.experiments.navigation import MissionReceipt, Segment
from nav2_triage.application.experiments.planner_evaluation import evaluate
from nav2_triage.application.ports import InputError
from nav2_triage.harness.protocol import Reply

HASH = "f" * 64


def pair():
    basis = HypothesisReview.model_validate(
        {
            "origin": "experiment_probe",
            "experiment_id": "a" * 32,
            "run_id": "b" * 32,
            "plan_sha256": HASH,
            "comparison_sha256": HASH,
            "patterns_sha256": HASH,
            "timeout_ns": "500000000",
            "assessment": "supported",
            "reason": "repeat_cleared",
            "next_check": "review_original",
            "adjusted_age_ns": "85000000",
            "offset_ns": "395000000",
            "anchor": {
                "event_ns": "1995000000",
                "monitor_id": HASH,
                "scan_id": "1" * 64,
                "previous_scan_id": "2" * 64,
                "observed_age_ns": "585000000",
                "scan_state": "stale",
                "history": "not_checked",
                "alignment_ns": "50000000",
            },
        }
    )
    return select_pair("c" * 32, basis, HASH)


def sample(attempt, delay, token):
    return Round(
        attempt=attempt,
        controls_sha256=HASH,
        receipt=MissionReceipt(
            plan_sha256=HASH,
            environment_sha256=HASH,
            params_sha256=HASH,
            recording_sha256=token * 64,
            paths=10,
            result=4,
            goal_error_m=0.1,
            status="passed",
            issues=(),
            segments=tuple(
                Segment(
                    phase=name,
                    start_ms=0,
                    end_ms=1700,
                    raw=17,
                    delivered=17,
                    headers=1,
                    requests=12,
                    responses=12,
                    travel_m=0.0,
                    reaction_ms=delay,
                    issues=(),
                )
                for name in ("freeze", "blackout")
            ),
        ),
    )


def test_feedback_requires_independent_controlled_observations():
    plan = pair()
    assert plan.thresholds_ms == (500, 800)
    a = sample(1, 550, "1")
    b = sample(1, 800, "2")
    assert interpret(plan, a, b).assessment == "consistent"
    assert interpret(plan, a, sample(1, 560, "3")).assessment == "conflict"
    changed = b.model_copy(update={"controls_sha256": "a" * 64})
    assert interpret(plan, a, changed).assessment == "inconclusive"
    with pytest.raises(InputError, match="independent"):
        interpret(plan, a, a)
    with pytest.raises(InputError, match="qualified"):
        select_pair(plan.case_id, plan.basis.model_copy(update={"timeout_ns": "450000000"}), HASH)


class Blocked:
    def __init__(self):
        self.entered = Event()
        self.calls = 0

    def digest(self):
        return HASH

    def execute(self, job, stop):
        self.calls += 1
        self.entered.set()
        assert stop.wait(3)
        raise InputError("operator_interrupt", "stop")


def until(store, state):
    for _ in range(250):
        job = store.read("a" * 32)
        if job and job.state == state:
            return job
        time.sleep(0.01)
    raise AssertionError(state)


def test_stale_tab_duplicate_approval_pause_and_cancel(tmp_path):
    store = CampaignStore(tmp_path / "jobs.sqlite")
    plan = pair()
    runner = Blocked()
    host = Dispatcher(store, runner)
    with host.serve():
        with pytest.raises(InputError, match="plan"):
            host.control(plan, "approve", "0" * 64, 0)
        host.control(plan, "approve", plan.digest(), 0)
        assert runner.entered.wait(2)
        job = host.control(plan, "approve", plan.digest(), 0)
        assert runner.calls == 1 and job.state == "running"
        with pytest.raises(InputError, match="Refresh"):
            host.control(plan, "cancel", plan.digest(), job.sequence - 1)
        host.control(plan, "pause", plan.digest(), job.sequence)
        paused = until(store, "paused")
        assert paused.attempts == (1, 0)
        host.control(plan, "resume", plan.digest(), paused.sequence)
        resumed = until(store, "running")
        host.control(plan, "cancel", plan.digest(), resumed.sequence)
        assert not until(store, "cancelled").rounds
        assert runner.calls == 2


@pytest.mark.parametrize(("tries", "state"), [(1, "paused"), (2, "failed")])
def test_owner_loss_does_not_launch_unattended(tmp_path, tries, state):
    store = CampaignStore(tmp_path / "jobs.sqlite")
    store.initialize()
    plan = pair()
    store.append(
        Campaign(
            plan=plan, plan_sha256=plan.digest(), state="running", sequence=1, attempts=(tries, 0)
        )
    )
    runner = Blocked()
    with Dispatcher(store, runner).serve():
        saved = until(store, state)
        assert saved.issue == "owner_lost" and saved.attempts == (tries, 0)
        assert runner.calls == 0


class Simulated:
    def __init__(self, regression=False):
        self.thresholds = []
        self.regression = regression

    def digest(self):
        return HASH

    def execute(self, job, stop):
        i = len(job.rounds)
        threshold = job.mission(i).timeout_ms
        self.thresholds.append(threshold)
        row = sample(1, threshold + 30, str(i + 1))
        return (
            row.model_copy(
                update={"receipt": row.receipt.model_copy(update={"status": "regression"})}
            )
            if self.regression
            else row
        )

    def verify(self, job, index):
        assert job.rounds[index].attempt == 1


def guided(planner):
    p = pair()
    return select_pair(p.case_id, p.basis, p.runner_sha256, planner.spec)


@pytest.mark.parametrize("provider", ["deepseek", "qwen"])
def test_guided_pair_uses_typed_model_decisions_with_bound_metering(
    tmp_path, monkeypatch, provider
):
    requests = []
    key = "private-test-value"

    def transport(profile, credential, body, timeout):
        assert credential == key and timeout == 12000
        assert key.encode() not in body and b"experiment_id" not in body and b"run_id" not in body
        assert HASH.encode() not in body and b"topic" not in body
        observation = json.loads(json.loads(body)["messages"][1]["content"])
        requests.append(observation)
        choice = ["test_delivery", "compare_alternate", "collect_transport"][len(requests) - 1]
        args = json.dumps({"choice": choice, "references": observation["references"]})
        return json.dumps(
            {
                "model": profile.model,
                "choices": [
                    {
                        "finish_reason": "tool_calls",
                        "message": {
                            "role": "assistant",
                            "content": "discard private text",
                            "tool_calls": [
                                {
                                    "type": "function",
                                    "function": {"name": "decide", "arguments": args},
                                }
                            ],
                        },
                    }
                ],
                "usage": {"prompt_tokens": 300, "completion_tokens": 20, "total_tokens": 320},
            }
        ).encode()

    planner = RemotePlanner(provider, transport)
    monkeypatch.setenv(planner.profile.key_variable, key)
    plan = guided(planner)
    runner = Simulated()
    store = CampaignStore(tmp_path / "campaign.sqlite")
    host = Dispatcher(store, runner, planner)
    with host.serve():
        with pytest.raises(InputError, match="Wrong approval"):
            host.control(plan, "approve", plan.digest(), 0)
        with pytest.raises(InputError, match="Check simulation"):
            host.control(plan, "guide", pair().digest(), 0)
        assert not requests
        host.control(plan, "guide", plan.digest(), 0)
        job = until(store, "completed")
        assert runner.thresholds == [500, 700] and job.finding.assessment == "consistent"
        assert [len(r["measurements"]) for r in requests] == [0, 1, 2]
        assert requests[-1]["outcome"] == "consistent"
        assert sum(step.charged_microcny for step in job.decisions) == 2280
        assert "private" not in job.model_dump_json()
        assert host.control(plan, "guide", plan.digest(), 0) == job and len(requests) == 3
        altered = json.loads(job.model_dump_json())
        altered["decisions"][1]["observation"]["age_ms"] = 1
        with pytest.raises(ValidationError):
            Campaign.model_validate_json(json.dumps(altered))


def test_regression_stops_before_second_mission(tmp_path):
    store = CampaignStore(tmp_path / "campaign.sqlite")
    planner = OfflinePlanner()
    plan = guided(planner)
    runner = Simulated(True)
    host = Dispatcher(store, runner, planner)
    with host.serve():
        host.control(plan, "guide", plan.digest(), 0)
        stopped = until(store, "needs_evidence")
        assert runner.thresholds == [500] and stopped.finding is None
        assert stopped.decisions[-1].selection.choice == "inspect_motion"
        assert store.active() == []


@pytest.mark.parametrize(
    "content",
    [
        '{"choice":"test_stamp","references":[2]}',
        '{"choice":"test_stamp","references":[1],"cmd":"ignored"}',
        '{"choice":"test_stamp","choice":"compare_default","references":[1]}',
        '{"choice":"compare_default","references":[1]}',
    ],
)
def test_invalid_choice_cannot_dispatch(tmp_path, content):
    class Invalid(OfflinePlanner):
        def respond(self, obs):
            return Reply(content=content, usage=None)

    runner = Simulated()
    store = CampaignStore(tmp_path / "campaign.sqlite")
    planner = Invalid()
    plan = guided(planner)
    host = Dispatcher(store, runner, planner)
    with host.serve():
        host.control(plan, "guide", plan.digest(), 0)
        job = until(store, "failed")
        assert job.issue == "invalid_decision" and runner.thresholds == []
        assert "ignored" not in job.model_dump_json()


def test_cloud_unknown_response_reserved_once_and_crash_is_terminal(tmp_path, monkeypatch):
    calls = []
    planner = RemotePlanner("qwen", lambda *a: calls.append(1) or b"{}")
    monkeypatch.setenv(planner.profile.key_variable, "private-test-value")
    plan = guided(planner)
    obs = observe(plan.basis, plan.thresholds_ms, (), ())
    event = decide(planner, obs, ())
    assert event.charged_microcny == 10240 and event.issue == "provider_protocol"
    assert decide(planner, obs, (event,) * 3).issue == "provider_quota"
    store = CampaignStore(tmp_path / "jobs.sqlite")
    store.initialize()
    store.append(
        Campaign(
            plan=plan,
            plan_sha256=plan.digest(),
            state="planning",
            sequence=1,
            pending_microcny=10240,
        )
    )
    with Dispatcher(store, Simulated(), planner).serve():
        assert until(store, "failed").issue == "decision_unsettled"
        assert store.read(plan.basis.experiment_id).pending_microcny == 10240
        assert calls == [1]


def test_cancellation_during_inference_cannot_launch(tmp_path):
    entered = Event()
    release = Event()

    class Waiting(OfflinePlanner):
        def respond(self, obs):
            entered.set()
            release.wait(3)
            return super().respond(obs)

    runner = Simulated()
    store = CampaignStore(tmp_path / "campaign.sqlite")
    planner = Waiting()
    plan = guided(planner)
    host = Dispatcher(store, runner, planner)
    with host.serve():
        host.control(plan, "guide", plan.digest(), 0)
        assert entered.wait(2)
        planning = until(store, "planning")
        assert host.control(plan, "cancel", plan.digest(), planning.sequence).state == "cancelling"
        release.set()
        assert until(store, "cancelled").attempts == (0, 0)
        assert not runner.thresholds


def test_preflight_request_stops_before_baseline(tmp_path):
    class Collect(OfflinePlanner):
        def respond(self, obs):
            return Reply(content='{"choice":"collect_transport","references":[1]}', usage=None)

    runner = Simulated()
    store = CampaignStore(tmp_path / "campaign.sqlite")
    planner = Collect()
    plan = guided(planner)
    host = Dispatcher(store, runner, planner)
    with host.serve():
        host.control(plan, "guide", plan.digest(), 0)
        stopped = until(store, "needs_evidence")
        assert not stopped.rounds and stopped.decisions[0].selection.choice == "collect_transport"
        assert not runner.thresholds


def recorded_pair(delay=800, regression=False):
    plan = pair()
    a, b = sample(1, 520, "1"), sample(1, delay, "2")
    if regression:
        a = a.model_copy(update={"receipt": a.receipt.model_copy(update={"status": "regression"})})
    return Campaign(
        plan=plan,
        plan_sha256=plan.digest(),
        sequence=4,
        state="completed",
        attempts=(1, 1),
        rounds=(a, b),
        finding=interpret(plan, a, b),
    )


def test_replay_conflict_and_failed_baseline():
    conflict = evaluate(recorded_pair(560), OfflinePlanner())
    assert conflict.followup_match and conflict.steps[-1].selection.choice == "inspect_sources"
    assert [len(s.observation.measurements) for s in conflict.steps] == [0, 1, 2]
    stopped = evaluate(recorded_pair(regression=True), OfflinePlanner())
    assert stopped.outcome == "needs_evidence" and stopped.followup_match is None
    assert stopped.regression_rounds == stopped.replayed_rounds == 1
    assert stopped.proposed_ms == (500,)


def test_replay_does_not_substitute_recorded_default_for_missing_alternative():
    class Alternative(OfflinePlanner):
        def respond(self, obs):
            if obs.phase == "contrast":
                return Reply(
                    content='{"choice":"compare_alternate","references":[1,2]}', usage=None
                )
            return super().respond(obs)

    result = evaluate(recorded_pair(), Alternative())
    assert result.outcome == "uncovered" and result.proposed_ms == (500, 700)
    assert len(result.steps) == 2 and result.replayed_rounds == 1


def test_replay_bad_references_and_missing_metering(monkeypatch):
    class Invalid(OfflinePlanner):
        def respond(self, obs):
            return Reply(content='{"choice":"test_stamp","references":[2]}', usage=None)

    row = evaluate(recorded_pair(), Invalid())
    assert row.invalid_decisions == 1 and not row.replayed_rounds
    assert row.outcome == "failed" and row.hypothesis_match is None
    remote = RemotePlanner("deepseek", lambda *args: b"{}")
    monkeypatch.setenv(remote.profile.key_variable, "dummy-local-test")
    row = evaluate(recorded_pair(), remote)
    assert row.estimated_microcny is None and row.unmetered_reserve_microcny == 10240
    assert len(row.steps) == 1 and row.outcome == "failed"
