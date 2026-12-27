"""Exercise the installed CLI across process restarts, using public synthetic inputs only."""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(output: Path) -> None:
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    db = output / "workbench.sqlite"
    binary = Path(sys.executable).with_name("nav2-triage.exe" if os.name == "nt" else "nav2-triage")

    def call(*args):
        process = subprocess.run(
            [str(binary), *map(str, args), "--db", str(db), "--json"],
            cwd=ROOT,
            stdout=subprocess.PIPE,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            timeout=120,
            check=False,
        )
        data = json.loads(process.stdout)
        if process.returncode:
            raise SystemExit(data)
        return data

    first, second = "examples/investigation/tf.json", "examples/transforms/covered.json"
    ticket = call("case", "create", first, "--title", "AMR-01 | Stop during navigation")
    cid = ticket["case_id"]
    prior = call("investigate", first)["trace"]["run_id"]
    linked = call("case", "link", cid, prior, "--version", ticket["version"], "--revision", 1)
    current = call("investigate", second)["trace"]["run_id"]
    ticket = call(
        "case",
        "append",
        cid,
        second,
        "--version",
        linked["version"],
        "--relation",
        "supplement",
        "--reason",
        "Recheck TF coverage for the same synthetic event",
        "--source-run-id",
        prior,
        "--run-id",
        current,
    )
    if call("case", "verify", cid) != ticket:
        raise SystemExit("Case changed across processes")
    for n, run_id in enumerate((prior, current), 1):
        report = call("case", "report", cid, run_id, "--output", output / f"v{n}.html")
        snapshot = report["snapshot"]
        if snapshot["input_sha256"] != ticket["revisions"][n - 1]["material"]["input_sha256"]:
            raise SystemExit("Report fingerprint mismatch")
        print(f"V{n} {snapshot['incident_id']} {len(snapshot['evidence'])} records")
    (output / "case.json").write_text(json.dumps(ticket, indent=2) + "\n", encoding="utf-8")
    print(f"case_id={cid} version={ticket['version']}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    run(parser.parse_args().output)
