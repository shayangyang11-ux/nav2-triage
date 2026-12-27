"""Build an isolated comparison kit or audit its measurements on the workstation."""

import argparse
import io
import json
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile, ZipInfo

from edge.linear import Model, unique
from evals.edge_clips import artifact
from evals.edge_gate import CANDIDATE, CANDIDATE_PIN
from scripts.compare_edge import PIN, REFERENCE, directory, encode
from scripts.evaluate_edge import ROOT

MODULES = ("__init__", "bench", "bench_cases", "runtime", "worker", "timing", "sensing", "linear")
MODELS = {"current": (REFERENCE, PIN), "candidate": (CANDIDATE, CANDIDATE_PIN)}


def package():
    # Store without compression so an independently built package has the same hash.
    files = {
        f"edge/{name}.py": (ROOT / f"edge/{name}.py").read_bytes().replace(b"\r\n", b"\n")
        for name in MODULES
    }
    files["__main__.py"] = b"from edge.bench import main\nif __name__ == '__main__':\n    main()\n"
    files["LICENSE"] = (ROOT / "LICENSE").read_bytes().replace(b"\r\n", b"\n")
    files["manifest.json"] = encode({"models": {k: pin for k, (_, pin) in MODELS.items()}})
    for name, (path, pin) in MODELS.items():
        data = path.read_bytes()
        if sha256(data).hexdigest() != pin:
            raise ValueError("Unexpected model weights")
        files[name + ".json"] = data
    stream = io.BytesIO()
    with ZipFile(stream, "w", ZIP_STORED) as archive:
        for name, data in sorted(files.items()):
            info = ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data)
    return stream.getvalue()


def audit(source, pin, output, target, verify=False, *, window=None):
    from edge.bench_cases import CASES
    from edge.collector_guard import digest
    from evals.edge_bench import assess
    from evals.edge_bench_view import render
    from evals.edge_window_check import policy, project

    with source.open("rb") as stream:
        raw = stream.read(131073)
    if len(raw) > 131072 or sha256(raw).hexdigest() != pin:
        raise ValueError("Result exceeds size limit or differs from device receipt")
    data = json.loads(raw, object_pairs_hook=unique)
    models = {k: Model.load(path, digest) for k, (path, digest) in MODELS.items()}
    report = assess(data, sha256(package()).hexdigest(), models, target)
    report["receipt_sha256"] = pin
    if window:
        config = policy(window)
        report["window"] = config.model_dump(mode="json")
        report["window_sha256"] = digest(report["window"])
        for row, case in zip(report["rows"], CASES, strict=True):
            row["window"] = project(case, config)
    directory(output, verify)
    artifact(output / "assessment.json", encode(report), verify)
    artifact(output / "index.html", render(report).encode(), verify)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    build = commands.add_parser("build")
    build.add_argument("--output", type=Path, required=True)
    check = commands.add_parser("audit")
    check.add_argument("--result", type=Path, required=True)
    check.add_argument("--sha256", required=True)
    check.add_argument(
        "--target", choices=("linux-arm64", "linux-x64", "windows-x64"), default="linux-arm64"
    )
    check.add_argument("--output", type=Path, required=True)
    check.add_argument("--verify", action="store_true")
    check.add_argument(
        "--window", type=Path, help="Check an observation-triggered NT-013 capture policy"
    )
    check.add_argument("--require-fit", action="store_true")
    args = parser.parse_args()
    if args.action == "build":
        binary = package()
        args.output.parent.mkdir(parents=True, exist_ok=True)
        artifact(args.output, binary, False)
        print(sha256(binary).hexdigest(), args.output)
    else:
        report = audit(
            args.result, args.sha256, args.output, args.target, args.verify, window=args.window
        )
        print(json.dumps(report["summary"], indent=2))
        if args.require_fit and report["summary"]["candidate"]["status"] != "bench_pass":
            raise SystemExit(2)


if __name__ == "__main__":
    main()
