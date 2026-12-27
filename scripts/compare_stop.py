"""EA-012: replay a verified repair campaign, optionally auditing public DB3 coverage."""

import argparse
import json
from pathlib import Path

from evals.edge_clips import artifact
from evals.stop_compare import evaluate
from evals.stop_sources import bench
from evals.stop_view import render
from nav2_triage.application.ports import InputError
from scripts.compare_edge import directory, encode
from scripts.edge_preflight import MANIFEST, public_tracks


def coverage(archive):
    manifest = json.loads(MANIFEST.read_bytes())
    rows = []
    for name, info, tracks in public_tracks(archive, manifest, False):
        topics = info["topics"]
        rows.append(
            dict(
                recording=name,
                sha256=info["sha256"],
                scan=len(tracks["scan"]),
                odom=len(tracks["odom"]),
                cmd_vel=topics.get("/cmd_vel", {}).get("count", 0),
                monitor=sum(
                    t["count"]
                    for t in topics.values()
                    if t["type"] == "nav2_msgs/msg/CollisionMonitorState"
                ),
                decision="unbound",
                missing=[
                    "paired_commands",
                    "monitor_binding",
                    "runtime_parameters",
                    "synchronized_probes",
                ],
            )
        )
    return dict(
        scope="inventory_only",
        doi=manifest["doi"],
        license=manifest["license"],
        creator=manifest["creator"],
        archive_sha256=manifest["archive_sha256"],
        recordings=rows,
    )


def run(root, output, *, archive=None, verify=False):
    report = evaluate(bench(root))
    report["public"] = coverage(archive) if archive else None
    page = render(report).encode()
    directory(output, verify)
    artifact(output / "comparison.json", encode(report), verify)
    artifact(output / "index.html", page, verify)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--bench", type=Path, required=True, help="Completed run_jazzy --adapter-repair directory"
    )
    parser.add_argument("--public-archive", type=Path, help="Separate ROSBOT PLUS source inventory")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    try:
        result = run(args.bench, args.output, archive=args.public_archive, verify=args.verify)
    except (OSError, ValueError, InputError, KeyError, TypeError) as exc:
        parser.error(str(exc))
    print("trial pairs", result["indistinguishable_pairs"])
    print("checks", result["checks"])
    print("masks", len(result["masks"]), result["scores"])
    if result["public"]:
        print("inventory only", len(result["public"]["recordings"]))
    n = len(result["cases"])
    if (
        any(s["errors"] for s in result["scores"].values())
        or any(
            any(
                s[field] != n
                for field in (
                    "complete_matches",
                    "withheld_matches",
                    "conflicts_held",
                    "hidden_motion_held",
                )
            )
            or s["partial_unsupported_claims"]
            for s in result["checks"].values()
        )
        or result["checks"]["planner"]["partial_conflicts_found"] != 4 * n
    ):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
