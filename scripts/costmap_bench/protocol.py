"""Fixed K7 inputs. No ROS dependencies, also used by offline evaluation."""

import hashlib
from pathlib import Path
from urllib.request import urlopen

REVISIONS = {
    "before": "c92ea2fd9008f50c0ec8447610800214b2a0dafb",
    "after": "08b6f48129c60ddf3e8e3e270dd6ddb4ca063f6b",
}
HEADER = "nav2_costmap_2d/include/nav2_costmap_2d/costmap_2d_publisher.hpp"
SOURCE = "nav2_costmap_2d/src/costmap_2d_publisher.cpp"
FILES = {
    "before": {
        HEADER: "a35ad5b798eceeca4f797453d12efa611a618b6bf52e7c108416a28b043be315",
        SOURCE: "2e090a228515ecd3795a31e2706be23c682e6d04e270ab4fab7d1952f31eb343",
    },
    "after": {
        HEADER: "5e6faec6426c26d74c9178b10c3d81ae53adeed42d69f6c425d408667a61f191",
        SOURCE: "b5cc627ab7f33ef54ab003471b6dbb43bb26f59cf0aa76e0ed950cb6dd0d7122",
    },
}
MUTATIONS = {
    "grid_only": (
        b"costmap_raw_pub_->get_subscription_count() > 0 || !costmap_published_once_",
        b"costmap_raw_pub_->get_subscription_count() > 0",
    ),
    "full_only": (b"if (always_send_full_costmap_ ||", b"if (true ||"),
}
ARMS = (*REVISIONS, *MUTATIONS)
WINDOW_MS = 500
REPEATS = 5
CODE = ("capture.py", "protocol.py", "probe.cpp", "CMakeLists.txt", "worker.py", "launch.sh")


def schedule():
    domain = 40
    for repeat in range(REPEATS):
        for mode in ("early", "late"):
            for arm in ARMS if repeat % 2 == 0 else reversed(ARMS):
                yield dict(arm=arm, mode=mode, repeat=repeat, domain=domain)
                domain += 1


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def stage_sources(stage: Path, cache: Path | None):
    for label, rev in REVISIONS.items():
        for name, expected in FILES[label].items():
            if cache is None:
                url = f"https://raw.githubusercontent.com/ros-navigation/navigation2/{rev}/{name}"
                with urlopen(url, timeout=25) as response:
                    data = response.read(131073)
            else:
                with (cache / label / name).open("rb") as stream:
                    data = stream.read(131073)
            if hashlib.sha256(data).hexdigest() != expected:
                raise ValueError(f"Unexpected input: {label}/{name}")
            dest = stage / label / name
            dest.parent.mkdir(exist_ok=True, parents=True)
            dest.write_bytes(data)
    fixed = (stage / "after" / SOURCE).read_bytes()
    for arm, (old, new) in MUTATIONS.items():
        if fixed.count(old) != 1:
            raise ValueError(f"Invalid mutation anchor: {arm}")
        dest = stage / arm / SOURCE
        dest.parent.mkdir(parents=True)
        dest.write_bytes(fixed.replace(old, new))
