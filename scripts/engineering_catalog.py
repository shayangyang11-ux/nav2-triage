"""Prepare a trusted workbench project and offline evidence catalog outside the web server."""

import argparse
import tempfile
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

from nav2_triage.application.experiments.bench import BenchReceipt
from nav2_triage.application.experiments.catalog import Catalog, RecordedVersion
from nav2_triage.application.experiments.simulation import SimulationReview
from nav2_triage.application.monitor_readback import MonitorReadback
from nav2_triage.application.workbench.engineering import Project
from nav2_triage.application.workbench.source_review import InquirySettings
from nav2_triage.bootstrap import local_runtime
from scripts import make_project_example, version_gate
from scripts.regression_case import open_case
from scripts.run_patch_regression import authorize

ROOT = Path(__file__).resolve().parents[1]


def collect(source, recordings, access, git_sources=None):
    items = []
    for name, folder in recordings:
        git = []
        if git_sources and name in git_sources:
            repo, revision, path = git_sources[name]
            git = ["--candidate-repo", repo, "--revision", revision, "--path", path]
        args = version_gate.parse_args(
            [
                "verify",
                str(source),
                *access,
                *git,
                "--candidate",
                name,
                "--candidate-sha256",
                version_gate.VERSIONS[name],
                "--recorded",
                str(folder),
            ]
        )
        case, reference = open_case(args, authorize(args))
        request = version_gate.bind(case, version_gate.select(args))
        gate = version_gate.run(args, folder, case, reference, request)
        items.append(
            RecordedVersion(
                gate=gate,
                review=SimulationReview.model_validate_json((folder / "review.json").read_bytes()),
                receipt=BenchReceipt.model_validate_json((folder / "receipt.json").read_bytes()),
                diff=version_gate.difference(request.candidate),
            )
        )
    return Catalog(case=case, reference=reference, versions=tuple(items))


def publish(folder, project, catalog):
    data = (catalog.model_dump_json() + "\n").encode()
    with (folder / "catalog.json").open("xb") as stream:
        stream.write(data)
    project = project.model_copy(update={"catalog_sha256": sha256(data).hexdigest()})
    with (folder / "project.json").open("xb") as stream:
        stream.write((project.model_dump_json(indent=2) + "\n").encode())


def demo_catalog():
    with tempfile.TemporaryDirectory() as temp:
        recordings = []
        for name in ("relay_v2", "freeze_v2", "retime_v2"):
            dest = Path(temp) / name
            with ZipFile(ROOT / f"tests/fixtures/version-gate/{name}.zip") as archive:
                for member in version_gate.GATE_EVIDENCE:
                    if archive.getinfo(member).file_size > 512 * 1024:
                        raise ValueError("Oversized demo artifact")
                    path = dest / member
                    path.parent.mkdir(exist_ok=True, parents=True)
                    path.write_bytes(archive.read(member))
            recordings.append((name, dest))
        return collect(ROOT / "examples/regression/bridge", recordings, ["--demo"])


def demo(folder):
    catalog = demo_catalog()
    make_project_example.create(folder / "project")
    publish(
        folder,
        Project(
            repository="project",
            revision="publisher",
            launch="launch/monitor.launch.xml",
            sources=("src/scan_bridge.py",),
            demo=True,
            inquiry=InquirySettings(
                demo_comparison=MonitorReadback.model_validate_json(
                    (ROOT / "examples/configuration/runtime/py-readback.json").read_bytes()
                )
            ),
        ),
        catalog,
    )
    runtime = local_runtime(folder / "desk.sqlite")
    with runtime.queue.owner(False):
        case = runtime.bench.create(
            ROOT / "examples/configuration/single.json", "AMR-01 · 激光扫描时间戳异常"
        )
        d = runtime.queue.detail(case.case_id)
        runtime.queue.admit("start", d.current_revision_id, d.case.version, "demo", None)
        runtime.execute(runtime.queue.claim())
        if not runtime.queue.detail(case.case_id).selected_run_id:
            raise ValueError("Demo investigation did not complete")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--demo", action="store_true")
    modes.add_argument("--workspace", type=Path)
    parser.add_argument("--repository", type=Path)
    parser.add_argument("--expected")
    parser.add_argument("--source", type=Path)
    parser.add_argument("--recorded", nargs=2, metavar=("CANDIDATE", "DIRECTORY"), action="append")
    parser.add_argument(
        "--git-source",
        nargs=4,
        metavar=("CANDIDATE", "REPO", "REVISION", "PATH"),
        action="append",
        default=[],
    )
    args = parser.parse_args()
    if args.demo:
        if any((args.repository, args.expected, args.source, args.recorded, args.git_source)):
            parser.error("Demo takes only --output")
        args.output.mkdir(parents=True, exist_ok=False)
        demo(args.output)
    else:
        if not all((args.repository, args.expected, args.source, args.recorded)):
            parser.error("Specify --repository, --expected, --source and --recorded NAME DIRECTORY")
        if len(args.recorded) > 12 or any(n not in version_gate.VERSIONS for n, _ in args.recorded):
            parser.error("Select up to 12 registered versions")
        sources = {name: entry for name, *entry in args.git_source}
        names = {name for name, _ in args.recorded}
        if (
            len(names) != len(args.recorded)
            or len(sources) != len(args.git_source)
            or not sources.keys() <= names
        ):
            parser.error("Use one recording and at most one matching Git identity per candidate")
        from nav2_triage.adapters.storage.patches import LocalPatches

        bundle, _, _ = LocalPatches().read(args.workspace)
        plan = bundle.preview.plan
        project = Project(
            repository=str(args.repository.resolve()),
            revision=plan.launch.inputs.commit,
            launch=plan.launch.inputs.launch,
            sources=tuple(f.path for f in plan.index.files),
        )
        catalog = collect(
            args.source,
            [(n, Path(p)) for n, p in args.recorded],
            [
                "--workspace",
                str(args.workspace),
                "--repository",
                str(args.repository),
                "--expected",
                args.expected,
            ],
            sources,
        )
        args.output.mkdir(parents=True, exist_ok=False)
        publish(args.output, project, catalog)
    print(args.output.resolve() / "project.json")


if __name__ == "__main__":
    main()
