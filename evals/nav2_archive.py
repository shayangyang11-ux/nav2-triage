"""Public, content-addressed Nav2 production files. No checkout, import or execution."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.request import HTTPRedirectHandler, build_opener

PIN = "8a3a3c9b57033738ced3528d7803748fac7fa695b0b64cae73394245187b235e"
LIMIT = 65536


def inventory():
    raw = Path(__file__).with_name("nav2_sources.json").read_text(encoding="utf8").encode()
    if hashlib.sha256(raw).hexdigest() != PIN:
        raise ValueError("Changed public inventory")
    return json.loads(raw)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError("Unexpected redirect")


def check(data, oid):
    if (
        not 0 < len(data) <= LIMIT
        or hashlib.sha1(f"blob {len(data)}\0".encode() + data, usedforsecurity=False).hexdigest()
        != oid
    ):
        raise ValueError("Public source differs from Git object")
    return data.decode("utf8")


def read(folder, oid):
    path = folder / oid
    if path.is_symlink() or not path.is_file() or path.stat().st_size > LIMIT:
        raise ValueError(f"Missing or invalid public blob {oid}")
    return check(path.read_bytes(), oid)


def fetch(folder):
    blobs = {
        oid: f"{rev}/nav2_collision_monitor/{path}"
        for rev, files in inventory().items()
        for path, oid in files.items()
    }

    return fetch_blobs(folder, blobs)


def fetch_blobs(folder, blobs):
    folder.mkdir(parents=True, exist_ok=True)

    def save(oid):
        target = folder / oid
        if target.exists():
            read(folder, oid)
            return
        url = "https://raw.githubusercontent.com/ros-navigation/navigation2/" + blobs[oid]
        with build_opener(NoRedirect).open(url, timeout=25) as stream:
            data = stream.read(LIMIT + 1)
        check(data, oid)
        with target.open("xb") as out:
            out.write(data)

    with ThreadPoolExecutor(max_workers=5) as pool:
        pending = [pool.submit(save, oid) for oid in blobs]
        failed = [p.exception() for p in pending if p.exception()]
    if failed:
        raise ValueError(f"{len(failed)} missing blobs. Retry fetch. First error: {failed[0]}")
    return len(blobs)


def sources(folder, revision):
    return {path: read(folder, oid) for path, oid in inventory()[revision].items()}
