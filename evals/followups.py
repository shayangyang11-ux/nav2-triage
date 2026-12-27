"""NT-011 checks kept outside the denominator of the original corpus."""

from pathlib import Path

from nav2_triage.adapters.models.scripted import ScriptedModel
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.investigate import Investigator
from nav2_triage.application.report import build_report
from nav2_triage.interfaces.report import save_report

CASES = {
    "tf": ("A05", "inspect_tf_log", "tf_lookup", "tf_error_nearby"),
    "first-frame": ("A04", "inspect_scan_history", "scan_delivery", "first_after_event"),
    "stale": ("A03", "inspect_scan_history", "scan_delivery", "repeated_stamp"),
}


def check_followups(root: Path) -> list[dict]:
    folder = root / "followups"
    folder.mkdir()
    examples = Path(__file__).resolve().parents[1] / "examples/investigation"
    service = Investigator(McapReader(), ScriptedModel())
    rows = []
    for name, (key, tool, target, signal) in CASES.items():
        report = build_report(examples / f"{name}.json", service)
        trace = report.investigation.trace
        finding = next((h for h in report.hypotheses if h.name == target), None)
        verdict = "mechanism_supported" if key == "A03" else "boundary_localized"
        correct = bool(
            report.diagnosis
            and report.diagnosis.decision.verdict == verdict
            and trace.metrics.executions == 6
            and trace.receipts[-1].tool == tool
            and finding
            and finding.status == "lead"
            and finding.signal == signal
            and finding.evidence_ids
        )
        save_report(folder / f"{name}.html", report)
        (folder / f"{name}.json").write_text(report.model_dump_json(indent=2), encoding="utf-8")
        rows.append(
            dict(
                case=key,
                name=name,
                correct=correct,
                signal=finding.signal if finding else None,
                run_id=trace.run_id,
                input_sha256=report.snapshot.input_sha256,
            )
        )
    return rows
