"""Trusted, byte-pinned ROS fixture. No source file is loaded from an operator workspace."""

from hashlib import sha256
from pathlib import Path

PROFILE = "laser_scan_first_frame_v1"
DIGESTS = {
    "before": "5281dc174a98ce8da25b883139647578ea27c4b8c04a336869aca032c296e37a",
    "after": "f6d8e3fa22825500824e62271470caa2f808bd240114a59fe554706e57137863",
}


def trusted_sources():
    baseline = (
        Path(__file__).resolve().parents[2] / "examples/configuration/publisher/scan_bridge.py"
    )
    before = baseline.read_bytes()
    after = before.replace(b"        msg.header.stamp = self.first_stamp\n", b"", 1)
    pair = {"before": before, "after": after}
    if {k: sha256(v).hexdigest() for k, v in pair.items()} != DIGESTS:
        raise ValueError("Bridge fixture does not match the trusted test profile")
    return {f"bridge_{key}.py": data for key, data in pair.items()}
