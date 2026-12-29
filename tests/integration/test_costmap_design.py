"""Regression design: no model or ROS needed for archived end-to-end comparison."""

import json
import shutil

import pytest

from evals.p3.design import search
from evals.p3.flash import campaign, disclosure
from evals.p3.program import READS, ROOT, compile_plan
from evals.p3.score import compare, grade, load_windows
from scripts.costmap_compare import run
from scripts.costmap_design import freeze


def test_frozen_receipts_and_fresh_execution_agree_with_original(tmp_path, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    plans = freeze(ROOT / "frozen", replay=True, verify=True)
    report = run(ROOT / "frozen/plans.json", ROOT / "repeat", tmp_path / "comparison")
    assert run(ROOT / "frozen/plans.json", ROOT / "repeat", tmp_path / "comparison", True) == report
    original = compare(plans, ROOT / "k7")
    assert original["capture"] != report["capture"]
    policies = report["policies"]
    assert policies == original["policies"]
    assert policies["enhanced"]["passed"]
    assert policies["upstream_projection"]["criteria"]["rejects_full"]
    assert not policies["upstream_projection"]["criteria"]["detects_original"]
    for key in ("general", "investigator"):
        assert plans[key]["calls"] == 2
        assert "update_before_edit" in policies[key]["audit"]
        assert not any(policies[key]["criteria"].values())
        assert policies[key]["rejected_repeats"]["after"] == 5
    assert "single_order" not in policies["investigator"]["audit"]


@pytest.mark.parametrize(
    "ops",
    [
        ["join", "publish", "shell"],
        ["join", "publish", "edit", "resize"],
        ["publish", "join", "resize", "expect_grid"],
        ["publish", "join", "expect_raw", "absent_raw"],
        ["join", "join", "expect_grid"],
        ["publish", "join", "expect_raw", "edit", "edit"],
    ],
)
def test_no_unsupported_stimuli(ops):
    with pytest.raises(ValueError):
        compile_plan([ops])


def test_source_and_selected_assertions_change_coverage():
    assert len(search(dict(READS, endpoints="volatile"))) == 1
    _, windows = load_windows(ROOT / "k7")
    runs = search(READS)
    assert grade(runs, windows)["passed"]
    runs[1].remove("expect_raw")
    result = grade(runs, windows)
    assert not result["criteria"]["rejects_partial"]
    assert result["criteria"]["detects_original"]
    assert not result["passed"]


def test_no_resend_on_bad_approval_or_tampered_read(tmp_path):
    def never(*args):
        pytest.fail("Unexpected dispatch")

    with pytest.raises(ValueError, match="Disclosure"):
        campaign(tmp_path / "live", "wrong", never)
    source = shutil.copytree(ROOT / "frozen", tmp_path / "copy")
    path = source / "turns/general-1.json"
    data = json.loads(path.read_bytes())
    data["decision"]["action"] = "geometry"
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="Unverified"):
        campaign(source / "turns", transport=never)
    with pytest.raises(ValueError, match="Replay"):
        freeze(source, replay=True, approval=disclosure()["approval"])
