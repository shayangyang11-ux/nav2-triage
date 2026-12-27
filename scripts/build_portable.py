"""Stage a trusted standalone CPython distribution and locked runtime into an offline Windows kit."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import tomllib
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from build_preview import ROOT, SIMULATION_FILES, install, seal

NATIVE = """
libcrypto-3-x64.dll libffi-8.dll libssl-3-x64.dll pyexpat.pyd select.pyd sqlite3.dll
unicodedata.pyd zlib1.dll _asyncio.pyd _bz2.pyd _ctypes.pyd _decimal.pyd _elementtree.pyd
_hashlib.pyd _lzma.pyd _multiprocessing.pyd _overlapped.pyd _queue.pyd _socket.pyd
_sqlite3.pyd _ssl.pyd _uuid.pyd _wmi.pyd _zoneinfo.pyd
""".split()
RUNTIME = [
    "LICENSE.txt",
    "python.exe",
    "python3.dll",
    "python312.dll",
    "vcruntime140.dll",
    "vcruntime140_1.dll",
]
SKIP = {"__pycache__", "idlelib", "ensurepip", "turtledemo", "tkinter", "venv", "site-packages"}
FIXTURES = [
    "investigation/tf.json",
    "investigation/tf.mcap",
    "transforms/covered.json",
    "transforms/motion.mcap",
    "transforms/shift.yaml",
    "incidents/stale.json",
    "incidents/stale.mcap",
]


def put(z, root, source, name):
    if not source.resolve(strict=True).is_relative_to(root.resolve()) or source.is_symlink():
        raise ValueError(f"Unexpected link: {name}")
    z.write(source, name)


def interpreter(z, base):
    for name in RUNTIME + ["DLLs/" + x for x in NATIVE]:
        put(z, base, base / name, "runtime/" + name)
    for p in sorted((base / "Lib").rglob("*.py")):
        rel = p.relative_to(base)
        if SKIP.intersection(rel.parts) or p.name in {"sitecustomize.py", "usercustomize.py"}:
            continue
        put(z, base, p, "runtime/" + rel.as_posix())
    z.writestr("runtime/python312._pth", "Lib\nDLLs\n.\nLib/site-packages\n")


def packages(z, site):
    inventory = {}
    for p in sorted(site.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(site)
        if (
            "__pycache__" in rel.parts
            or p.name
            in {
                "direct_url.json",
                "uv_cache.json",
                "uv_build.json",
                "_virtualenv.py",
                "_virtualenv.pth",
            }
            or p.suffix in {".pyc", ".pth"}
        ):
            continue
        if p.name == "METADATA" and p.parent.name.endswith(".dist-info"):
            from email.parser import BytesHeaderParser

            meta = BytesHeaderParser().parsebytes(p.read_bytes())
            inventory[meta["Name"]] = meta["Version"]
        put(z, site, p, "runtime/Lib/site-packages/" + rel.as_posix())
    return inventory


def licenses(z):
    root = ROOT / "web"
    lock = json.loads((root / "package-lock.json").read_bytes())
    result = {}
    for key, record in lock["packages"].items():
        if not key or record.get("dev"):
            continue
        path = root / key
        meta = json.loads((path / "package.json").read_bytes())
        if record["version"] != meta["version"]:
            raise ValueError(f"Stale npm installation: {key}")
        result[meta["name"]] = record["version"]
        legal = [
            p for p in path.iterdir() if p.name.lower().startswith(("license", "notice", "copying"))
        ]
        if not legal:
            raise ValueError(f"Missing third-party notice: {key}")
        for item in legal:
            for p in item.rglob("*") if item.is_dir() else [item]:
                if p.is_file():
                    put(
                        z,
                        root,
                        p,
                        "notices/" + p.relative_to(root).as_posix().removeprefix("node_modules/"),
                    )
    return result


def bundle(z, base, site, build):
    interpreter(z, base)
    dependencies = packages(z, site)
    if dependencies.get("nav2-triage") != build:
        raise ValueError("Installed version mismatch")
    inventory = {
        "build": build,
        "python": sys.version.split()[0],
        "platform": "win-amd64",
        "uv_lock_sha256": sha256((ROOT / "uv.lock").read_bytes()).hexdigest(),
        "runtime": dependencies,
        "web": licenses(z),
    }
    z.writestr("components.json", json.dumps(inventory, sort_keys=True, indent=2) + "\n")
    for name in (
        "start-workbench.cmd",
        "start-demo.cmd",
        "check-workbench.cmd",
        "start-field-demo.cmd",
        "start-experiment-demo.cmd",
        "start-regression.cmd",
        "start-simulation-review.cmd",
        "start-jazzy-bench.cmd",
        "start-navigation.cmd",
        "start-navigation-lab.cmd",
    ):
        z.writestr(name, (ROOT / name).read_text("ascii").replace("\n", "\r\n"))
    for file in [
        "scripts/workbench_demo.py",
        "scripts/accept_workbench.py",
        "scripts/accept_capture.py",
        "examples/field/incident.zip",
        "examples/field/context.json",
        "contracts/v1/site-plan.schema.json",
        "contracts/v1/site-review.schema.json",
        "contracts/v1/field-context.schema.json",
        "docs/site-acceptance.md",
        "docs/experiments.md",
        "contracts/v1/experiment-request.schema.json",
        "contracts/v1/experiment.schema.json",
        "contracts/v1/experiment-review.schema.json",
        "contracts/v1/repeat-control.schema.json",
        "contracts/v1/timing-patterns.schema.json",
        "contracts/v1/hypothesis-review.schema.json",
        "docs/regression.md",
        *SIMULATION_FILES,
        "examples/regression/scans.json",
        "examples/regression/dev27.json",
        "contracts/v1/timing-suite.schema.json",
        "contracts/v1/timing-reference.schema.json",
        "contracts/v1/timing-regression.schema.json",
        "contracts/v1/experiment-environment.schema.json",
        "docs/field-review.md",
        "docs/capture-import.md",
        "scripts/trial_server.py",
        "docs/acceptance.md",
        "docs/workbench.md",
        "docs/service.md",
        *["examples/" + x for x in FIXTURES],
    ]:
        put(z, ROOT, ROOT / file, file)
    start = (ROOT / "docs/portable.md").read_text(encoding="utf-8")
    z.writestr("START-HERE.md", start.replace("](", "](docs/"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--python-home",
        type=Path,
        required=True,
        help="Clean standalone Windows CPython 3.12 x64 tree",
    )
    base = parser.parse_args().python_home.resolve(strict=True)
    if (
        os.name != "nt"
        or sys.version_info[:2] != (3, 12)
        or sys.maxsize < 2**32
        or base != Path(sys.base_prefix).resolve()
        or not (base / "BUILD").is_file()
    ):
        raise SystemExit(
            "Build with an isolated standalone CPython 3.12 x64 installation matching --python-home"
        )
    build = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]
    dist = ROOT / "dist"
    (wheel,) = dist.glob(f"nav2_triage-{build}-*.whl")
    with ZipFile(wheel) as z:
        if "nav2_triage/interfaces/http/static/index.html" not in z.namelist():
            raise SystemExit("Build web assets first")
    target = dist / f"nav2-triage-{build}-windows-x64.zip"
    with tempfile.TemporaryDirectory(dir=dist) as temp:
        folder = Path(temp)
        work = folder / "build"
        work.mkdir()
        for item in ["pyproject.toml", "uv.lock", "README.md"]:
            (work / item).write_bytes((ROOT / item).read_bytes())
        (work / wheel.name).write_bytes(wheel.read_bytes())
        exe = install(work, wheel.name)
        pack = folder / "portable.zip"
        with ZipFile(pack, "w", ZIP_DEFLATED, compresslevel=5) as z:
            bundle(z, base, exe.parent.parent / "Lib/site-packages", build)
        clean = folder / "clean"
        with ZipFile(pack) as z:
            z.extractall(clean)
        env = {
            k: v
            for k, v in os.environ.items()
            if k.upper() in {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "SYSTEMDRIVE"}
        }
        env["PATH"] = os.path.join(env["SYSTEMROOT"], "System32")
        subprocess.run(
            [
                clean / "runtime/python.exe",
                "-I",
                "-B",
                "-X",
                "utf8",
                "scripts/accept_workbench.py",
                "--output",
                "validation",
            ],
            cwd=clean,
            env=env,
            timeout=180,
            check=True,
        )
        with ZipFile(pack, "a", ZIP_DEFLATED) as z:
            z.write(clean / "validation/acceptance.json", "validation/acceptance.json")
        seal(pack)
        pack.replace(target)
    print(target.name, sha256(target.read_bytes()).hexdigest())


if __name__ == "__main__":
    main()
