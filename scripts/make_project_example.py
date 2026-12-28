"""Create an isolated local Git example. No dependency on the host repository or identity."""

import argparse
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def create(folder: Path, *, modules: bool = False) -> None:
    folder = folder.resolve()
    folder.mkdir(parents=True, exist_ok=False)
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_ALLOW_PROTOCOL="",
        GIT_AUTHOR_DATE="2024-01-01T00:00:00+0000",
        GIT_COMMITTER_DATE="2024-01-01T00:00:00+0000",
    )

    def git(*args: str) -> None:
        subprocess.run(
            [
                "git",
                "-C",
                str(folder),
                "-c",
                "core.autocrlf=false",
                "-c",
                "user.name=Example",
                "-c",
                "user.email=example@example.invalid",
                *args,
            ],
            check=True,
            env=env,
            stdin=subprocess.DEVNULL,
            timeout=10,
        )

    git("init", "-q", "--template=", "-b", "recorded")
    config = folder / "config/monitor.yaml"
    adapter = folder / "src/scan_adapter.py"
    config.parent.mkdir()
    adapter.parent.mkdir()
    data = (ROOT / "examples/configuration/monitor.yaml").read_bytes()

    def snapshot(revision: str, yaml: bytes, message: str) -> None:
        config.write_bytes(yaml)
        adapter.write_bytes((ROOT / f"scripts/jazzy_bench/adapter_{revision}.py").read_bytes())
        git("add", "--", "config/monitor.yaml", "src/scan_adapter.py")
        git("commit", "-q", "-m", message)

    snapshot("before", data, "Reproduce repeated timestamps")
    git("switch", "-q", "-c", "fixed")
    snapshot("after", data, "Pass through the acquisition timestamp")
    git("switch", "-q", "-c", "relaxed", "recorded")
    snapshot(
        "before",
        data.replace(b"source_timeout: 0.5", b"source_timeout: 0.8"),
        "Counterexample: increase timeout without repairing timestamps",
    )
    git("switch", "-q", "-c", "overrides", "recorded")
    (folder / "launch").mkdir()
    launch = ROOT / "examples/configuration/launch"
    for name in ("monitor.launch.py", "monitor.launch.xml", "site.yaml"):
        target = folder / ("config" if name == "site.yaml" else "launch") / name
        target.write_bytes((launch / name).read_bytes())
    git("add", "--", "config/site.yaml", "launch/monitor.launch.xml", "launch/monitor.launch.py")
    git("commit", "-q", "-m", "Compare node defaults and source overrides")
    git("switch", "-q", "-c", "multisource")
    config.write_bytes((ROOT / "examples/configuration/multiple.yaml").read_bytes())
    (folder / "launch/monitor.launch.xml").write_bytes(
        (launch / "multiple.launch.xml").read_bytes()
    )
    git("add", "--", "config/monitor.yaml", "launch/monitor.launch.xml")
    git("commit", "-q", "-m", "Enable two independent timeout sources")
    git("switch", "-q", "-c", "publisher", "overrides")
    bridge = ROOT / "examples/configuration/publisher/scan_bridge.py"
    (folder / "src/scan_bridge.py").write_bytes(bridge.read_bytes())
    git("add", "--", "src/scan_bridge.py")
    git("commit", "-q", "-m", "Add a synthetic scan publisher for static review")
    if modules:
        git("switch", "-q", "-c", "split-cache", "overrides")
        package = folder / "src/sensor"
        package.mkdir()
        for name in ("bridge", "routing", "clock", "original", "diagnostics"):
            source = ROOT / f"examples/configuration/modules/{name}.py"
            (package / source.name).write_bytes(source.read_bytes())
        git("add", "--", "src/sensor")
        git("commit", "-q", "-m", "Route acquisition through frame history")
        git("switch", "-q", "-c", "split-original")
        route = package / "routing.py"
        route.write_bytes(route.read_bytes().replace(b"sensor.clock", b"sensor.original"))
        git("add", "--", "src/sensor/routing.py")
        git("commit", "-q", "-m", "Change only the imported selector")
    git("switch", "-q", "recorded")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--modules", action="store_true")
    args = parser.parse_args()
    target = args.folder
    if target.exists():
        parser.error("Choose a new directory")
    create(target, modules=args.modules)
