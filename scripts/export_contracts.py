"""Export v1 schemas and the reference report, or check them for drift."""

import argparse
import json
from pathlib import Path

from nav2_triage.adapters.models.scripted import ScriptedModel
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.bundles import BundleCheck, BundleIndex
from nav2_triage.application.chain_check import ChainCheck
from nav2_triage.application.cloud import Preview
from nav2_triage.application.collection import CapturePlan
from nav2_triage.application.collector_quality import QualityReview
from nav2_triage.application.comparison import Comparison
from nav2_triage.application.compatibility import Compatibility
from nav2_triage.application.diagnose import ParameterCheck, diagnose_incident
from nav2_triage.application.drivers import DriverCheck
from nav2_triage.application.experiments.bench import BenchReceipt, MotionTrace
from nav2_triage.application.experiments.campaign import Campaign, PairPlan
from nav2_triage.application.experiments.catalog import Catalog
from nav2_triage.application.experiments.comparison import TimingComparison
from nav2_triage.application.experiments.contracts import Experiment, ExperimentRequest
from nav2_triage.application.experiments.feedback import HypothesisReview
from nav2_triage.application.experiments.navigation import MissionPlan, MissionReceipt
from nav2_triage.application.experiments.patch_regression import PatchRegression, PatchTrial
from nav2_triage.application.experiments.patterns import TimingPatterns
from nav2_triage.application.experiments.regression_case import CaseResult, RegressionCase
from nav2_triage.application.experiments.review import EnvironmentCheck, ExperimentReview
from nav2_triage.application.experiments.simulation import (
    CaptureIndex,
    SimulationPlan,
    SimulationReview,
)
from nav2_triage.application.experiments.suite import RegressionReport, TimingReference, TimingSuite
from nav2_triage.application.experiments.version_gate import GateInput, VersionGate
from nav2_triage.application.history import History
from nav2_triage.application.inspect import inspect_incident
from nav2_triage.application.intake import IntakeReview
from nav2_triage.application.inventory import InventoryCheck
from nav2_triage.application.investigate import Investigation, Investigator
from nav2_triage.application.launch_trace import LaunchTrace
from nav2_triage.application.monitor_readback import MonitorReadback, RuntimeReview
from nav2_triage.application.preflight import preflight
from nav2_triage.application.project_diff import ProjectDiff
from nav2_triage.application.recovery import RecoveryReceipt
from nav2_triage.application.repair_advice import RepairAdvice
from nav2_triage.application.repair_patch import PatchPreview, PatchStatus
from nav2_triage.application.repair_plan import RepairPlan
from nav2_triage.application.report import Report, build_report
from nav2_triage.application.tool_audit import ToolAudit
from nav2_triage.application.transform_check import TransformCheck
from nav2_triage.application.workbench.acceptance import SitePlan, SiteReview
from nav2_triage.application.workbench.engineering import Project
from nav2_triage.application.workbench.jobs import Job, Progress, Snapshot
from nav2_triage.domain.cases import Case, CaseList, Migration, Revision
from nav2_triage.domain.collector import (
    CollectorPolicy,
    CollectorRequest,
    CollectorStatus,
    CollectorTask,
)
from nav2_triage.domain.device import DevicePlan, DeviceProfile
from nav2_triage.domain.drivers import DriverProfile, DriverSnapshot
from nav2_triage.domain.evidence import Evidence, Preflight
from nav2_triage.domain.field import FieldContext
from nav2_triage.domain.incident import Failure, Inspection, Manifest
from nav2_triage.domain.inventory import CaptureTarget, HostInventory
from nav2_triage.domain.motion import MotionProfile
from nav2_triage.domain.motion_review import MotionReview
from nav2_triage.domain.quality import CollectorQuality
from nav2_triage.domain.retention import WindowConfig
from nav2_triage.domain.stamp_trace import StampTrace
from nav2_triage.domain.verdict import Diagnosis
from nav2_triage.harness.ledger import Ledger
from nav2_triage.harness.protocol import ACTIONS
from nav2_triage.interfaces.report import render_report

ROOT = Path(__file__).resolve().parents[1]


