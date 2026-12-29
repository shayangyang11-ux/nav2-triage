"""Exercise the bench gates with synthetic MCAPs. Does not run ROS or fetch source."""

import json

import pytest
from mcap_ros2.writer import Writer

from scripts.make_incidents import MS, STAMPED_TWIST
from scripts.smoother_bench.capture import BASE, CODE
from scripts.smoother_bench.evaluate import evaluate
from scripts.smoother_bench.protocol import (
    ARMS,
    FILES,
    INPUT,
    OPTION,
    REVISIONS,
    TOPICS,
    TYPE,
    digest,
    stage_sources,
)


def write_arm(folder, offset, restamp, defect):
    folder.mkdir()
    clip = folder / "motion.mcap"
    with clip.open("xb") as stream:
        writer = Writer(stream)
        schema = writer.register_msgdef(TYPE, STAMPED_TWIST)
        for ms in range(3000):
            if ms % 50 == 0:
                role = "upstream"
                stamp = ms
                x = INPUT[ms // 50]
            elif ms % 20 == 5:
                role = "smoothed"
                if defect == "lost" and ms > 2500:
                    continue
                stamp = ms if restamp and defect != "repeat" else ms // 50 * 50
                x = INPUT[ms // 50] if ms % 300 >= 60 else 0.05 + 0.001 * (ms % 300)
                if defect == "frozen":
                    x = 0.1
                if defect == "regressed" and ms == 105:
                    stamp = 5
            else:
                continue
            sec, sub = divmod(stamp, 1000)
            msg = dict(
                header=dict(stamp=dict(sec=offset + sec, nanosec=sub * MS), frame_id="base_link"),
                twist=dict(linear=dict(x=x, y=0.0, z=0.0), angular=dict(x=0.0, y=0.0, z=0.0)),
            )
            t = (offset * 1000 + ms + 1) * MS
            writer.write_message(TOPICS[role], schema, msg, log_time=t, publish_time=t)
        writer.finish()
    return digest(clip)


def capture(root, defect=None):
    meta = dict(
        schema="smoother-capture/1",
        revisions=REVISIONS,
        sources=FILES,
        runner={name: digest(BASE / name) for name in CODE},
        arms={},
    )
    for n, (name, (version, option)) in enumerate(ARMS.items(), 1):
        settings = dict(
            enable_stamped_cmd_vel=True,
            smoothing_frequency=50.0,
            feedback="OPEN_LOOP",
            use_sim_time=False,
        )
        if option is not None:
            settings[OPTION] = option
        meta["arms"][name] = dict(
            parameters=settings,
            binary=("b" if version == "after" else "a") * 64,
            revision=REVISIONS[version],
            recording=write_arm(root / name, n * 10, option, defect if option else None),
        )
    (root / "capture.json").write_text(json.dumps(meta))
    return meta


def test_offline_review_is_replayable_and_detects_changes(tmp_path):
    capture(tmp_path)
    result = evaluate(tmp_path)
    assert result["passed"] and evaluate(tmp_path, verify=True) == result
    assert result["arms"]["parent"]["same_stamp"] == 90
    assert result["arms"]["default"]["changed"] > 0
    assert result["arms"]["enabled"]["same_stamp"] == 0
    (tmp_path / "review.json").write_text("{}")
    with pytest.raises(ValueError, match="differs"):
        evaluate(tmp_path, verify=True)
    (tmp_path / "default" / "motion.mcap").write_bytes(b"truncated")
    with pytest.raises(ValueError, match="digest mismatch"):
        evaluate(tmp_path, verify=True)


@pytest.mark.parametrize(
    ("defect", "error"),
    [("lost", "coverage"), ("frozen", "settled"), ("regressed", "Clock not comparable")],
)
def test_no_credit_for_bad_data(tmp_path, defect, error):
    capture(tmp_path, defect)
    with pytest.raises(ValueError, match=error):
        evaluate(tmp_path)


def test_parameter_alone_is_not_a_fix(tmp_path):
    meta = capture(tmp_path, "repeat")
    result = evaluate(tmp_path)
    assert not result["passed"] and not result["arms"]["enabled"]["passed"]
    meta["arms"]["default"]["parameters"][OPTION] = True
    (tmp_path / "capture.json").write_text(json.dumps(meta))
    with pytest.raises(ValueError, match="parameter"):
        evaluate(tmp_path)


def test_wrong_sources_rejected_before_build(tmp_path):
    src = tmp_path / "before/src"
    src.mkdir(parents=True)
    (src / "main.cpp").write_bytes(b"wrong")
    with pytest.raises(ValueError, match="Source digest"):
        stage_sources(tmp_path / "stage", tmp_path)
