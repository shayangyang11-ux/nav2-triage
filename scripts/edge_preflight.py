"""EA-009: offline capture preflight for a local rosbag2 DB3 or the pinned public archive."""

import argparse
import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from evals import edge_investigation
from evals.edge_clips import artifact
from evals.edge_preflight import analyze
from evals.edge_preflight_view import render
from evals.edge_rosbag import checksum, read_bag
from evals.edge_window_check import policy
from scripts.compare_edge import directory, encode
from scripts.evaluate_edge import EXAMPLE, ROOT

MANIFEST = ROOT / "examples/edge/rosbot-plus.json"


def public_tracks(archive, manifest, investigate):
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
            imu = manifest.get("imu_topics", {}).get(item["id"]) if investigate else None
            info, tracks = read_bag(path, item["scan"], item["odom"], item["sha256"], imu=imu)
            yield item["id"], info, tracks


def run(
    output,
    *,
    archive=None,
    bag=None,
    scan=None,
    odom=None,
    window=EXAMPLE,
    verify=False,
    investigate=False,
    compare_policy=False,
    imu=None,
    focus=None,
):
    config = policy(window)
    if compare_policy and not investigate:
        raise ValueError("--compare-policy requires --investigate")
    if bool(archive) == bool(bag) or (archive and (scan or odom)):
        raise ValueError("Select exactly one source. Topic overrides apply only to local bags.")
    manifest = None
    if (focus is not None or imu is not None) and (not investigate or archive):
        raise ValueError("Topic overrides and row selection require --bag and --investigate")
    rows = []
    reviews = []
    if archive:
        manifest = json.loads(MANIFEST.read_bytes())
        if not investigate:
            manifest.pop("imu_topics", None)
        inputs = public_tracks(archive, manifest, investigate)
    else:
        inputs = [("local", *read_bag(bag, scan, odom, imu=imu))]
    for name, info, tracks in inputs:
        row = analyze(name, info, tracks, config)
        rows.append(row)
        if investigate:
            reviews.append(edge_investigation.review(row, tracks, config, focus, compare_policy))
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
    if investigate:
        from evals.edge_investigation_view import render_review

        report = edge_investigation.report(result, reviews)
        if report["comparison"] is not None:
            print("policy comparison", report["comparison"])
        artifact(output / "investigation.json", encode(report), verify)
        artifact(output / "investigation.html", render_review(report).encode(), verify)
        for record in reviews:
            print(record["id"], record["findings"], "unreviewed", record["unreviewed"])
    artifact(output / "index.html", render(result, investigate=investigate).encode(), verify)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sources = parser.add_mutually_exclusive_group(required=True)
    sources.add_argument("--public-archive", type=Path)
    sources.add_argument("--bag", type=Path)
    parser.add_argument("--scan-topic")
    parser.add_argument("--odom-topic")
    parser.add_argument(
        "--investigate", action="store_true", help="Run bounded local sensor investigations"
    )
    parser.add_argument("--imu-topic", help="Optional independent IMU for a local DB3")
    parser.add_argument(
        "--compare-policy",
        action="store_true",
        help="Also replay fixed-order checks and a scan-clock rule",
    )
    parser.add_argument(
        "--focus-row",
        type=int,
        help="Inspect only the interval starting at this local scan message ID",
    )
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
        investigate=args.investigate,
        compare_policy=args.compare_policy,
        imu=args.imu_topic,
        focus=args.focus_row,
    )
    for row in result["recordings"]:
        print(row["id"], row["status"], row["classes"], "outside_window", row["outside_window"])


if __name__ == "__main__":
    main()