def artifacts():
    for name, model in (
        ("manifest", Manifest),
        ("intake-review", IntakeReview),
        ("motion-review", MotionReview),
        ("stamp-trace", StampTrace),
        ("project-diff", ProjectDiff),
        ("launch-trace", LaunchTrace),
        ("monitor-readback", MonitorReadback),
        ("runtime-review", RuntimeReview),
        ("repair-advice", RepairAdvice),
        ("repair-plan", RepairPlan),
        ("repair-patch", PatchPreview),
        ("patch-status", PatchStatus),
        ("field-context", FieldContext),
        ("site-plan", SitePlan),
        ("site-review", SiteReview),
        ("experiment-request", ExperimentRequest),
        ("experiment-review", ExperimentReview),
        ("repeat-control", TimingComparison),
        ("timing-patterns", TimingPatterns),
        ("hypothesis-review", HypothesisReview),
        ("timing-suite", TimingSuite),
        ("timing-reference", TimingReference),
        ("timing-regression", RegressionReport),
        ("scan-bench", SimulationPlan),
        ("scan-captures", CaptureIndex),
        ("scan-review", SimulationReview),
        ("jazzy-bench", BenchReceipt),
        ("patch-trial", PatchTrial),
        ("patch-regression", PatchRegression),
        ("regression-case", RegressionCase),
        ("case-result", CaseResult),
        ("version-comparison", GateInput),
        ("version-gate", VersionGate),
        ("engineering-project", Project),
        ("engineering-catalog", Catalog),
        ("jazzy-motion", MotionTrace),
        ("navigation-plan", MissionPlan),
        ("navigation-campaign", Campaign),
        ("navigation-pair", PairPlan),
        ("navigation-review", MissionReceipt),
        ("experiment-environment", EnvironmentCheck),
        ("experiment", Experiment),
        ("case", Case),
        ("cases", CaseList),
        ("revision", Revision),
        ("migration", Migration),
        ("job", Job),
        ("progress", Progress),
        ("run", Snapshot),
        ("motion-profile", MotionProfile),
        ("device-profile", DeviceProfile),
        ("device-plan", DevicePlan),
        ("host-inventory", HostInventory),
        ("capture-target", CaptureTarget),
        ("inventory-check", InventoryCheck),
        ("driver-profile", DriverProfile),
        ("driver-snapshot", DriverSnapshot),
        ("driver-check", DriverCheck),
        ("chain-check", ChainCheck),
        ("collector-policy", CollectorPolicy),
        ("collector-request", CollectorRequest),
        ("collector-task", CollectorTask),
        ("collector-status", CollectorStatus),
        ("collector-window", WindowConfig),
        ("collector-quality", CollectorQuality),
        ("collector-review", QualityReview),
        ("collector-recovery", RecoveryReceipt),
        ("collector-bundle", BundleIndex),
        ("collector-bundle-check", BundleCheck),
        ("compatibility", Compatibility),
        ("inspection", Inspection),
        ("error", Failure),
        ("preflight", Preflight),
        ("evidence", Evidence),
        ("diagnosis", Diagnosis),
        ("parameter-check", ParameterCheck),
        ("transform-check", TransformCheck),
        ("capture-plan", CapturePlan),
        ("runtime", Ledger),
        ("tool-audit", ToolAudit),
        ("investigation", Investigation),
        ("history", History),
        ("report", Report),
        ("cloud-preview", Preview),
        ("cloud-comparison", Comparison),
    ):
        schema = model.model_json_schema(
            mode="validation"
            if model
            in (
                Manifest,
                MonitorReadback,
                ExperimentRequest,
                MotionProfile,
                DeviceProfile,
                HostInventory,
                CaptureTarget,
                DriverProfile,
                DriverSnapshot,
                CollectorPolicy,
                CollectorRequest,
                CollectorTask,
                CollectorStatus,
                WindowConfig,
                CollectorQuality,
            )
            else "serialization"
        )
        schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
        yield ROOT / "contracts" / "v1" / f"{name}.schema.json", schema
    schema = ACTIONS.json_schema()
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    yield ROOT / "contracts" / "v1" / "action.schema.json", schema
    folder = ROOT / "examples" / "stop"
    report = inspect_incident(folder / "manifest.json", McapReader())
    yield folder / "inspection.json", report.model_dump(mode="json")
    sample = preflight(folder / "manifest.json", McapReader(), run_id="1" * 32)
    yield folder / "preflight.json", sample.model_dump(mode="json")
    yield folder / "evidence.json", sample.evidence[-1].model_dump(mode="json")
    folder = ROOT / "examples" / "incidents"
    for i, name in enumerate(("protection", "stale", "uncertain"), start=2):
        result = diagnose_incident(folder / f"{name}.json", McapReader(), run_id=str(i) * 32)
        yield folder / f"{name}.diagnosis.json", result.model_dump(mode="json")
    demo = Investigator(McapReader(), ScriptedModel()).investigate(
        folder / "stale.json", run_id="5" * 32, clock=lambda: 0
    )
    yield folder / "stale.investigation.json", demo.model_dump(mode="json")
    report = build_report(
        folder / "stale.json", Investigator(McapReader(), ScriptedModel()), archived=demo
    )
    yield folder / "stale.report.html", render_report(report)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    for path, value in artifacts():
        text = (
            value
            if isinstance(value, str)
            else json.dumps(value, ensure_ascii=False, indent=2) + "\n"
        )
        if args.check:
            if not path.is_file() or path.read_text(encoding="utf-8") != text:
                raise SystemExit(f"Contract drift: {path.relative_to(ROOT)}")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
