"""Install the actual wheel outside the repository. No hidden source or dev imports."""

import json
import os
import subprocess
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "stop"


def main() -> None:
    version = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]
    (wheel,) = (ROOT / "dist").glob(f"nav2_triage-{version}-*.whl")
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp)
        venv = work / "env"
        python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        entry = python.with_name("nav2-triage.exe" if os.name == "nt" else "nav2-triage")
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "VIRTUAL_ENV")}
        env["PYTHONNOUSERSITE"] = "1"
        env["UV_PROJECT_ENVIRONMENT"] = str(venv)

        def run(*args):
            return subprocess.run(args, cwd=work, env=env, capture_output=False, check=True)

        run(
            "uv",
            "sync",
            "--project",
            str(ROOT),
            "--locked",
            "--python",
            "3.12",
            "--no-dev",
            "--no-install-project",
        )
        run("uv", "pip", "install", "--no-deps", "--python", str(python), str(wheel))
        run("uv", "pip", "check", "--python", str(python))
        report = subprocess.check_output(
            [entry, "inspect", EXAMPLE / "manifest.json", "--json"], cwd=work, env=env
        )
        if json.loads(report) != json.loads((EXAMPLE / "inspection.json").read_text("utf-8")):
            raise SystemExit("Installed wheel does not reproduce the example")
        manifest = EXAMPLE / "manifest.json"
        result = json.loads(
            subprocess.check_output([entry, "preflight", manifest, "--json"], cwd=work, env=env)
        )
        observation = result["evidence"][-1]
        located = json.loads(
            subprocess.check_output(
                [
                    entry,
                    "locate",
                    manifest,
                    observation["evidence_id"],
                    "--run-id",
                    result["run_id"],
                    "--json",
                ],
                cwd=work,
                env=env,
            )
        )
        if located != observation or located["sample"]["velocity"]["linear_x_m_s"] != 0.0:
            raise SystemExit("Installed wheel failed the preflight and lookup round trip")
        incident = ROOT / "examples" / "incidents" / "stale.json"
        diagnosis = json.loads(
            subprocess.check_output([entry, "diagnose", incident, "--json"], cwd=work, env=env)
        )
        if diagnosis["decision"]["reason"] != "invalid_source_with_stale_scan":
            raise SystemExit("Installed wheel did not reproduce the D01 stale scan case")
        investigation = json.loads(
            subprocess.check_output(
                [entry, "investigate", incident, "--db", work / "smoke.sqlite", "--json"],
                cwd=work,
                env=env,
            )
        )
        if (
            investigation["decision"] != diagnosis["decision"]
            or investigation["trace"]["status"] != "completed"
        ):
            raise SystemExit("Installed investigator did not verify the D01 decision")
        replay = json.loads(
            subprocess.check_output(
                [
                    entry,
                    "replay",
                    investigation["trace"]["run_id"],
                    "--db",
                    work / "smoke.sqlite",
                    "--policy",
                    "--json",
                ],
                cwd=work,
                env=env,
            )
        )
        if replay != investigation:
            raise SystemExit("Stored investigation differs after policy replay")
        html = work / "offline.html"
        report = json.loads(
            subprocess.check_output(
                [
                    entry,
                    "report",
                    incident,
                    "--db",
                    work / "smoke.sqlite",
                    "--run-id",
                    replay["trace"]["run_id"],
                    "--output",
                    html,
                    "--json",
                ],
                cwd=work,
                env=env,
            )
        )
        if report["investigation"] != replay or 'id="report-data"' not in html.read_text("utf-8"):
            raise SystemExit("Installed viewer or archived report is incomplete")
        for name in ("deepseek", "qwen"):
            preview = json.loads(
                subprocess.check_output(
                    [entry, "cloud", incident, "--provider", name, "--json"], cwd=work, env=env
                )
            )
            if (
                preview["disclosure"]["profile"]["provider"] != name
                or len(preview["approval"]) != 64
            ):
                raise SystemExit("Installed offline disclosure preview is incomplete")
        print(f"Verified {wheel.name} in an isolated environment")


if __name__ == "__main__":
    main()
