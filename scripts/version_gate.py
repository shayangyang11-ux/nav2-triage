"""Run a registered publisher version against a frozen regression case."""

import argparse
import difflib
import json
import subprocess
import sys
from pathlib import Path

from nav2_triage.adapters.storage.git_project import LocalGit
from nav2_triage.application.experiments.patch_regression import build_schedule
from nav2_triage.application.experiments.suite import EXIT_CODES
from nav2_triage.application.experiments.version_gate import (
    CandidateVersion,
    GitSource,
    bind,
    compare,
)
from nav2_triage.application.ports import InputError
from nav2_triage.application.project_diff import validate_project_path
from nav2_triage.application.repair_patch import check_location
from nav2_triage.interfaces.case_report import error_junit
from nav2_triage.interfaces.version_gate import junit, render
from scripts.jazzy_bench.bridge_profile import trusted_sources
from scripts.jazzy_bench.bridge_versions import VERSIONS, candidate_source
from scripts.regression_case import RUN_EVIDENCE, check_files, open_case
from scripts.run_jazzy import collect, execute, write
from scripts.run_patch_regression import authorize, check_exits, evidence, fixture

GATE_EVIDENCE = ("request.json", "candidate.diff", "gate.json", *RUN_EVIDENCE)


def select(args):
    data = candidate_source(args.candidate)
    digest = VERSIONS[args.candidate]
    if (not args.demo or args.candidate_sha256 is not None) and args.candidate_sha256 != digest:
        raise InputError(
            "version_identity",
            "Confirm the new candidate digest independently of the prior approval",
        )
    git = None
    if args.candidate_repo:
        validate_project_path(args.path, {".py"})
        revision = LocalGit().snapshot(args.candidate_repo, args.revision, (args.path,))
        if revision.files.get(args.path) != data:
            raise InputError(
                "version_source", "Pinned candidate does not match the registered source"
            )
        git = GitSource(commit=revision.commit, path=args.path)
    return CandidateVersion(name=args.candidate, sha256=digest, git=git)


def difference(candidate):
    before = trusted_sources()["bridge_after.py"]
    after = candidate_source(candidate.name)
    return "".join(
        difflib.unified_diff(
            before.decode().splitlines(True),
            after.decode().splitlines(True),
            fromfile="a/scan_bridge.py",
            tofile="b/scan_bridge.py",
        )
    )


def _read(folder, name):
    path = folder / name
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 65536:
        raise InputError("gate_file", "Invalid trace or environment record")
    return json.loads(path.read_bytes())


def check_environment(origin, captures):
    a, b = (_read(root, "environment.json") for root in (origin, captures))
    for field in (
        "nav2_sha256",
        "core_sha256",
        "nav2",
        "gazebo",
        "limits",
        "profile",
        "wall_seconds",
    ):
        if a[field] != b[field]:
            raise InputError("gate_environment", "Monitor binary, isolation or simulator changed")
    for i in range(12):
        name = f"trial-{i}.json"
        params = [
            json.dumps(_read(root, name)["params"], sort_keys=True) for root in (origin, captures)
        ]
        if params[0] != params[1]:
            raise InputError("gate_protection", "Monitor configuration differs from the reference")


def run(args, root, case, reference, request):
    verify = args.action == "verify"
    if verify:
        check_files(root, GATE_EVIDENCE)
    schedule = build_schedule(case.spec.trial)
    inputs = fixture(case.spec.trial, schedule)
    for name, content in (
        ("request.json", request.model_dump_json(indent=2)),
        ("plan.json", inputs["plan.json"]),
        ("stimuli.json", inputs["stimuli.json"]),
        ("candidate.diff", difference(request.candidate)),
    ):
        evidence(root, name, content, verify)
    captures = root / "captures"
    if not verify:
        execute(schedule, captures, bridge=True, version=request.candidate.name)
    check_exits(schedule, captures)
    check_environment(args.source / "origin/captures", captures)
    sources = {"before": request.control_sha256, "after": request.candidate.sha256}
    index, report, receipt = collect(schedule, captures, bridge_sources=sources, version_gate=True)
    gate = compare(case, reference, request, report, receipt)
    for name, obj in (
        ("captures/captures.json", index),
        ("review.json", report),
        ("receipt.json", receipt),
    ):
        evidence(root, name, obj.model_dump_json(indent=2), verify)
    if select(args) != request.candidate or open_case(args, authorize(args)) != (case, reference):
        raise InputError("gate_changed", "Approval or candidate revision changed during comparison")
    if not verify:
        write(root / "index.html", render(gate, report))
        write(root / "junit.xml", junit(gate))
    evidence(root, "gate.json", gate.model_dump_json(indent=2), verify)
    return gate


def parse_args(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("run", "verify"))
    parser.add_argument("source", type=Path, help="Regression case directory")
    parser.add_argument("--candidate", required=True, choices=sorted(VERSIONS))
    parser.add_argument("--candidate-sha256", help="Required for approved-workspace comparisons")
    parser.add_argument("--candidate-repo", type=Path)
    parser.add_argument("--revision")
    parser.add_argument("--path", help="Repository-relative file in the selected revision")
    access = parser.add_mutually_exclusive_group(required=True)
    access.add_argument("--demo", action="store_true")
    access.add_argument("--workspace", type=Path)
    parser.add_argument("--repository", type=Path)
    parser.add_argument("--expected")
    destination = parser.add_mutually_exclusive_group(required=True)
    destination.add_argument("--output", type=Path)
    destination.add_argument("--recorded", type=Path)
    args = parser.parse_args(argv)
    if (args.action == "run") != bool(args.output):
        parser.error("Use run with --output or verify with --recorded")
    if args.demo and (args.repository or args.expected is not None):
        parser.error("Demo cases do not use workspace approval")
    if args.workspace and not (args.repository and args.expected and args.candidate_sha256):
        parser.error("Provide --repository, --expected and --candidate-sha256 for workspace cases")
    if sum(v is not None for v in (args.candidate_repo, args.revision, args.path)) not in (0, 3):
        parser.error("Use --candidate-repo, --revision and --path together")
    return args


def main(argv=None):
    args = parse_args(argv)
    created = False
    live = False
    try:
        root = (args.output or args.recorded).resolve()
        if args.output:
            for parent in (args.source, args.workspace, args.repository, args.candidate_repo):
                if parent:
                    check_location(root, parent)
            root.mkdir(parents=True, exist_ok=False)
            created = True
        elif (root / "failure.json").exists() or not (root / "gate.json").is_file():
            raise InputError("missing_gate", "No complete gate record")
        version = select(args)
        case, reference = open_case(args, authorize(args))
        request = bind(case, version)
        live = created
        gate = run(args, root, case, reference, request)
    except (
        InputError,
        ValueError,
        OSError,
        TypeError,
        KeyError,
        subprocess.SubprocessError,
    ) as exc:
        code = exc.code if isinstance(exc, InputError) else type(exc).__name__
        print(f"blocked | {code} | {exc}", file=sys.stderr)
        if created:
            try:
                write(root / "failure.json", json.dumps({"issue": code, "decision": "blocked"}))
                if not (root / "junit.xml").exists():
                    write(root / "junit.xml", error_junit(code))
            except OSError:
                return 3
        return 3 if live else 2
    print(f"{args.action} | {version.name} | {gate.status} | {root / 'gate.json'}")
    return EXIT_CODES[gate.status]


if __name__ == "__main__":
    raise SystemExit(main())
