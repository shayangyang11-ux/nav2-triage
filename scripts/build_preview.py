"""Build a preview from the installed wheel, synthetic inputs and public summaries."""

import os
import subprocess
import tempfile
import tomllib
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
SIMULATION_FILES = (
    "docs/navigation-bench.md",
    "scripts/run_navigation.py",
    "contracts/v1/navigation-plan.schema.json",
    "contracts/v1/navigation-campaign.schema.json",
    "contracts/v1/navigation-pair.schema.json",
    "docs/navigation-campaign.md",
    "docs/navigation-planner.md",
    "contracts/v1/navigation-review.schema.json",
    *(
        f"scripts/navigation_bench/{name}"
        for name in ("supervise.py", "launch.sh", "worker.py", "stack.py", "corridor.sdf")
    ),
    "docs/jazzy-bench.md",
    "docs/workstation.md",
    "scripts/setup_jazzy.sh",
    "scripts/run_jazzy.py",
    "scripts/run_patch_regression.py",
    "scripts/regression_case.py",
    "scripts/version_gate.py",
    "scripts/engineering_catalog.py",
    "scripts/rehearse_inquiry.py",
    "docs/case-rehearsal.md",
    "start-investigation.cmd",
    "scripts/investigate_patch.py",
    "evals/patch_inquiry.py",
    "evals/patch_inquiry_view.py",
    "docs/patch-inquiry.md",
    "docs/probe-benchmark.md",
    "docs/project-inquiry.md",
    "docs/stamp-investigation.md",
    "docs/open-discovery.md",
    "docs/upstream-location.md",
    "scripts/locate_nav2.py",
    "evals/nav2_sources.json",
    *(
        f"evals/nav2_{name}.py"
        for name in ("archive", "search", "agent", "review", "probes", "view")
    ),
    "scripts/discover_stamps.py",
    *(f"evals/discovery_{name}.py" for name in ("cases", "review", "model", "rules", "view")),
    "scripts/compare_stamps.py",
    "scripts/run_stamp_model.py",
    *(f"evals/stamp_{name}.py" for name in ("cases", "inquiry", "compare", "model", "view")),
    "scripts/investigate_project.py",
    "evals/project_inquiry.py",
    "evals/project_inquiry_view.py",
    *(
        f"examples/configuration/modules/{name}.py"
        for name in ("bridge", "routing", "clock", "original", "diagnostics")
    ),
    "evals/probe_fixtures.py",
    "evals/probe_protocol.py",
    "evals/probe_benchmark.py",
    "evals/probe_view.py",
    "scripts/compare_probes.py",
    "docs/engineering-workbench.md",
    "docs/engineering-regression.png",
    "docs/source-conflict.png",
    "LICENSE",
    "contracts/v1/engineering-project.schema.json",
    "contracts/v1/engineering-catalog.schema.json",
    *(f"tests/fixtures/version-gate/{name}.zip" for name in ("relay_v2", "freeze_v2", "retime_v2")),
    "scripts/jazzy_bench/bridge_versions.py",
    "docs/version-gate.md",
    "contracts/v1/version-comparison.schema.json",
    "contracts/v1/version-gate.schema.json",
    "examples/configuration/publisher/relay_v2.py",
    "examples/configuration/publisher/freeze_v2.py",
    "examples/configuration/publisher/retime_v2.py",
    "docs/regression-case.md",
    "contracts/v1/regression-case.schema.json",
    "contracts/v1/case-result.schema.json",
    "examples/regression/bridge/case.json",
    *(
        f"examples/regression/bridge/origin/{name}"
        for name in (
            "trial.json",
            "plan.json",
            "adapter.diff",
            "stimuli.json",
            "regression.json",
            "review.json",
            "receipt.json",
            "captures/captures.json",
            "captures/environment.json",
            *(f"captures/{i}.status.json" for i in range(12)),
            *(f"captures/trial-{i}.{ext}" for i in range(12) for ext in ("json", "mcap")),
        )
    ),
    "docs/patch-regression.md",
    "contracts/v1/patch-trial.schema.json",
    "contracts/v1/patch-regression.schema.json",
    "contracts/v1/jazzy-bench.schema.json",
    "contracts/v1/jazzy-motion.schema.json",
    *(
        f"scripts/jazzy_bench/{name}"
        for name in (
            "supervise.py",
            "launch.sh",
            "worker.py",
            "physics.py",
            "monitor.py",
            "adapter_before.py",
            "adapter_after.py",
            "bridge_profile.py",
            "bridge_relay.py",
            "world.sdf",
        )
    ),
    "docs/simulation.md",
    "examples/regression/dev28-report.json",
    "examples/regression/simulation/captures.json",
    "contracts/v1/scan-bench.schema.json",
    "contracts/v1/scan-captures.schema.json",
    "contracts/v1/scan-review.schema.json",
    *(
        f"examples/regression/simulation/{case}-{arm}.mcap"
        for case in ("a03-repeated", "uneven-repeated")
        for arm in ("original", "candidate", "normal", "blackout")
    ),
)
P2_FILES = (
    "scripts/p2_index.html",
    *(
        f"docs/{name}.md"
        for name in (
            "intake",
            "motion-review",
            "agent-value",
            "upstream-tickets",
            "stamp-integrity",
            "stamp-trace",
            "smoother-bench",
            "deployment-audit",
            "p2-acceptance",
        )
    ),
    *(
        f"contracts/v1/{name}.schema.json"
        for name in ("intake-review", "motion-review", "stamp-trace")
    ),
    "examples/field/turtlebot3-motion.json",
    *(
        f"scripts/{name}.py"
        for name in (
            "verify_motion",
            "agent_value",
            "review_tickets",
            "replay_stamp_trace",
            "make_stamp_cases",
            "make_motion_bag",
            "deployment_audit",
            "accept_p2",
            "p2_receipt",
        )
    ),
    *(
        f"scripts/smoother_bench/{name}"
        for name in (
            "__init__.py",
            "capture.py",
            "evaluate.py",
            "protocol.py",
            "view.py",
            "worker.py",
            "CMakeLists.txt",
            "launch.sh",
        )
    ),
    "evals/smoother_sources.json",
    *(
        f"evals/{name}.py"
        for name in (
            "smoother_archive",
            "smoother_review",
            "smoother_view",
            "visible_policy",
            "location_value",
            "probe_value",
            "value_view",
        )
    ),
    *(
        f"evals/deployment/{name}"
        for name in (
            "__init__.py",
            "cases.py",
            "flash.py",
            "inquiry.py",
            "score.py",
            "view.py",
            "measurements.json",
        )
    ),
)
FILES = (
    *P2_FILES,
    *SIMULATION_FILES,
    "pyproject.toml",
    "start-workbench.cmd",
    "start-demo.cmd",
    "start-engineering.cmd",
    "check-workbench.cmd",
    "scripts/workbench_demo.py",
    "scripts/accept_workbench.py",
    "scripts/accept_capture.py",
    "examples/field/incident.zip",
    "examples/field/context.json",
    "contracts/v1/site-plan.schema.json",
    "contracts/v1/site-review.schema.json",
    "docs/site-acceptance.md",
    "docs/experiments.md",
    "contracts/v1/experiment-request.schema.json",
    "contracts/v1/experiment.schema.json",
    "contracts/v1/experiment-review.schema.json",
    "contracts/v1/repeat-control.schema.json",
    "contracts/v1/timing-patterns.schema.json",
    "contracts/v1/hypothesis-review.schema.json",
    "docs/regression.md",
    "examples/regression/scans.json",
    "examples/regression/dev27.json",
    "contracts/v1/timing-suite.schema.json",
    "contracts/v1/timing-reference.schema.json",
    "contracts/v1/timing-regression.schema.json",
    "contracts/v1/experiment-environment.schema.json",
    "start-field-demo.cmd",
    "start-experiment-demo.cmd",
    "start-regression.cmd",
    "start-simulation-review.cmd",
    "start-jazzy-bench.cmd",
    "start-navigation.cmd",
    "start-navigation-lab.cmd",
    "scripts/trial_server.py",
    "docs/acceptance.md",
    "docs/inventory.md",
    "edge/inventory.py",
    "docs/drivers.md",
    "edge/ros2_probe.py",
    "edge/monitor_snapshot.py",
    "compose.ros.yaml",
    "scripts/ros2_graph_smoke.py",
    "scripts/ros2_chain_smoke.py",
    "scripts/check_ros_matrix.py",
    "docs/graph.md",
    "docs/collector.md",
    "docs/quality.md",
    "docs/retention.md",
    "docs/recovery.md",
    "docs/bundles.md",
    "docs/capture-import.md",
    "docs/field-review.md",
    "scripts/replay_field.py",
    "contracts/v1/field-context.schema.json",
    "examples/collector/request-navigation.json",
    "docs/recorder.md",
    "edge/collector_guard.py",
    "edge/__init__.py",
    "edge/recording.py",
    "edge/quality.py",
    "edge/window.py",
    "edge/timing.py",
    "examples/collector/window-gap.json",
    "examples/collector/window-corridor.json",
    "edge/ros2_recorder.py",
    "edge/record.py",
    "scripts/replay_collector.py",
    "scripts/replay_interruption.py",
    "contracts/v1/collector-status.schema.json",
    "contracts/v1/collector-quality.schema.json",
    "contracts/v1/collector-window.schema.json",
    "examples/collector/window.json",
    "contracts/v1/collector-review.schema.json",
    "contracts/v1/collector-recovery.schema.json",
    "contracts/v1/collector-bundle.schema.json",
    "contracts/v1/collector-bundle-check.schema.json",
    *(f"examples/collector/{name}.json" for name in ("policy", "request", "target")),
    *(f"contracts/v1/collector-{name}.schema.json" for name in ("policy", "request", "task")),
    "contracts/v1/chain-check.schema.json",
    *(f"examples/graph/{name}.json" for name in ("connected", "interrupted", "target")),
    *(
        f"examples/drivers/{name}.json"
        for name in ("mobile", "mobile-snapshot", "ipc", "ipc-snapshot")
    ),
    *(
        f"contracts/v1/{name}.schema.json"
        for name in ("driver-profile", "driver-snapshot", "driver-check")
    ),
    *(
        f"examples/inventory/{name}.json"
        for name in ("before", "after", "omni", "differential", "ipc")
    ),
    *(
        f"contracts/v1/{name}.schema.json"
        for name in ("host-inventory", "capture-target", "inventory-check")
    ),
    "uv.lock",
    "README.md",
    "CONTRIBUTING.md",
    "docs/architecture.md",
    "docs/ci.yml",
    "docs/usage.md",
    "docs/quickstart.md",
    "docs/cloud.md",
    "docs/delivery.md",
    "docs/diagnosis.md",
    "docs/diagnostic-contract.md",
    "docs/evaluation.md",
    "docs/inspection.md",
    "docs/investigation.md",
    "docs/navigation-replay.md",
    "docs/preflight.md",
    "docs/report-overview.png",
    "docs/report.md",
    "docs/research/harness.md",
    "examples/incidents/protection.diagnosis.json",
    "examples/incidents/stale.cloud-comparison.json",
    "examples/incidents/stale.diagnosis.json",
    "examples/incidents/stale.investigation.json",
    "examples/incidents/stale.report.html",
    "examples/incidents/uncertain.diagnosis.json",
    "examples/stop/manifest.json",
    "examples/stop/preflight.json",
    "scripts/make_incidents.py",
    "scripts/make_chain_examples.py",
    "scripts/make_investigation_examples.py",
    "scripts/make_configuration_examples.py",
    "scripts/make_transform_examples.py",
    "scripts/compare_tf2.py",
    "docs/transforms.md",
    "docs/planning.md",
    "docs/runtime.md",
    "docs/cases.md",
    "docs/service.md",
    "docs/workbench.md",
    *(f"contracts/v1/{name}.schema.json" for name in ("job", "progress", "run")),
    "scripts/demo_case.py",
    "docs/decisions/0004-workbench.md",
    "docs/workbench-prototype.html",
    "docs/roadmap.md",
    *(f"contracts/v1/{name}.schema.json" for name in ("case", "cases", "revision", "migration")),
    "contracts/v1/runtime.schema.json",
    "contracts/v1/tool-audit.schema.json",
    "contracts/v1/capture-plan.schema.json",
    "contracts/v1/transform-check.schema.json",
    *(
        f"examples/transforms/{name}.json"
        for name in ("covered", "future", "past", "gap", "broken", "unknown", "latest")
    ),
    *(f"examples/transforms/{name}.mcap" for name in ("motion", "broken", "past", "latest")),
    "examples/transforms/shift.yaml",
    "examples/transforms/latest.yaml",
    "docs/configuration.md",
    "scripts/make_project_example.py",
    "examples/configuration/launch/monitor.launch.py",
    "examples/configuration/launch/monitor.launch.xml",
    "examples/configuration/launch/multiple.launch.xml",
    "examples/configuration/launch/site.yaml",
    "examples/configuration/runtime/py-readback.json",
    "examples/configuration/runtime/xml-readback.json",
    "contracts/v1/project-diff.schema.json",
    "contracts/v1/launch-trace.schema.json",
    "contracts/v1/monitor-readback.schema.json",
    "contracts/v1/runtime-review.schema.json",
    "contracts/v1/repair-advice.schema.json",
    "docs/repair-advice.md",
    "contracts/v1/repair-plan.schema.json",
    "docs/repair-plan.md",
    "contracts/v1/repair-patch.schema.json",
    "contracts/v1/patch-status.schema.json",
    "docs/repair-patch.md",
    "examples/configuration/publisher/scan_bridge.py",
    "contracts/v1/parameter-check.schema.json",
    *(
        f"examples/configuration/{name}.json"
        for name in ("protection", "conflict", "missing", "single", "multiple")
    ),
    *(f"examples/configuration/{name}.yaml" for name in ("monitor", "disabled", "multiple")),
    "examples/configuration/protection.mcap",
    "examples/configuration/stale.mcap",
    "docs/control-chains.md",
    "docs/decisions/0003-investigation.md",
    "docs/decisions/0001-runtime.md",
    "docs/decisions/0002-checkpoints.md",
    "contracts/v1/manifest.schema.json",
    "contracts/v1/report.schema.json",
    *(
        f"examples/investigation/{name}.{ext}"
        for name in ("tf", "first-frame", "stale")
        for ext in ("json", "mcap")
    ),
    "examples/chains/direct.json",
    "examples/chains/missing.json",
    "examples/chains/arbiter.json",
    "examples/chains/direct.mcap",
    "examples/chains/arbiter.mcap",
    "scripts/make_motion_examples.py",
    "docs/motion.md",
    "docs/devices.md",
    "contracts/v1/device-profile.schema.json",
    "contracts/v1/device-plan.schema.json",
    *(f"examples/devices/{name}.json" for name in ("amr", "base", "arm")),
    "contracts/v1/motion-profile.schema.json",
    "contracts/v1/compatibility.schema.json",
    "examples/motion/steering.mcap",
    "examples/motion/lateral.mcap",
    "examples/motion/vendor.mcap",
    *(
        f"examples/motion/{name}.json"
        for name in ("mecanum", "open-loop", "ackermann", "vendor", "wrong-profile")
    ),
    *(
        f"examples/profiles/{name}.json"
        for name in ("differential", "skid-steer", "omnidirectional", "ackermann", "vendor")
    ),
    "examples/incidents/stale.json",
    "examples/incidents/stale.mcap",
    "examples/incidents/protection.json",
    "examples/incidents/protection.mcap",
    "evals/__init__.py",
    "evals/__main__.py",
    "evals/scoring.py",
    "evals/runner.py",
    "evals/corpus.py",
    "evals/configuration.py",
    "evals/transforms.py",
    "evals/planning.py",
    "evals/runtime.py",
    "evals/followups.py",
    "evals/view.py",
    "evals/edge_view.py",
    "evals/edge_timing.py",
    "scripts/evaluate_edge.py",
    "docs/edge-timing.md",
    "edge/episodes.py",
    "evals/edge_clips.py",
    "evals/edge_retention.py",
    "evals/retention_view.py",
    "scripts/retain_edge.py",
    "examples/edge/corridor.zip",
    "docs/edge-retention.md",
    "edge/linear.py",
    "edge/sensing.py",
    "evals/edge_shadow.py",
    "evals/edge_library.py",
    "evals/edge_sources.py",
    "evals/edge_gate.py",
    "evals/edge_label_view.py",
    "evals/edge_dataset_view.py",
    "evals/shadow_view.py",
    "scripts/fit_edge.py",
    "scripts/compare_edge.py",
    "examples/edge/logit-v1.json",
    "examples/edge/logit-v2.json",
    "docs/edge-shadow.md",
    "edge/worker.py",
    "edge/runtime.py",
    "edge/runtime_probe.py",
    "evals/runtime_view.py",
    "scripts/run_edge.py",
    "docs/edge-runtime.md",
    "edge/live.py",
    "edge/health.py",
    "evals/device_evidence.py",
    "evals/device_view.py",
    "scripts/edge_station.py",
    "scripts/edge_dataset.py",
    "scripts/ros2_edge_smoke.py",
    "docs/edge-device.md",
    "edge/deployment.py",
    "edge/service.py",
    "scripts/build_edge.py",
    "scripts/edge_fleet.py",
    "evals/fleet_view.py",
    "docs/edge-service.md",
    "docs/edge-dataset.md",
    "edge/bench.py",
    "edge/bench_cases.py",
    "evals/edge_bench.py",
    "evals/edge_bench_view.py",
    "evals/edge_window_check.py",
    "scripts/bench_edge.py",
    "docs/edge-bench.md",
    "docs/edge-preflight.md",
    "docs/edge-investigation.md",
    "evals/edge_investigation.py",
    "evals/edge_investigation_view.py",
    "evals/edge_rosbag.py",
    "evals/edge_preflight.py",
    "evals/edge_preflight_view.py",
    "scripts/edge_preflight.py",
    "scripts/compare_stop.py",
    "evals/stop_sources.py",
    "evals/stop_compare.py",
    "evals/stop_view.py",
    "docs/stop-comparison.md",
    "examples/edge/rosbot-plus.json",
)


