"""Draft, check or rerun a portable scan-bridge regression case."""

import argparse
import json
import subprocess
import sys
from pathlib import Path

from nav2_triage.application.experiments.regression_case import (
    RegressionCase,
    draft_case,
    evaluate_case,
)
from nav2_triage.application.experiments.suite import EXIT_CODES
from nav2_triage.application.inspect import load_document
from nav2_triage.application.ports import InputError
from nav2_triage.application.repair_patch import check_location
from nav2_triage.interfaces.case_report import error_junit, junit, render
from scripts.run_jazzy import write
from scripts.run_patch_regression import authorize, evaluate

# Never discover paths from a report. Exclude console logs, HTML and unrelated files.
RUN_EVIDENCE = (
    "plan.json",
    "stimuli.json",
    "review.json",
    "receipt.json",
    "captures/captures.json",
    "captures/environment.json",
    *(f"captures/{i}.status.json" for i in range(12)),
    *(f"captures/trial-{i}.{ext}" for i in range(12) for ext in ("json", "mcap")),
)
_FILES = ("trial.json", "adapter.diff", "regression.json", *RUN_EVIDENCE)


def check_files(root, files=_FILES):
    if (root / "failure.json").exists():
        raise InputError("incomplete_run", "A failed run cannot supply case evidence")
    folder = root / "captures"
    if folder.is_symlink() or folder.is_junction():
        raise InputError("case_link", "Linked evidence directories are not permitted")
    for name in files:
        path = root / name
        if path.is_symlink() or path.is_junction() or not path.is_file():
            raise InputError("case_file", "Expected a complete set of ordinary evidence files")
        limit = 16 * 1024 * 1024 if name.endswith(".mcap") else 512 * 1024
        if not 0 < path.stat().st_size <= limit:
            raise InputError("case_budget", "Evidence file outside the case budget")


def verified(args, root, trial):
    if root.is_symlink() or root.is_junction():
        raise InputError("case_link", "Expected an ordinary run directory")
    check_files(root)
    return evaluate(args, root, trial, True)


def extract(args, trial):
    original = args.source.resolve()
    result, report = verified(args, original, trial)
    case = draft_case(result, report)
    # Regenerate from the actual saved copy before publishing the draft.
    bundle = args.output / "origin"
    (bundle / "captures").mkdir(parents=True)
    for name in _FILES:
        with (original / name).open("rb") as src, (bundle / name).open("xb") as dst:
            limit = 16 * 1024 * 1024 if name.endswith(".mcap") else 512 * 1024
            data = src.read(limit + 1)
            if len(data) > limit:
                raise InputError("case_budget", "Evidence grew during extraction")
            dst.write(data)
    copied, review = verified(args, bundle, trial)
    if draft_case(copied, review) != case:
        raise InputError("case_drift", "Source changed during case generation")
    return case, evaluate_case(case, copied, review, "source_review"), "origin"


def open_case(args, trial):
    root = args.source.resolve()
    if (root / "case.json").is_symlink() or (root / "failure.json").exists():
        raise InputError("case_source", "Expected a complete standalone case")
    case = load_document(root / "case.json", RegressionCase)
    if case.spec.trial != trial:
        raise InputError("case_scope", "Input case differs from the authorized trial")
    result, report = verified(args, root / "origin", trial)
    if draft_case(result, report) != case:
        raise InputError("case_source", "Case was not derived from this verified evidence")
    return case, evaluate_case(case, result, report, "source_review")


def parse_args(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("draft", "verify", "run"))
    parser.add_argument(
        "source", type=Path, help="Completed patch run for draft, case directory otherwise"
    )
    parser.add_argument("--output", type=Path, required=True, help="New directory for results")
    parser.add_argument(
        "--recorded", type=Path, help="Also verify a completed rerun against this case"
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--demo", action="store_true", help="Use the built-in synthetic profile only")
    mode.add_argument("--workspace", type=Path)
    parser.add_argument("--repository", type=Path)
    parser.add_argument("--expected", help="Exact current approval ID")
    args = parser.parse_args(argv)
    if args.recorded and args.action != "verify":
        parser.error("--recorded is only valid with verify")
    if (args.demo and (args.repository or args.expected is not None)) or (
        args.workspace and not (args.repository and args.expected)
    ):
        parser.error("Use --repository and --expected together with --workspace only")
    return args


def main(argv=None):
    args = parse_args(argv)
    out = args.output = args.output.resolve()
    try:
        for parent in (args.source, args.workspace, args.repository, args.recorded):
            if parent:
                check_location(out, parent)
        out.mkdir(parents=True, exist_ok=False)
    except (OSError, InputError) as exc:
        print(f"invalid_output | {exc}", file=sys.stderr)
        return 2
    executing = False
    try:
        trial = authorize(args)
        folder = None
        if args.action == "draft":
            case, result, folder = extract(args, trial)
        else:
            case, result = open_case(args, trial)
            if args.recorded:
                recorded, review = verified(args, args.recorded.resolve(), trial)
                result = evaluate_case(case, recorded, review, "recording_review")
            elif args.action == "run":
                executing = True
                folder = "run"
                path = out / folder
                path.mkdir()
                live, review = evaluate(args, path, trial, False)
                result = evaluate_case(case, live, review, "fresh_run")
        write(out / "case-result.json", result.model_dump_json(indent=2))
        write(out / "index.html", render(case, result, folder=folder))
        write(out / "junit.xml", junit(result))
        write(out / "case.json", case.model_dump_json(indent=2))
    except (
        InputError,
        ValueError,
        KeyError,
        TypeError,
        OSError,
        subprocess.SubprocessError,
    ) as exc:
        code = exc.code if isinstance(exc, InputError) else type(exc).__name__
        state = "infra_error" if executing or isinstance(exc, OSError) else "evidence_rejected"
        print(f"{state} | {code} | {exc}", file=sys.stderr)
        try:
            write(out / "failure.json", json.dumps({"status": state, "issue": code}))
            if not (out / "junit.xml").exists():
                write(out / "junit.xml", error_junit(code))
        except OSError:
            return 3
        return 3 if state == "infra_error" else 2
    print(f"{result.mode} | {result.status} | {case.case_id} | {out / 'index.html'}")
    return EXIT_CODES[result.status]


if __name__ == "__main__":
    raise SystemExit(main())
