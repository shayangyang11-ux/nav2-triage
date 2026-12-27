"""Independent witnesses at edges of the approved grid."""

import pytest

from nav2_triage.adapters.experiments.timing_worker import compute
from nav2_triage.application.experiments.contracts import TimingInput, TimingResult
from nav2_triage.application.experiments.patterns import group_stale
from nav2_triage.application.ports import InputError
from nav2_triage.domain.incident import Window


def timeline(samples, end=161):
    # Deliberately too large for floating-point nanosecond arithmetic.
    epoch = 1_770_000_000_000_000_001

    def ns(ms):
        return str(epoch + ms * 1_000_000)

    data = TimingInput(
        window=Window(start_ns=ns(100), end_ns=ns(end)),
        timeout_ns="20000000",
        tick_ms=10,
        scans=tuple((ns(a), ns(h)) for a, h in samples),
    )
    return data, TimingResult.model_validate(compute(data.model_dump()))


@pytest.mark.parametrize(
    ("samples", "expected"),
    [
        ([(100, 100), (120, 100), (140, 100), (160, 100)], [("repeated_header", 4, 1)]),
        ([(100, 100), (130, 105), (150, 125)], [("late_on_arrival", 4, 1)]),
        ([(100, 100)], [("arrival_gap", 4, 1)]),
        (
            [(100, 100), (120, 100), (160, 130)],
            [("repeated_header", 2, 1), ("arrival_gap", 1, 1), ("late_on_arrival", 1, 1)],
        ),
    ],
)
def test_identical_stale_counts_are_not_equivalent(samples, expected):
    data, result = timeline(samples)
    assert result.stale_ticks == 4
    groups = group_stale(data, result)
    assert [(g.pattern, g.ticks, g.runs) for g in groups] == expected
    assert groups[0].first.offset_ns == "30000000"


def test_recover_above_high_water_and_handle_between_tick_arrivals():
    data, result = timeline(
        [(100, 100), (101, 90), (105, 90), (120, 95), (130, 100), (140, 110), (160, 160)]
    )
    groups = group_stale(data, result)
    # The 110 ms point is exactly at threshold. Progress below the previous high is ambiguous.
    assert [(g.pattern, g.ticks) for g in groups] == [
        ("clock_regression", 2),
        ("late_on_arrival", 2),
    ]
    assert groups[0].first.offset_ns == "20000000"
    assert groups[1].first.age_at_arrival_ns == "30000000"


def test_no_previous_sample_and_late_expiry_are_not_network_findings():
    data, result = timeline([(100, 70), (110, 110), (120, 115), (150, 150)])
    groups = group_stale(data, result)
    assert [(g.pattern, g.ticks, g.runs) for g in groups] == [("unresolved", 2, 2)]
    assert groups[0].first.since_arrival_ns == "0"
    assert groups[0].first.age_ns == "30000000"


def test_pre_window_repeats_and_verified_counts():
    data, result = timeline([(85, 75), (100, 75), (110, 110)], end=121)
    (first,) = group_stale(data, result)
    assert first.pattern == "repeated_header" and first.ticks == 1
    with pytest.raises(InputError, match="differ"):
        group_stale(data, result.model_copy(update={"stale_ticks": 0}))
    assert group_stale(*timeline([(100, 100), (120, 120)], end=141)) == ()