def verify(path: Path) -> None:
    with ZipFile(path) as bundle:
        records = bundle.read("SHA256SUMS").decode().splitlines()
        expected = {name: digest for digest, name in (line.split("  ", 1) for line in records)}
        if len(expected) != len(records) or sorted(bundle.namelist()) != sorted(
            [*expected, "SHA256SUMS"]
        ):
            raise ValueError("Preview member list mismatch")
        for name, digest in expected.items():
            if sha256(bundle.read(name)).hexdigest() != digest:
                raise ValueError("Preview checksum mismatch")


def install(work: Path, wheel: str) -> Path:
    venv = work / ".venv"
    python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    env = {
        k: v
        for k, v in os.environ.items()
        if k
        not in ("PYTHONPATH", "VIRTUAL_ENV", "DEEPSEEK_API_KEY", "DASHSCOPE_API_KEY", "UV_PROJECT")
    }
    env.update(PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1", UV_PROJECT_ENVIRONMENT=str(venv))

    def run(*args):
        subprocess.run(args, cwd=work, env=env, check=True)

    run("uv", "sync", "--locked", "--no-dev", "--no-install-project", "--python", "3.12")
    run("uv", "pip", "install", "--no-deps", "--python", str(python), wheel)
    run("uv", "pip", "check", "--python", str(python))
    return python


def trial(work: Path, wheel: str) -> None:
    python = install(work, wheel)

    def run(*args):
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("PYTHONPATH", "VIRTUAL_ENV", "DEEPSEEK_API_KEY", "DASHSCOPE_API_KEY")
        }
        env.update(PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1")
        subprocess.run(args, cwd=work, env=env, check=True, timeout=240)

    run(str(python), "-m", "evals", "--output", "demo", "--followups")
    run(str(python), "scripts/demo_case.py", "--output", "demo/case")
    run(str(python), "-m", "scripts.accept_p2", "--output", "demo/p2")
    run(str(python), "-m", "scripts.accept_p2", "--output", "demo/p2", "--verify")
    # Keep the temporary Git repository and SQLite workspace outside packaged demo data.
    run(str(python), "-m", "scripts.rehearse_inquiry", "--output", "check")
    run(str(python), "-m", "scripts.rehearse_inquiry", "--output", "check", "--verify")
    run(
        str(python),
        "-I",
        "-B",
        "-X",
        "utf8",
        "scripts/accept_workbench.py",
        "--output",
        "demo/validation",
    )


def main() -> None:
    version = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]
    dist = ROOT / "dist"
    (wheel,) = dist.glob(f"nav2_triage-{version}-*.whl")
    with ZipFile(wheel) as package:
        if "nav2_triage/interfaces/http/static/index.html" not in package.namelist():
            raise SystemExit("Build web assets before packaging the wheel")
    target = dist / f"nav2-triage-{version}-preview.zip"
    with tempfile.TemporaryDirectory(dir=dist) as temp:
        base = Path(temp)
        pack = base / "trial.zip"
        with ZipFile(pack, "w", ZIP_DEFLATED) as z:
            for name in FILES:
                z.write(ROOT / name, name)
            quickstart = (ROOT / "docs/quickstart.md").read_text("utf-8")
            if wheel.name not in quickstart:
                raise ValueError("Quickstart wheel name is out of date")
            z.writestr("START-HERE.md", quickstart.replace("](", "](docs/"))
            z.write(wheel, wheel.name)
        work = base / "clean"
        with ZipFile(pack) as z:
            z.extractall(work)
        trial(work, wheel.name)
        with ZipFile(pack, "a", ZIP_DEFLATED) as z:
            z.write(work / "check/rehearsal.json", "demo/validation/rehearsal.json")
            for file in sorted((work / "demo").rglob("*")):
                if file.is_file() and file.suffix in (".json", ".mcap", ".html"):
                    z.write(file, file.relative_to(work).as_posix())
        seal(pack)
        pack.replace(target)
    print(target.name, sha256(target.read_bytes()).hexdigest())


def seal(pack: Path) -> None:
    # Reopen so Windows member names are normalized to ZIP separators.
    with ZipFile(pack) as z:
        hashes = "".join(
            f"{sha256(z.read(name)).hexdigest()}  {name}\n" for name in sorted(z.namelist())
        )
    with ZipFile(pack, "a", ZIP_DEFLATED) as z:
        z.writestr("SHA256SUMS", hashes)
    verify(pack)


if __name__ == "__main__":
    main()
