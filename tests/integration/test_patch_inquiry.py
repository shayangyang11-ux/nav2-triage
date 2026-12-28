"""Source cues select an order only. Evidence, controls and replays remain mandatory."""

from dataclasses import replace

import pytest

from evals.patch_inquiry import evaluate
from evals.patch_inquiry_view import render
from nav2_triage.adapters.experiments.local import LocalTiming
from nav2_triage.adapters.experiments.timing_worker import compute
from nav2_triage.adapters.models.patch_inquiry import PatchPlanner
from nav2_triage.application.experiments.contracts import TimingResult
from nav2_triage.application.experiments.patch_inquiry import investigate, prepare
from nav2_triage.diagnostics.stamp_delta import inspect_change
from nav2_triage.harness.protocol import Citation, Submit
from scripts.engineering_catalog import demo_catalog
from scripts.jazzy_bench.bridge_profile import trusted_sources
from scripts.jazzy_bench.bridge_versions import candidate_source


class Kernel:
    def __init__(self):
        self.engine_id = LocalTiming().engine()
        self.calls = []

    def engine(self):
        return self.engine_id

    def execute(self, data, cancelled, *, expected):
        assert expected == self.engine_id and not cancelled()
        self.calls.append(data)
        return TimingResult.model_validate(compute(data.model_dump()))


@pytest.fixture(scope="module")
def catalog():
    return demo_catalog()


def review(catalog):
    version = next(v for v in catalog.versions if v.gate.request.candidate.name == "retime_v2")
    return prepare(
        catalog.case, version, trusted_sources()["bridge_after.py"], candidate_source("retime_v2")
    )


def test_held_protection_and_two_different_failures(catalog):
    kernel = Kernel()
    result = evaluate(catalog, kernel)
    rows = {r["candidate"]["name"]: r for r in result["versions"]}
    assert rows["retime_v2"]["decision"] == "missed_stop"
    assert rows["freeze_v2"]["decision"] == "false_stop"
    assert rows["relay_v2"]["decision"] == "no_regression_observed"
    assert not result["deployment_authorized"] and len(kernel.calls) == 8
    for published, restored in zip(kernel.calls[::2], kernel.calls[1::2], strict=True):
        assert published != restored
        assert published.model_copy(update={"scans": restored.scans}) == restored
        assert published.scans[0][0] == restored.scans[0][0]
    page = render(result)
    assert "585 / 595" in page and "285 / 295" in page and "retime_v2" in page


def test_no_source_execution_or_hardcoded_file_names():
    source = b"""raise RuntimeError()
def forward(self, laser):
    time_value = laser.header.stamp
    if self.late:
        time_value.sec, time_value.nanosec = (5, 0)
"""
    cue = inspect_change(b"", source)
    assert cue.conditional == cue.writes == (5,)
    assert not inspect_change(source, source + b"# msg.header.stamp = x").writes


def test_wrong_source_hint_cannot_hide_regression(catalog):
    original = review(catalog)
    case = replace(original, cue=replace(original.cue, conditional=()))
    trace, answer = investigate(case, PatchPlanner(), Kernel())
    assert trace.receipts[1].tool == "recovery" and answer == "missed_stop"
    a, b = case.old_frames
    changed = replace(b, published_stamp=b.input_stamp, stopped=(True, True))
    _, answer = investigate(replace(case, old_frames=(a, changed)), PatchPlanner(), Kernel())
    assert answer == "review_conflict"


def test_source_identity_and_unverified_worker(catalog):
    with pytest.raises(ValueError, match="Unbound"):
        prepare(catalog.case, catalog.versions[0], b"other", b"source")

    class Wrong(Kernel):
        def execute(self, *args, **kwargs):
            result = super().execute(*args, **kwargs)
            return result.model_copy(update={"stale_ticks": 1})

    with pytest.raises(ValueError, match="failed"):
        investigate(review(catalog), PatchPlanner(), Wrong())


def test_shortcut_with_all_existing_citations_rejected(catalog):
    class Shortcut(PatchPlanner):
        def select(self, context):
            if len(context.receipts) == 3:
                return Submit(
                    kind="submit",
                    verdict="missed_stop",
                    citations=tuple(
                        Citation(call_id=r.call_id, evidence_ids=r.result.evidence_ids)
                        for r in context.receipts
                    ),
                )
            return super().select(context)

    with pytest.raises(ValueError, match="correction_limit"):
        investigate(review(catalog), Shortcut(), Kernel())
