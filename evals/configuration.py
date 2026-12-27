"""Counterfactual checks. Every group shares one recording, never one input identity."""

from pathlib import Path

from nav2_triage.adapters.models.scripted import ScriptedModel
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.investigate import Investigator
from nav2_triage.application.report import build_report
from nav2_triage.interfaces.report import save_report

CASES = {
    "protection": ("N03", "consistent", "expected_stop", "configured_polygon_stop"),
    "conflict": ("N03", "conflict", "inconclusive", "configuration_conflict"),
    "missing": ("N03", "missing", "inconclusive", "configuration_missing"),
    "single": ("A03", "consistent", "mechanism_supported", "invalid_source_with_stale_scan"),
    "multiple": ("A03", "limited", "boundary_localized", "invalid_source_unresolved"),
}


def check_configurations(root: Path) -> list[dict]:
    folder = root / "configuration"
    folder.mkdir()
    examples = Path(__file__).resolve().parents[1] / "examples/configuration"
    service = Investigator(McapReader(), ScriptedModel())
    rows = []
    recordings: dict[str, str] = {}
    inputs: set[str] = set()
    for name, (key, status, verdict, reason) in CASES.items():
        report = build_report(examples / f"{name}.json", service)
        snap, result = report.snapshot, report.diagnosis
        correct = bool(
            result
            and result.configuration
            and result.configuration.status == status
            and result.decision.verdict == verdict
            and result.decision.reason == reason
            and recordings.setdefault(key, snap.recording_sha256) == snap.recording_sha256
            and snap.input_sha256 not in inputs
        )
        inputs.add(snap.input_sha256)
        save_report(folder / f"{name}.html", report)
        (folder / f"{name}.json").write_text(report.model_dump_json(indent=2), encoding="utf-8")
        rows.append(
            dict(
                case=key,
                name=name,
                correct=correct,
                status=result.configuration.status
                if result and result.configuration
                else "unavailable",
                run_id=snap.run_id,
                recording_sha256=snap.recording_sha256,
                input_sha256=snap.input_sha256,
            )
        )
    return rows
