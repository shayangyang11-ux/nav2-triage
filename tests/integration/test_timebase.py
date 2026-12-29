"""Exercise actual ROS 2 CDR headers independently of the Twist-only demo."""

import pytest
from mcap_ros2.writer import Writer

from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.preflight import preflight
from nav2_triage.application.tools import Checks
from nav2_triage.diagnostics.baseline import diagnose
from nav2_triage.diagnostics.stamp_integrity import Frame, audit
from nav2_triage.diagnostics.timebase import elapsed_ns
from nav2_triage.domain.verdict import Rules

STAMPED = """std_msgs/Header header
geometry_msgs/Twist twist
================================================================================
MSG: std_msgs/Header
builtin_interfaces/Time stamp
string frame_id
================================================================================
MSG: builtin_interfaces/Time
int32 sec
uint32 nanosec
================================================================================
MSG: geometry_msgs/Twist
geometry_msgs/Vector3 linear
geometry_msgs/Vector3 angular
================================================================================
MSG: geometry_msgs/Vector3
float64 x
float64 y
float64 z
"""

COMMON = {
    "domain": "simulation",
    "source": "recorder",
    "publish_on_log_clock": True,
    "header_on_log_clock": True,
}


def write_stamped(
    case,
    *,
    last_header=350_000_000,
    last_publish=1_390_000_000,
    last_log=1_400_000_000,
    last_yaw=0.75,
):
    with (case.parent / "stop.mcap").open("wb") as stream:
        writer = Writer(stream)
        schema = writer.register_msgdef("geometry_msgs/msg/TwistStamped", STAMPED)
        for i, (name, log, publish, nanos) in enumerate(
            [
                ("cmd_vel_nav", 1_200_000_000, 1_190_000_000, 150_000_000),
                ("cmd_vel", 1_300_000_000, 1_290_000_000, 250_000_000),
                ("cmd_vel", last_log, last_publish, last_header),
            ]
        ):
            payload = {
                "header": {"stamp": {"sec": 1, "nanosec": nanos}, "frame_id": "base_link"},
                "twist": {
                    "linear": {"x": 0.0, "y": 0.0, "z": 0.0},
                    "angular": {"x": 0.0, "y": 0.0, "z": last_yaw if i == 2 else 0.75},
                },
            }
            writer.write_message(
                "/demo/" + name, schema, payload, log_time=log, publish_time=publish
            )
        writer.finish()


def test_offsets_require_explicit_shared_basis(case, update):
    write_stamped(case)
    report = preflight(case, McapReader())
    assert report.clock.comparable
    assert all(e.log_minus_header_ns is e.log_minus_publish_ns is None for e in report.evidence)
    report = preflight(update(role_clocks={"output": COMMON}), McapReader())
    assert report.clock.comparable
    last = report.evidence[-1]
    assert last.sample.header_ns == "1350000000"
    assert last.log_minus_header_ns == "50000000"
    assert last.log_minus_publish_ns == "10000000"
    assert last.sample.velocity.angular_z_rad_s == 0.75
    assert elapsed_ns(report, report.evidence[0], last) == 200_000_000


def test_header_reset_visible_even_without_shared_clock_claim(case):
    write_stamped(case, last_header=1)
    report = preflight(case, McapReader())
    assert "header_regression:output" in report.clock.blockers
    assert not report.clock.comparable


@pytest.mark.parametrize(
    ("options", "reason"),
    [
        ({"last_header": 42}, "header_regression:output"),
        ({"last_header": 1_000_000_000}, "invalid_header:output"),
        ({"last_publish": 1_280_000_000}, "publish_regression:output"),
        ({"last_publish": 0}, "invalid_publish:output"),
    ],
)
def test_invalid_or_regressing_shared_axis_suppresses_all_deltas(case, update, options, reason):
    write_stamped(case, **options)
    report = preflight(update(role_clocks={"output": COMMON}), McapReader())
    assert reason in report.clock.blockers
    assert not report.clock.comparable
    assert all(
        c.largest_event_gap_ns is c.last_to_window_end_ns is None for c in report.clock.cadence
    )
    assert all(e.log_minus_header_ns is e.log_minus_publish_ns is None for e in report.evidence)


@pytest.mark.parametrize(
    ("fields", "reason"),
    [
        ({"clock_domain": "unknown"}, "unknown_domain"),
        ({"role_clocks": {"output": {"domain": "system", "source": "recorder"}}}, "mixed_domains"),
        (
            {"role_clocks": {"output": {"domain": "simulation", "source": "host2"}}},
            "multiple_sources",
        ),
        ({"role_clocks": {"output": COMMON}}, "invalid_header:output"),
    ],
)
def test_do_not_order_unrelated_or_missing_clocks(update, fields, reason):
    report = preflight(update(**fields), McapReader())
    assert reason in report.clock.blockers
    assert len(report.evidence) == 4
    assert not report.clock.comparable
    with pytest.raises(ValueError, match="blocked"):
        elapsed_ns(report, report.evidence[0], report.evidence[-1])


def test_same_header_preserves_both_commands_and_local_citations(case):
    write_stamped(case, last_header=250_000_000, last_yaw=0.749999)
    report = preflight(case, McapReader())
    assert report.clock.comparable
    (finding,) = report.clock.stamp_findings
    assert (finding.axis, finding.kind, finding.signal, finding.count) == (
        "header",
        "changed",
        "output",
        1,
    )
    assert finding.before.ns == finding.after.ns == "1250000000"
    assert finding.before.values[-1] != finding.after.values[-1]
    result = Checks(report, Rules()).clock()
    assert result.quality_flags == ("header_value_change",)
    assert result.evidence_ids[:2] == tuple(e.evidence_id for e in report.evidence[1:])
    assert len(set(result.evidence_ids)) == 3


def test_log_time_conflict_prevents_ordering_and_attribution(case):
    write_stamped(case, last_log=1_300_000_000, last_yaw=0.0)
    report = preflight(case, McapReader())
    assert report.clock.blockers == ("log_value_conflict:output",)
    assert Checks(report, Rules()).clock().get("comparable") == "no"
    assert diagnose(report).decision.reason == "time_not_comparable"
    assert all(e.log_minus_publish_ns is None for e in report.evidence)


def test_equal_values_are_counted_but_do_not_block(case):
    write_stamped(case, last_header=250_000_000, last_publish=1_290_000_000)
    report = preflight(case, McapReader())
    assert report.clock.comparable
    assert {(f.axis, f.kind) for f in report.clock.stamp_findings} == {
        ("publish", "repeated"),
        ("header", "repeated"),
    }
    assert not Checks(report, Rules()).clock().quality_flags


def test_missing_stamps_split_runs_and_repeats_keep_one_witness():
    frames = [
        Frame(i, i, stamp, (1.0, 0.1) if i != 5 else None)
        for i, stamp in enumerate([7, None, 7, 7, 7, 7, 3])
    ]
    findings = {f.kind: f for f in audit("steer", frames, ("header",))}
    assert {k: f.count for k, f in findings.items()} == {
        "invalid": 1,
        "repeated": 2,
        "unknown": 1,
        "regression": 1,
    }
    assert findings["invalid"].before is None
    assert findings["repeated"].before.index == "2"
    assert findings["repeated"].after.index == "3"
    assert findings["regression"].after.ns == "3"
