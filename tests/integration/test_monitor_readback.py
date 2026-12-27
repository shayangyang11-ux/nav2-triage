"""A later readback can contradict a declaration but never replace incident evidence."""

import json
from dataclasses import replace
from pathlib import Path

import pytest

from edge.monitor_snapshot import observe
from nav2_triage.adapters.recording.launch import StaticLaunch
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.launch_trace import prepare_launch
from nav2_triage.application.monitor_readback import RuntimeReview, review_readback
from nav2_triage.application.ports import InputError
from nav2_triage.application.project_diff import Revision
from nav2_triage.interfaces.cli import execute

ROOT = Path(__file__).resolve().parents[2] / "examples/configuration"
XML = ROOT / "runtime/xml-readback.json"
PY = ROOT / "runtime/py-readback.json"
CASE = ROOT / "single.json"


class Files:
    def snapshot(self, root, ref, paths):
        data = {
            name: (ROOT / name.removeprefix("config/")).read_bytes()
            if name != "config/site.yaml"
            else (ROOT / "launch/site.yaml").read_bytes()
            for name in paths
        }
        return Revision(json.loads(XML.read_bytes())["deployment_commit"], data)


@pytest.fixture(scope="module")
def context():
    return prepare_launch(
        CASE, ROOT, "main", "launch/monitor.launch.xml", {}, McapReader(), Files(), StaticLaunch()
    )


def test_cross_launch_can_differ_with_the_same_commit(context):
    matched = review_readback(context, XML)
    crossed = review_readback(context, PY)
    assert matched.trace == crossed.trace
    assert len(matched.rows) == 19 and all(r.status == "same" for r in matched.rows)
    assert matched.review_required and matched.timing == "incomparable"
    assert matched.commit_declaration == crossed.commit_declaration == "consistent"
    assert matched.version_declaration == "unknown"
    assert [r.field for r in crossed.rows if r.status == "different"] == [
        "node.source_timeout_ns",
        "source.front.timeout_ns",
        "source.rear.timeout_ns",
    ]
    assert [r.risk for r in crossed.rows if r.risk] == ["longer_source_timeout"]
    assert matched.sample_sha256 != crossed.sample_sha256


def edited(tmp_path, **changes):
    path = tmp_path / "sample.json"
    sample = json.loads(XML.read_bytes())
    sample.update(changes)
    path.write_text(json.dumps(sample), encoding="utf8")
    return path


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"device_id": "other"}, "device_mismatch"),
        ({"node": "/other/collision_monitor"}, "node_mismatch"),
        ({"end_unix_ns": "1"}, "invalid_readback"),
        ({"values": {}}, "invalid_readback"),
        ({"ros_distro": "humble"}, "invalid_readback"),
    ],
)
def test_wrong_identity_and_invalid_sample(context, tmp_path, change, code):
    with pytest.raises(InputError) as caught:
        review_readback(context, edited(tmp_path, **change))
    assert caught.value.code == code


def test_missing_is_not_inherited_and_zero_is_not_missing(context, tmp_path):
    values = json.loads(XML.read_bytes())["values"]
    values["front.source_timeout"] = None
    with pytest.raises(InputError, match="unavailable"):
        review_readback(context, edited(tmp_path, values=values))
    values.update({"front.source_timeout": "0", "FrontStop.enabled": False})
    result = review_readback(context, edited(tmp_path, values=values))
    assert {r.risk for r in result.rows if r.risk} == {"timeout_disabled", "stop_zone_reduced"}


@pytest.mark.parametrize(
    ("start", "end", "status"),
    [(100, 199, "before"), (200, 299, "within"), (299, 300, "overlap"), (300, 301, "after")],
)
def test_wall_clock_requires_assertion_and_exclusive_end(context, tmp_path, start, end, status):
    with pytest.raises(InputError, match="non-system"):
        review_readback(context, XML, same_clock=True)
    manifest = context.manifest
    deployment = manifest.deployment.model_copy(update={"software_version": "other"})
    window = manifest.window.model_copy(update={"start_ns": "200", "end_ns": "300"})
    case = replace(
        context,
        manifest=manifest.model_copy(
            update={"deployment": deployment, "window": window, "clock_domain": "system"}
        ),
    )
    path = edited(
        tmp_path, start_unix_ns=str(start), end_unix_ns=str(end), deployment_commit="a" * 40
    )
    assert review_readback(case, path).timing == "incomparable"
    result = review_readback(case, path, same_clock=True)
    assert result.timing == status
    assert result.version_declaration == result.commit_declaration == "conflict"
    assert result.review_required


def test_read_only_probe_checks_both_reads_and_selection():
    expected = json.loads(XML.read_bytes())["values"]
    calls = []

    def fetch(keys):
        calls.append(keys)
        return {key: expected[key] for key in keys}

    assert observe(fetch, lambda: None)["values"] == expected
    assert calls[1] == calls[2] and len(calls) == 3
    calls.clear()

    def changing(keys):
        row = fetch(keys)
        if len(calls) == 3:
            row["source_timeout"] = "1.2"
        return row

    with pytest.raises(ValueError, match="Inconsistent"):
        observe(changing, lambda: None)


def test_cli_reports_risk_without_changing_historical_decision(tmp_path, capsys):
    page = tmp_path / "report.html"
    args = [
        "launch-trace",
        str(CASE),
        str(ROOT),
        "--launch",
        "launch/monitor.launch.xml",
        "--runtime",
        str(PY),
        "--html",
        str(page),
        "--json",
    ]
    assert execute(args, McapReader(), project=Files(), launch=StaticLaunch()) == 1
    result = RuntimeReview.model_validate_json(capsys.readouterr().out)
    assert result.trace.parameters.impact == "settings_changed"
    assert "监测源阈值放宽" in page.read_text("utf8")
