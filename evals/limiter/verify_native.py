"""Rebuild host-generated witnesses against each pinned header on Linux."""

import argparse
import json
import os
import subprocess
import tempfile
from pathlib import Path

from .capture import VERSIONS, prepare, sha, sources, suite
from .export import regression
from .score import compare

CHECK = """
set -euo pipefail
test "$$" -eq 1
for case in axis ramp; do
  for v in before after; do
    dir="$case/$v"
    g++ -std=c++17 -I"$dir" "$case.cpp" -lgtest_main -lgtest -pthread -o "$dir/verify"
    rc=0
    "$dir/verify" --gtest_output="xml:$dir/results.xml" || rc=$?
    if ((rc>1)); then exit "$rc"; fi
    echo "$rc" > "$dir/results.exit"
  done
done
"""


def check(cache, record):
    if os.geteuid() == 0:
        raise RuntimeError("Run as a regular user")
    # Recompute every observation. Never build supplied C++ or insert unchecked text.
    plans = json.loads((record / "report.json").read_bytes())["plans"]
    report = compare(plans)
    verified = {}
    with tempfile.TemporaryDirectory(dir="/tmp") as temp:
        root = Path(temp)
        prepare(root, cache)
        for case in sources():
            data = regression(case, report["cases"][case])
            if data != (record / f"{case}.cpp").read_bytes():
                raise ValueError("Export mismatch")
            (root / f"{case}.cpp").write_bytes(data)
            verified[case] = {"sha256": sha(data)}
        subprocess.run(
            [
                "timeout",
                "90",
                "unshare",
                "-Urnipf",
                "--kill-child",
                "--mount-proc",
                "prlimit",
                "--as=4294967296",
                "--cpu=60",
                "--core=0",
                "--fsize=16777216",
                "--",
                "bash",
                "-c",
                CHECK,
            ],
            env={
                "PATH": "/usr/sbin:/usr/bin:/bin",
                "HOME": temp,
                "TMPDIR": temp,
                "LANG": "C.UTF-8",
            },
            cwd=root,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            check=True,
        )
        for case in sources():
            for version in VERSIONS:
                result = suite(root / case / version, "results")
                if any(ok != (version == "after") for ok in result.values()):
                    raise ValueError("Non-discriminating regression")
                verified[case][version] = result
            if verified[case]["before"].keys() != verified[case]["after"].keys():
                raise ValueError("Test set changed")
    return verified


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--source", type=Path)
    group.add_argument("--fetch", action="store_true")
    args = parser.parse_args()
    print(json.dumps(check(args.source, args.report), indent=2))
