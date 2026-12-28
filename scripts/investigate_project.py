"""EA-015. Inspect an explicitly scoped local Git project without running its code."""

import argparse
from pathlib import Path

from evals.edge_clips import artifact
from evals.project_inquiry import investigate
from evals.project_inquiry_view import render
from nav2_triage.adapters.recording.launch import StaticLaunch
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.adapters.storage.git_project import LocalGit
from nav2_triage.application.launch_trace import prepare_launch
from nav2_triage.application.monitor_readback import review_readback
from nav2_triage.application.ports import InputError
from nav2_triage.application.publisher_flow import project_modules
from nav2_triage.application.stop_inquiry import digest
from scripts.compare_edge import directory, encode


def run(
    incident,
    repository,
    revision,
    launch,
    shares,
    source_root,
    entry,
    modules,
    folder,
    *,
    readback=None,
    same_clock=False,
    verify=False,
):
    if same_clock and not readback:
        raise ValueError("A clock assertion requires a readback")
    project = LocalGit()
    paths = project_modules(source_root, (entry, *modules))
    # Resolve the symbolic reference once. A branch move must not splice a different helper.
    context = prepare_launch(
        incident,
        repository,
        revision,
        launch,
        shares,
        McapReader(),
        project,
        StaticLaunch(),
        run_id=digest("ea015/v1", launch, shares, paths, entry)[:32],
    )
    runtime = review_readback(context, readback, same_clock=same_clock) if readback else None
    report = investigate(context, runtime, project, repository, paths, entry)
    directory(folder, verify)
    artifact(folder / "inquiry.json", encode(report), verify)
    artifact(folder / "launch.json", encode(context.trace.model_dump(mode="json")), verify)
    artifact(folder / "index.html", render(report), verify)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("incident", type=Path)
    parser.add_argument("repository", type=Path)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--launch", required=True)
    parser.add_argument("--share", action="append", default=[], metavar="PACKAGE=DIR")
    parser.add_argument("--source-root", default=".")
    parser.add_argument("--entry", required=True)
    parser.add_argument("--module", action="append", default=[])
    parser.add_argument("--readback", type=Path)
    parser.add_argument("--same-clock", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    shares = {}
    for item in args.share:
        key, _, path = item.partition("=")
        if not key or not path or key in shares:
            parser.error("Expected distinct PACKAGE=DIR mappings")
        shares[key] = path
    try:
        report = run(
            args.incident,
            args.repository,
            args.revision,
            args.launch,
            shares,
            args.source_root,
            args.entry,
            args.module,
            args.output,
            readback=args.readback,
            same_clock=args.same_clock,
            verify=args.verify,
        )
    except InputError as exc:
        parser.error(exc.code + ": " + str(exc))
    except (OSError, ValueError, RecursionError):
        parser.error("Check output directory, clock assertion or evidence consistency")
    print(report["next_check"], report["commit"], "source files", report["files_read"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
