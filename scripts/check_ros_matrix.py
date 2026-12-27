"""Verify the CLI's chain rules from fixtures or isolated Humble and Jazzy containers."""

import argparse
import json
import subprocess
import sys
from pathlib import Path

from nav2_triage.application.chain_check import check_chain
from nav2_triage.application.ports import InputError

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "examples/graph"
EXPECTED = {
    "connected": ("matched", None, ()),
    "interrupted": (
        "blocked",
        "smoothed",
        ("smoothed:incompatible_reliability", "output:wrong_subscriber"),
    ),
}


def capture(distro, case):
    if distro == "offline":
        return (FIXTURES / f"{case}.json").read_bytes()
    process = subprocess.run(
        [
            "docker",
            "compose",
            "-f",
            str(ROOT / "compose.ros.yaml"),
            "run",
            "--rm",
            "-T",
            distro,
            "python3",
            "/check/ros2_chain_smoke.py",
            case,
        ],
        cwd=ROOT,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        timeout=600,
        check=True,
    )
    return process.stdout


def verify(destination, distro, case):
    prefix = destination / f"{distro}-{case}"
    raw = capture(distro, case)
    path = prefix.with_suffix(".json")
    with path.open("xb") as output:
        output.write(raw)
    result = check_chain(path, FIXTURES / "target.json")
    with prefix.with_suffix(".check.json").open("x", encoding="utf-8") as output:
        output.write(result.model_dump_json(indent=2) + "\n")
    if distro != "offline" and result.ros_distro != distro:
        raise ValueError("Container reported a different ROS distribution")
    observed = (result.status, result.first_blocked_role, result.blockers)
    if observed != EXPECTED[case] or result.notes:
        raise ValueError(f"Unexpected chain verdict. Inspect {prefix.name}.check.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--offline", action="store_true", help="Only read repository fixtures")
    mode.add_argument("--docker", action="store_true", help="Run Humble and Jazzy using Compose")
    parser.add_argument("--output", type=Path, required=True, help="New evidence directory")
    args = parser.parse_args()
    try:
        args.output.mkdir(parents=True, exist_ok=False)
    except OSError:
        parser.error("Choose a new writable directory")
    runs = []
    for distro in ("offline",) if args.offline else ("humble", "jazzy"):
        for case in EXPECTED:
            try:
                verify(args.output, distro, case)
                error = None
            except (OSError, subprocess.SubprocessError, InputError, ValueError) as exc:
                error = type(exc).__name__
                print(f"{distro} {case}: {exc}", file=sys.stderr)
            runs.append(
                {"environment": distro, "case": case, "passed": error is None, "error": error}
            )
    report = {"mode": "offline" if args.offline else "docker", "runs": runs}
    text = json.dumps(report, indent=2) + "\n"
    with (args.output / "summary.json").open("x", encoding="utf-8") as output:
        output.write(text)
    print(text, end="")
    return 0 if all(run["passed"] for run in runs) else 1


if __name__ == "__main__":
    sys.exit(main())
