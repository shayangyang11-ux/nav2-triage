"""Adversarial tree and rigid-body cases independent of ROS and the transport."""

import math

import pytest
from pydantic import ValidationError

from nav2_triage.diagnostics.rigid import IDENTITY, compose, interpolate, inverse
from nav2_triage.diagnostics.transform_tree import Entry, Tree
from nav2_triage.domain.transforms import Pose, StampedPose, TransformRef


def edge(parent, child, t=0, x=0, q=(0.0, 0.0, 0.0, 1.0)):
    return Entry(
        StampedPose(
            parent=parent,
            child=child,
            stamp_ns=str(t),
            pose=Pose(translation=(x, 0.0, 0.0), rotation_xyzw=q),
        ),
        TransformRef(evidence_id=f"{t:064x}", index=0),
        t == 0,
    )


def test_rotation_translation_and_inverse():
    s = math.sqrt(0.5)
    a = Pose(translation=(0.0, 3.0, 0.0), rotation_xyzw=(s, 0.0, 0.0, s))
    b = Pose(translation=(0.0, 2.0, 0.0), rotation_xyzw=(0.0, s, 0.0, s))
    combined = compose(a, b)
    assert combined.translation == pytest.approx((0.0, 3.0, 2.0))
    assert combined.rotation_xyzw == pytest.approx((0.5, 0.5, 0.5, 0.5))
    assert compose(inverse(combined), combined).translation == pytest.approx((0.0, 0.0, 0.0))
    assert compose(inverse(combined), combined).rotation_xyzw == pytest.approx(
        IDENTITY.rotation_xyzw
    )
    negative = Pose(translation=(0.0, 0.0, 0.0), rotation_xyzw=(0.0, 0.0, 0.0, -1.0))
    assert interpolate(IDENTITY, negative, 0.5) == IDENTITY
    with pytest.raises(ValidationError):
        edge("world", "bad", q=(0.0, 0.0, 0.0, 0.0))


def test_exact_integer_ns_and_stable_sort():
    t = 1_710_000_000_000_000_000
    tree = Tree([edge("a", "b", t + 2, 2), edge("a", "b", t, 0)])
    assert tree.lookup("b", "a", t + 1, 2).pose.translation[0] == 1
    assert tree.lookup("b", "a", t, 1).steps[0].status == "exact"
    assert tree.lookup("b", "a", t + 1, 1).status == "sampling_gap"
    assert tree.lookup("b", "a", t - 1, 20).status == "past_extrapolation"
    assert tree.lookup("b", "a", t + 3, 20).status == "future_extrapolation"


@pytest.mark.parametrize(
    ("rows", "status"),
    [
        ([edge("a", "b"), edge("b", "a")], "cycle"),
        ([edge("a", "b"), edge("other", "b")], "conflicting_tree"),
        ([edge("a", "b"), edge("a", "b", 1)], "conflicting_tree"),
        ([edge("a", "b", 1), edge("a", "b", 1, 3)], "conflicting_tree"),
        ([edge("a", "b"), edge("a", "b", q=(0.0, 0.0, 0.0, -1.0))], "available"),
        ([edge("a", "b", 1), edge("a", "b", 1)], "available"),
        ([edge("a", "c", 1), edge("c", "b", 2)], "no_common_time"),
        ([edge("a", "c"), edge("b", "d")], "disconnected"),
    ],
)
def test_topology(rows, status):
    result = Tree(rows).lookup("b", "a", None, 20)
    assert result.status == status
    assert bool(result.pose) == (status == "available")
