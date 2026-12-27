"""Reviewed local sources only. Selected names never become import paths."""

from hashlib import sha256
from pathlib import Path

VERSIONS = {
    "relay_v2": "9415f534a73a3aa876ddab98a10b0b52f0ebec411229641ac664ea3642fb62a0",
    "freeze_v2": "0e0cfae5a9dbff9af59b5cd6138548eb1213456b8e5833cafeb0bfebe89ed8c8",
    "retime_v2": "e8c92f13da25bf0ed3ef2d3097f1a71e399fed51f00825f485888b9ed7dec954",
}


def candidate_source(name):
    if name not in VERSIONS:
        raise ValueError("Unregistered bridge version")
    folder = Path(__file__).resolve().parents[2] / "examples/configuration/publisher"
    data = (folder / f"{name}.py").read_bytes()
    if sha256(data).hexdigest() != VERSIONS[name]:
        raise ValueError("Registered bridge source changed")
    return data
