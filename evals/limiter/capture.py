"""Build fixed public C++ versions in a disposable offline Linux namespace."""

import argparse
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from urllib.request import urlopen
from xml.etree import ElementTree

from .inputs import ROOT, vectors

VERSIONS = ("before", "after")
CODE = ("capture.py", "inputs.py", "launch.sh", "probe.cpp")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def sources():
    return json.loads((ROOT / "sources.json").read_bytes())


def prepare(root, cache):
    for case, item in sources().items():
        for version in VERSIONS:
            folder = root / case / version
            (folder / "control_toolbox").mkdir(parents=True)
            ref = item[version]
            for name in item["paths"]:
                file = Path(name).name
                if cache:
                    data = (cache / str(item["pull"]) / version / file).read_bytes()
                else:
                    url = f"https://raw.githubusercontent.com/ros-controls/control_toolbox/{ref['revision']}/{name}"
                    with urlopen(url, timeout=30) as req:
                        data = req.read(65537)
                if sha(data) != ref["files"][file]:
                    raise ValueError("Wrong upstream source")
                (folder / ("control_toolbox" if file.endswith(".hpp") else ".") / file).write_bytes(
                    data
                )
        (root / case / "input").write_text(
            "".join(" ".join(map(str, r)) + "\n" for r in vectors(case))
        )


def suite(folder, name):
    root = ElementTree.parse(folder / f"{name}.xml").getroot()
    result = {}
    for test in root.iter("testcase"):
        if test.get("status") != "run" or test.get("result") != "completed":
            raise ValueError("Skipped upstream test")
        result[test.attrib["name"]] = test.find("failure") is None
    rc = int((folder / f"{name}.exit").read_text())
    if (
        not result
        or rc != int(not all(result.values()))
        or len(result) != int(root.attrib["tests"])
    ):
        raise ValueError("Invalid GoogleTest execution")
    return result


def capture(out, cache):
    if os.geteuid() == 0:
        raise RuntimeError("Run as a regular user")
    out.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(dir="/tmp") as temp:
        root = Path(temp)
        prepare(root, cache)
        for name in CODE:
            shutil.copyfile(ROOT / name, root / name)
        with (out / "capture.log").open("xb") as log:
            subprocess.run(
                [
                    "timeout",
                    "-k",
                    "5",
                    "180",
                    "unshare",
                    "-Urnipf",
                    "--kill-child",
                    "--mount-proc",
                    "prlimit",
                    "--as=4294967296",
                    "--cpu=90",
                    "--core=0",
                    "--fsize=16777216",
                    "--",
                    "bash",
                    "launch.sh",
                ],
                env={
                    "PATH": "/usr/sbin:/usr/bin:/bin",
                    "LANG": "C.UTF-8",
                    "HOME": temp,
                    "TMPDIR": temp,
                },
                cwd=root,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                check=True,
            )
        report = dict(
            sources=sources(),
            compiler=(root / "compiler").read_text().strip(),
            runner={name: sha((root / name).read_bytes()) for name in CODE},
            cases={},
        )
        for case in sources():
            results = {}
            for version in VERSIONS:
                folder = root / case / version
                tests = {name: suite(folder, name) for name in VERSIONS}
                if not all(tests[version].values()):
                    raise ValueError("Upstream self test failed")
                data = (folder / "values").read_bytes()
                if len(data.splitlines()) != sum(1 for _ in vectors(case)):
                    raise ValueError("Missing rows")
                (out / f"{case}-{version}.gz").write_bytes(gzip.compress(data, mtime=0))
                results[version] = dict(
                    tests=tests, values=sha(data), binary=sha((folder / "probe").read_bytes())
                )
            report["cases"][case] = results
        (out / "capture.json").write_bytes((json.dumps(report, indent=2) + "\n").encode())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--source", type=Path)
    group.add_argument("--fetch", action="store_true")
    args = parser.parse_args()
    capture(args.output, args.source)
