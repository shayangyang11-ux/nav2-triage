"""EA-009: offline capture preflight for a local rosbag2 DB3 or the pinned public archive."""

import argparse
import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from evals.edge_clips import artifact
from evals.edge_preflight import analyze
from evals.edge_preflight_view import render
from evals.edge_rosbag import checksum, read_bag
from evals.edge_window_check import policy
from scripts.compare_edge import directory, encode
from scripts.evaluate_edge import EXAMPLE, ROOT

MANIFEST = ROOT / "examples/edge/rosbot-plus.json"


def public_rows(archive, manifest, config):
    if checksum(archive) != manifest["archive_sha256"]:
        raise ValueError("Unexpected public archive digest")
    with TemporaryDirectory() as tmp, ZipFile(archive) as z:
        for i, item in enumerate(manifest["bags"]):
            member = z.getinfo(item["member"])
            if member.file_size > 512 * 1024**2:
                raise ValueError("Oversized public recording")
            path = Path(tmp) / f"{i}.db3"
            with z.open(member) as src, path.open("xb") as out:
                shutil.copyfileobj(src, out)
            info, tracks = read_bag(path, item["scan"], item["odom"], item["sha256"])
            yield analyze(item["id"], info, tracks, config)


def run(output, *, archive=None, bag=None, scan=None, odom=None, window=EXAMPLE, verify=False):
    config = policy(window)
    if bool(archive) == bool(bag) or (archive and (scan or odom)):
        raise ValueError("Select exactly one source. Topic overrides apply only to local bags.")
    manifest = None
    if archive:
        manifest = json.loads(MANIFEST.read_bytes())
        rows = list(public_rows(archive, manifest, config))
    else:
        info, tracks = read_bag(bag, scan, odom)
        rows = [analyze("local", info, tracks, config)]
    result = {
        "schema_version": "edge-preflight/v1",
        "scope": "offline_unlabelled",
        "admission_eligible": False,
        "manifest": manifest,
        "window": config.model_dump(mode="json"),
        "recordings": rows,
    }
    directory(output, verify)
    artifact(output / "preflight.json", encode(result), verify)
    artifact(output / "index.html", render(result).encode(), verify)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sources = parser.add_mutually_exclusive_group(required=True)
    sources.add_argument("--public-archive", type=Path)
    sources.add_argument("--bag", type=Path)
    parser.add_argument("--scan-topic")
    parser.add_argument("--odom-topic")
    parser.add_argument("--window", type=Path, default=EXAMPLE)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    result = run(
        args.output,
        archive=args.public_archive,
        bag=args.bag,
        scan=args.scan_topic,
        odom=args.odom_topic,
        window=args.window,
        verify=args.verify,
    )
    for row in result["recordings"]:
        print(row["id"], row["status"], row["classes"], "outside_window", row["outside_window"])


if __name__ == "__main__":
    main()
