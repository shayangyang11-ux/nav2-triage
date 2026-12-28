"""A valid ZIP checksum alone cannot establish a successful case rehearsal."""

import json
from io import BytesIO
from zipfile import ZipFile

import pytest

from scripts.release_report import REHEARSAL, rehearsal_summary


@pytest.fixture
def receipt():
    shared = {
        "commit": "a" * 40,
        "input_sha256": "b" * 64,
        "recording_sha256": "c" * 64,
        "event": {"age_ns": "585000000", "timeout_ns": "500000000"},
    }
    return {
        "protocol": "case-rehearsal/v1",
        "scope": "synthetic_offline",
        "conflict_blocked": True,
        "inquiry": {
            "primary": {
                **shared,
                "site": {"file": {"path": "src/scan_bridge.py"}, "stamp_line": 17},
                "next_check": "pair_input_output",
            },
            "comparison": {
                **shared,
                "commit_match": "conflict",
                "observed_commit": "d" * 40,
                "next_check": "confirm_deployment",
                "tools": [],
                "path": [],
                "site": None,
            },
        },
        "failed_checks": {"relay_v2": 0, "freeze_v2": 6, "retime_v2": 2},
    }


def summarize(data=None, *, build="0.1.0.dev66", wheel="0.1.0.dev66"):
    with ZipFile(BytesIO(), "w") as bundle:
        bundle.writestr(f"nav2_triage-{wheel}-py3-none-any.whl", b"")
        if data:
            bundle.writestr(REHEARSAL, json.dumps(data))
        return rehearsal_summary(bundle, build)


def test_rehearsal_bound_to_preview(receipt):
    assert "retime_v2 有 2 项未通过" in summarize(receipt)
    assert "未附" in summarize(build="0.1.0.dev65", wheel="0.1.0.dev65")
    with pytest.raises(ValueError, match="Missing case"):
        summarize()
    with pytest.raises(ValueError, match="version"):
        summarize(receipt, wheel="0.1.0.dev65")


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("input_sha256", "d" * 64),
        ("event", {"age_ns": "1"}),
        ("observed_commit", "a" * 40),
        ("tools", ["read_source"]),
        ("site", {"stamp_line": 17}),
    ],
)
def test_conflicting_readback_must_stop_on_same_input(receipt, field, value):
    receipt["inquiry"]["comparison"][field] = value
    with pytest.raises(ValueError, match="evidence"):
        summarize(receipt)


def test_rejects_false_green_regression(receipt):
    receipt["failed_checks"]["retime_v2"] = 0
    with pytest.raises(ValueError, match="evidence"):
        summarize(receipt)
