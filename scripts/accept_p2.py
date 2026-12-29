"""Reproduce the P2 offline subset with the installed distribution. No remote calls."""

import argparse
import shutil
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

from evals.deployment.cases import load
from evals.deployment.score import compare
from evals.deployment.view import render
from evals.edge_clips import artifact
from evals.smoother_archive import inventory
from nav2_triage.adapters.recording.db3 import read_db3
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.intake import intake
from nav2_triage.application.motion_review import review_motion
from nav2_triage.application.preflight import preflight
from nav2_triage.diagnostics.baseline import diagnose
from nav2_triage.diagnostics.stamp_trace import trace_stamps
from nav2_triage.domain.verdict import Rules
from scripts import agent_value, p2_receipt
from scripts.compare_edge import directory, encode
from scripts.make_motion_bag import make_bag
from scripts.make_stamp_cases import scenario, write_case

ROOT = Path(__file__).resolve().parents[1]
READER = McapReader()


def recordings(work):
    source = work / "robot.mcap"
    shutil.copyfile(ROOT / "examples/incidents/stale.mcap", source)
    settings = dict(target_path=ROOT / "examples/collector/target.json", clock="simulation")
    review = intake(source, READER, **settings)
    manifest = work / "manifest.json"
    result = intake(source, READER, **settings, confirm=review.review_sha256, output=manifest)
    confirmed = result.saved and preflight(manifest, READER).input_sha256 == review.review_sha256
    bag = work / "motion.db3"
    make_bag(bag, stamped=True)
    motion = review_motion(bag, read_db3, "/speed", "/wheel")
    (event,) = motion.events
    findings = {f.kind: f.count for f in motion.stamp_findings if f.signal == "/speed"}
    return dict(
        intake="confirmed" if confirmed else "failed",
        db3=event.outcome,
        db3_changed=findings.get("changed"),
        db3_repeated=findings.get("repeated"),
    )


def trace_suite(folder, verify):
    paths = {}
    outputs = []
    unknown = 0
    for name in p2_receipt.PATHS:
        target = folder / name
        if not verify:
            write_case(target, scenario(name))
        snapshot = preflight(target / "manifest.json", READER)
        trace = trace_stamps(snapshot, Rules())
        paths[name] = trace.paths[0].outcome
        unknown += diagnose(snapshot).decision.verdict == "inconclusive"
        outputs.append([e.sample.payload_sha256 for e in snapshot.evidence if e.role == "output"])
    if not outputs[0] or not outputs[0] == outputs[1] == outputs[2]:
        raise ValueError("Final command streams differ")
    return dict(stamp_paths=paths, unconfirmed_stops=unknown)


def run(folder, verify=False):
    directory(folder, verify)
    build = version("nav2-triage")
    with TemporaryDirectory() as tmp:
        results = recordings(Path(tmp))
    results.update(trace_suite(folder, verify))
    results["source_catalogs"] = len(inventory())
    value = agent_value.compare(folder / "strategy", verify=verify)
    results["verified_masks"] = {
        name: r["verified"] for name, r in value["probes"]["mask_summary"].items()
    }
    sample, cases = load()
    audit = compare(sample, cases)
    results["same_stamp"] = [
        sample["arms"][a]["motion"]["same_stamp"] for a in ("parent", "default", "enabled")
    ]
    results["tool_checks"] = {k: p["summary"]["checks"] for k, p in audit["policies"].items()}
    directory(folder / "deployment", verify)
    artifact(folder / "deployment/audit.json", encode(audit), verify)
    artifact(folder / "deployment/index.html", render(audit).encode(), verify)
    artifact(folder / "index.html", (ROOT / "scripts/p2_index.html").read_bytes(), verify)

    def read(name):
        path = folder / name
        if path.is_symlink() or path.parent.is_symlink() or path.parent.is_junction():
            raise ValueError("Expected regular P2 artifact")
        return path.read_bytes()

    receipt = dict(
        schema=p2_receipt.SCHEMA,
        scope="offline_synthetic_and_snapshot",
        build=build,
        model_requests=0,
        results=results,
        files={n: sha256(read(n)).hexdigest() for n in p2_receipt.MEMBERS},
    )
    p2_receipt.validate(receipt, build, read)
    artifact(folder / "receipt.json", encode(receipt), verify)
    return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    result = run(args.output, args.verify)
    print(result["build"], result["scope"], "verified" if args.verify else "created", args.output)
