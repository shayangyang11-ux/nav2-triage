"""Shared input contract. No ROS or project dependencies."""

import hashlib
from pathlib import Path
from urllib.request import urlopen

REVISIONS = {
    "before": "943d330bbdc9d55f161eaeb21718f8d6cc8c1b32",
    "after": "77d6579c8e80085f033ee2dbacd62a6aedfe8cab",
}
MAIN = "1e6ac714f19ca1bdf157eda45209cfa2fe0dad1e429df50b033c671cfbe79240"
FILES = {
    "before": {
        "src/main.cpp": MAIN,
        "src/velocity_smoother.cpp": "7e186b23b1880b29326a0108782751bba998163e4ccdc7522bf3fa8ec3d99eb1",
        "include/nav2_velocity_smoother/velocity_smoother.hpp": "bda07fc22e39c3683d10b88580b69cfef1244ffb5f306d60f55778546f8dc983",
    },
    "after": {
        "src/main.cpp": MAIN,
        "src/velocity_smoother.cpp": "e037160fe25723f81d2abff68205abeebdc619acdbe62398e902217f9cdfc209",
        "include/nav2_velocity_smoother/velocity_smoother.hpp": "ae0df32848073d8a2c1bab199017cecba0eb69d675a99dbdefe245ec18deafad",
    },
}
OPTION = "stamp_smoothed_velocity_with_smoothing_time"
ARMS = {"parent": ("before", None), "default": ("after", False), "enabled": ("after", True)}
TOPICS = {"upstream": "/p2g/cmd_vel", "smoothed": "/p2g/cmd_vel_smoothed"}
TYPE = "geometry_msgs/msg/TwistStamped"
INPUT = tuple(x for _ in range(5) for x in (0.45, 0.10) for _ in range(6))
PERIOD_NS = 50_000_000
HZ = 50.0


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def stage_sources(target: Path, cache: Path | None):
    for label, rev in REVISIONS.items():
        for name, expected in FILES[label].items():
            if cache is None:
                url = f"https://raw.githubusercontent.com/ros-navigation/navigation2/{rev}/nav2_velocity_smoother/{name}"
                with urlopen(url, timeout=25) as response:
                    data = response.read(131073)
            else:
                with (cache / label / name).open("rb") as stream:
                    data = stream.read(131073)
            if hashlib.sha256(data).hexdigest() != expected:
                raise ValueError(f"Source digest mismatch: {label}/{name}")
            dest = target / label / name
            dest.parent.mkdir(exist_ok=True, parents=True)
            with dest.open("xb") as out:
                out.write(data)
