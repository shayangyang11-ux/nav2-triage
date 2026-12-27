"""Independent site gates and disposable delivery drills. No field claims."""

import json
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from nav2_triage.application.inspect import load_document
from nav2_triage.application.workbench.acceptance import SitePlan, SiteReview, Trial, assess_site
from nav2_triage.bootstrap import local_runtime
from nav2_triage.domain.verdict import Decision
from nav2_triage.interfaces.site_report import render_site
from scripts.accept_capture import run


def test_delivered_capture_drill_and_stale_evidence(tmp_path):
    folder = tmp_path / "demo"
    assert run(folder)["eligible"] == 0
    plan = load_document(folder / "site-plan.json", SitePlan)
    rt = local_runtime(folder / "workbench.sqlite")

    def inspect(p):
        return assess_site(p, rt.bench, rt.archive(None))

    original = inspect(plan)
    assert original == load_document(folder / "site-review.json", SiteReview)
    assert "离线回放" in render_site(original)
    trial = plan.trials[0]
    with pytest.raises(ValidationError, match="independent"):
        SitePlan.model_validate_json(
            json.dumps(
                plan.model_dump(mode="json") | {"trials": [trial.model_dump(mode="json")] * 2}
            )
        )
    for change, expected in [
        ({"version": 1}, "stale_case"),
        ({"run_id": "0" * 32}, "not_latest_run"),
        ({"case_id": "0" * 32}, "unknown_case"),
        ({"expected_boundary": "output_to_odometry"}, "wrong_boundary"),
    ]:
        updated = plan.model_copy(update={"trials": (trial.model_copy(update=change),)})
        assert expected in inspect(updated).results[0].blockers
    archive = next((folder / "workbench.sqlite.assets").glob("*/capture.zip"))
    archive.write_bytes(b"changed")
    broken = inspect(plan)
    assert broken.status == "blocked"
    assert broken.results[0].blockers == ("corrupt_material",)


def test_four_category_policy_with_in_memory_stubs():
    # Policy simulation only. Never label synthetic files or saved runs as field evidence.
    items = [
        ("continuous_motion", "no_stop_observed", "continuous_odometry_motion", None),
        ("expected_stop", "expected_stop", "goal_succeeded", None),
        (
            "unexpected_stop",
            "boundary_localized",
            "adjacent_motion_divergence",
            "output_to_odometry",
        ),
        ("insufficient", "inconclusive", "time_not_comparable", None),
    ]
    trials = []
    records = {}
    for i, (scenario, verdict, reason, boundary) in enumerate(items):
        trial = Trial(
            case_id=str(i) * 32,
            version=3,
            run_id=str(i + 4) * 32,
            scenario=scenario,
            expected_reason=reason,
            expected_boundary=boundary,
        )
        trials.append(trial)
        records[trial.case_id] = SimpleNamespace(
            snapshot=SimpleNamespace(
                recording_sha256=str(i) * 64,
                input_sha256="1" * 64,
                deployment=SimpleNamespace(
                    device=SimpleNamespace(device_id="lab"),
                    config_id="target-" + "b" * 64,
                    software_version="r1",
                ),
            ),
            capture=SimpleNamespace(
                mode="ros2",
                origin="capture",
                state="completed",
                findings=(),
                archive_sha256="2" * 64,
                field_context=SimpleNamespace(
                    reference=SimpleNamespace(
                        source="operator",
                        reference_id=f"ref-{i}",
                        motion="moving" if not i else "stopped",
                    )
                ),
            ),
            field_check=SimpleNamespace(comparison="agrees", evidence_id="9" * 64),
            investigation=SimpleNamespace(trace=SimpleNamespace(status="completed")),
            diagnosis=SimpleNamespace(
                decision=Decision(
                    verdict=verdict,
                    reason=reason,
                    boundary=boundary,
                    next_steps=("verify_recording_clocks_and_sequence",) if i == 3 else (),
                )
            ),
        )
    plan = SitePlan(
        schema_version="site-plan/v1",
        device_id="lab",
        software_version="r1",
        target_sha256="b" * 64,
        physical_session="unit",
        read_only_audit="unit-permissions",
        trials=tuple(trials),
    )
    bench = SimpleNamespace(
        repository=SimpleNamespace(writer=lambda **kw: nullcontext()),
        verify=lambda cid: SimpleNamespace(
            case_id=cid,
            version=3,
            workflow=lambda rid: "closed",
            revisions=[SimpleNamespace(runs=[trials[int(cid[0])]])],
        ),
        report=lambda cid, rid, archive: records[cid],
    )

    def inspect(current=plan):
        return assess_site(current, bench, None)

    assert inspect().status == "ready_for_signoff"
    assert inspect(plan.model_copy(update={"read_only_audit": None})).status == "blocked"
    assert inspect(plan.model_copy(update={"trials": tuple(trials[:-1])})).missing == (
        "insufficient",
    )
    first, second, third, last = records.values()
    first.snapshot.recording_sha256 = second.snapshot.recording_sha256
    first.capture.field_context.reference.reference_id = (
        second.capture.field_context.reference.reference_id
    )
    third.field_check.comparison = "conflicts"
    last.capture.mode = "offline_replay"
    bad = inspect()
    assert bad.eligible == 0 and bad.status == "blocked"
    assert all(
        {"duplicate_recording", "duplicate_reference"} <= set(row.blockers)
        for row in bad.results[:2]
    )
    assert bad.results[2].blockers == ("motion_not_confirmed",)
    assert bad.results[3].blockers == ("offline_replay",)
