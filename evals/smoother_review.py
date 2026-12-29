"""Upstream repair anchors for P2-D. Only applied after selecting evidence."""

import math
from itertools import pairwise

import yaml

from evals import location_value
from evals.smoother_archive import ATTACHMENT, TRACE, inventory

TARGET = "nav2_velocity_smoother/src/velocity_smoother.cpp"
# revision -> upstream issue, merged pull request, commit, changed executable lines, title
FIXES = {
    "817ba0d0c48467fffb08ea602f686e8aa5c34a71": (
        3481,
        3512,
        "59f1d9e639f78b16fa51b6a1983f545142af34fa",
        (221, 222, 223, 225, 226),
        "超时后速度直接归零",
    ),
    "ff4fd54076c64f6782b821c60319686413f2551b": (
        3526,
        3529,
        "9307dbc0183268117ddbe36833950088b275719d",
        # scale_velocities=false skips findEtaConstraint (185-187).
        (205, 206),
        "倒车时加减速约束对调",
    ),
    "09eef5ccae64fa5fdefc9b6a5d2b79c4608cb402": (
        3699,
        3690,
        "cb34d0ce1d24c1c437f548834a31a2ee8c4d9889",
        (314,),
        "设置速度死区后无法起步",
    ),
    "943d330bbdc9d55f161eaeb21718f8d6cc8c1b32": (
        5857,
        5858,
        "77d6579c8e80085f033ee2dbacd62a6aedfe8cab",
        (313,),
        "平滑输出多帧时间戳相同",
    ),
}


def _frame(message):
    stamp = message["header"]["stamp"]
    sec, ns = stamp["sec"], stamp["nanosec"]
    if type(sec) is not int or type(ns) is not int or not 0 <= ns < 1_000_000_000:
        raise ValueError("Invalid stamp")
    twist = message["twist"]
    values = tuple(twist[group][axis] for group in ("linear", "angular") for axis in "xyz")
    if not all(type(n) in (int, float) and math.isfinite(n) for n in values):
        raise ValueError("Invalid velocity")
    return sec * 1_000_000_000 + ns, values


def trace_review(raw):
    # The public file ends in a YAML document delimiter. Never drop interior gaps.
    try:
        docs = list(yaml.safe_load_all(raw))
        if docs and docs[-1] is None:
            docs.pop()
        frames = [_frame(d) for d in docs]
    except (yaml.YAMLError, TypeError, KeyError, OverflowError) as exc:
        raise ValueError("Malformed TwistStamped trace") from exc
    if len(frames) < 2:
        raise ValueError("Insufficient trace")
    repeats, changed, reversals = [], [], []
    for i, ((prev, a), (stamp, b)) in enumerate(pairwise(frames), 2):
        if stamp == prev:
            repeats.append(i)
            if a != b:
                changed.append(i)
        if stamp < prev:
            reversals.append(i)
    return dict(
        frames=len(frames),
        distinct_stamps=len({stamp for stamp, _ in frames}),
        equal_pairs=len(repeats),
        changed_velocity_pairs=len(changed),
        reversed_pairs=len(reversals),
        repeated_at=repeats,
        changed_at=changed,
        reversed_at=reversals,
        example=(
            dict(
                second=changed[0],
                stamp_ns=frames[changed[0] - 1][0],
                before=frames[changed[0] - 2][1],
                after=frames[changed[0] - 1][1],
            )
            if changed
            else None
        ),
    )


def evaluate(items, raw, turns=None):
    revisions = [r["revision"] for r in inventory()]
    labels = {
        r: (sha, TARGET, lines, f"#{issue}　{title}")
        for r, (issue, _, sha, lines, title) in FIXES.items()
    }
    source = location_value.compare(items, revisions, labels, turns)
    for c in source["cases"]:
        issue, pr, *_ = FIXES[c["revision"]]
        c.update(source_prefix="", issue=issue, pull=pr)
        for row in [*c["methods"].values(), c["full_index"]]:
            row["line_distance"] = (
                min(abs(row["line"] - n) for n in c["anchors"]) if row["correct_file"] else None
            )
    return dict(
        schema_version="upstream-tickets/v1",
        source=source,
        trace=dict(issue=5857, url=ATTACHMENT, sha256=TRACE, **trace_review(raw)),
        excluded=[dict(issue=4863, reason="no_confirmed_fix")],
        root_cause_eligible=0,
        root_cause_error_rate=None,
        human_review_seconds=None,
    )
