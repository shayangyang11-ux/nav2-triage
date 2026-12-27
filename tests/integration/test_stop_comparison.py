"""EA-012: check falsifiability, source isolation and simulated evidence requests."""

from itertools import combinations

import pytest

from evals.stop_compare import evaluate, subset
from evals.stop_view import render
from nav2_triage.adapters.models.stop import StopPlanner
from nav2_triage.application.stop_inquiry import Inquiry, Reading, investigate
from nav2_triage.diagnostics.stop_evidence import SOURCES, assess, compatible
from nav2_triage.harness.protocol import Citation, Collect, Submit


def incident(entry="fresh_changed"):
    states = ("blocked", "still", "invalid", "expired", entry)
    pairs = (("age_ns_1", "970000000"), ("age_ns_2", "980000000"), ("timeout_ns_1", "500000000"))
    age = (70, 80) if entry == "fresh_changed" else (970, 980)
    incoming = tuple((f"input_age_ns_{i}", str(a * 1000000)) for i, a in enumerate(age, 1))
    details = {"scan": pairs, "ingress": incoming, "motion": (("travel_um_1", "0"),)}
    return Inquiry(
        0,
        2400000000,
        tuple(
            Reading(k, v, "a" * 64, details.get(k, ()))
            for k, v in zip(SOURCES, states, strict=True)
        ),
    )


def test_indistinguishable_no_guess_and_recovery():
    one, two = incident(), incident("old_preserved")
    hidden = subset(one, {"ingress"})
    assert hidden == subset(two, {"ingress"})
    trace, assessment = investigate(hidden, StopPlanner())
    assert trace.accepted.kind == "collect" and assessment.required == ("ingress",)
    assert set(assessment.remaining) == {"stamp_changed", "already_old"}
    for case, expected in ((one, "stamp_changed"), (two, "already_old")):
        trace, decision = investigate(case, StopPlanner())
        assert decision.decision == expected
        assert trace.receipts[-1].tool == "ingress"
        assert trace.scope != hidden.scope and len(trace.accepted.citations) == 5
        assert not any(e.offered and "ingress" in e.offered for e in trace.events if e.step <= 3)


def test_conflict_cores_are_inclusion_minimal():
    facts = dict(command="blocked", motion="moving", monitor="invalid", scan="expired")
    cores = assess(facts).conflicts
    assert ("motion", "monitor") in cores and ("command", "motion") in cores
    for group in cores:
        assert not compatible({k: facts[k] for k in group})
        for keys in combinations(group, len(group) - 1):
            assert compatible({k: facts[k] for k in keys})
    with pytest.raises(ValueError, match="duplicate source"):
        Inquiry(0, 1, incident().readings * 2)


def test_citations_cannot_replace_missing_or_unchecked_evidence():
    class Guess(StopPlanner):
        def select(self, context):
            action = super().select(context)
            if isinstance(action, Collect):
                return Submit(kind="submit", verdict="stamp_changed", citations=action.citations)
            return action

    class Skip(StopPlanner):
        def select(self, context):
            if len(context.receipts) == 4:
                refs = tuple(
                    Citation(call_id=r.call_id, evidence_ids=r.result.evidence_ids)
                    for r in context.receipts
                )
                return Collect(kind="collect", need="collect_evidence", citations=refs)
            return super().select(context)

    for case, model in ((subset(incident(), {"ingress"}), Guess()), (incident(), Skip())):
        with pytest.raises(ValueError, match="correction_limit"):
            investigate(case, model)


def test_paired_report_and_missing_command_challenge():
    data = evaluate(
        [
            (incident(), {"recording_sha256": "a" * 64}, "batch", "original"),
            (incident("old_preserved"), {"recording_sha256": "b" * 64}, "batch", "delayed"),
        ]
    )
    assert data["indistinguishable_pairs"] == [[0, 1]]
    assert len(data["masks"]) == 20 and all(not v["errors"] for v in data["scores"].values())
    assert data["scores"]["planner"] == data["scores"]["cross_rule"]
    mixed = data["cases"][0]["partial_conflicts"]["command"]
    assert mixed["planner"] == mixed["cross_rule"] == "review_conflict"
    assert mixed["rule"] == "collect_evidence" and mixed["conflicts"] == (("motion", "monitor"),)
    assert not data["admission_eligible"]
    page = render(dict(data, public=None))
    assert "970 / 980" in page and "70 / 80" in page
