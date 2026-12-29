"""Fixed public input set. No issue comments, patches or trace are sent to a provider."""

import hashlib
import json
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener

from evals.nav2_archive import fetch_blobs, read
from evals.nav2_search import Search

PIN = "0e93311f4126ccfd2396bcf500ecaa89ceb004d6a5eb74a3f4f011879ef7b4fe"
TRACE = "5af4b2ad733bf9c14ff4d96a57eb6dc0c6212fedacd80143cabfb9d2ba76116f"
ATTACHMENT = "https://github.com/user-attachments/files/24548838/cmd_vel_input_sim.txt"
MAX_SIZE = 100_000


def inventory():
    data = Path(__file__).with_name("smoother_sources.json").read_text("utf8").encode()
    if hashlib.sha256(data).hexdigest() != PIN:
        raise ValueError("Changed smoother inventory")
    return json.loads(data)


def load(cache):
    rows = inventory()
    items = [
        Search(row["symptom"], {k: read(cache, oid) for k, oid in row["files"].items()})
        for row in rows
    ]
    pins = tuple(r["pin"] for r in rows)
    if tuple(s.pin for s in items) != pins:
        raise ValueError("Unrecognized smoother corpus")
    return items, pins


def _validate(raw):
    if hashlib.sha256(raw).hexdigest() != TRACE:
        raise ValueError("Unrecognized issue attachment")
    return raw


def attachment(cache):
    path = cache / TRACE
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_SIZE:
        raise ValueError("Missing or invalid issue attachment")
    return _validate(path.read_bytes())


class AttachmentRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urlsplit(newurl)
        if (
            req.full_url != ATTACHMENT
            or url.scheme != "https"
            or url.netloc != "objects.githubusercontent.com"
            or url.path != "/github-production-repository-file-5c1aeb/135363400/24548838"
        ):
            raise ValueError("Unexpected attachment redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(cache):
    blobs = {
        oid: f"{row['revision']}/{path}"
        for row in inventory()
        for path, oid in row["files"].items()
    }
    fetch_blobs(cache, blobs)
    target = cache / TRACE
    if target.exists():
        attachment(cache)
        return
    with build_opener(AttachmentRedirect).open(ATTACHMENT, timeout=25) as response:
        raw = _validate(response.read(MAX_SIZE + 1))
    with target.open("xb") as out:
        out.write(raw)
