"""EA-017. Local project review is offline. Only the pinned demo supports live calls."""

import argparse
from pathlib import Path

from evals.discovery_cases import examples, local
from evals.discovery_model import campaign, disclosure
from evals.discovery_review import Submission, evaluate, packet
from evals.discovery_view import render
from evals.edge_clips import artifact
from nav2_triage.application.inspect import load_document
from nav2_triage.application.ports import InputError
from scripts.compare_edge import directory, encode


def compare(
    folder,
    *,
    observations=None,
    repository=None,
    helper=None,
    proposal=None,
    record=None,
    timeout=None,
    verify=False,
    prepare=False,
):
    if (observations is None) != (repository is None):
        raise ValueError("Expected a paired observations file and a Git repository")
    if observations:
        if record or (prepare and proposal):
            raise ValueError("Local projects never use remote model records")
        cases = [local(observations, repository, helper)]
        if prepare:
            data = packet(cases[0])
            directory(folder, verify)
            artifact(folder / "request.json", encode(data), verify)
            return data
    else:
        if helper or proposal or prepare:
            raise ValueError("Expected a local project")
        cases = examples()
        if timeout is None:
            timeout = 500000000
    turns = campaign(record) if record else None
    submission = load_document(proposal, Submission) if proposal else None
    report = evaluate(cases, turns=turns, submission=submission, timeout=timeout)
    directory(folder, verify)
    artifact(folder / "review.json", encode(report), verify)
    artifact(folder / "index.html", render(report), verify)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--observations", type=Path)
    parser.add_argument("--repository", type=Path)
    parser.add_argument("--helper")
    parser.add_argument("--timeout-ns", type=int)
    parser.add_argument("--verify", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--prepare", action="store_true", help="Write a private source packet locally"
    )
    mode.add_argument("--proposal", type=Path)
    mode.add_argument("--record", type=Path, help="Use offline response records")
    mode.add_argument("--preview", action="store_true")
    mode.add_argument("--live", metavar="APPROVAL")
    args = parser.parse_args()
    if (args.live is not None or args.preview) and (
        args.observations
        or args.repository
        or args.helper
        or args.verify
        or args.timeout_ns is not None
    ):
        parser.error("Only the fixed synthetic snippets support live inference")
    if args.preview:
        print(encode(disclosure()).decode())
        return 0
    if not args.output:
        parser.error("Expected an output directory")
    try:
        if args.live is not None:
            turns = campaign(args.output, approval=args.live)
            print("requests", len(turns), "accepted", sum(t.status == "proposed" for t in turns))
            return int(len(turns) != 5 or any(t.status != "proposed" for t in turns))
        report = compare(
            args.output,
            observations=args.observations,
            repository=args.repository,
            helper=args.helper,
            proposal=args.proposal,
            record=args.record,
            timeout=args.timeout_ns,
            verify=args.verify,
            prepare=args.prepare,
        )
    except (ValueError, InputError, OSError, RecursionError) as exc:
        parser.error(
            "Check selected files, bindings, output or approval"
            if args.live is not None
            else str(exc)
        )
    if args.prepare:
        print("private request", report["request_sha256"])
    else:
        print(report["summary"], report["metering"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
