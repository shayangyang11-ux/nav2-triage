"""Analytic and negative controls for recording-side TF coverage."""

import math
from pathlib import Path

from nav2_triage.adapters.models.scripted import ScriptedModel
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.investigate import Investigator
from nav2_triage.application.report import build_report
from nav2_triage.interfaces.report import save_report

EXPECTED = {
    "covered": "available",
    "future": "future_extrapolation",
    "past": "past_extrapolation",
    "broken": "disconnected",
    "gap": "sampling_gap",
    "latest": "available",
    "unknown": "missing_context",
}


def check_transforms(root: Path) -> list[dict]:
    folder = root / "transforms"
    folder.mkdir()
    service = Investigator(McapReader(), ScriptedModel())
    examples = Path(__file__).resolve().parents[1] / "examples/transforms"
    rows = []
    for name, status in EXPECTED.items():
        report = build_report(examples / f"{name}.json", service)
        review = report.transform_review
        ok = bool(
            review
            and review.status == status
            and bool(review.pose) == (status == "available")
            and report.diagnosis
            and report.diagnosis.decision.reason == "invalid_source_unresolved"
            and report.investigation.trace.metrics.executions == 6
        )
        if review and review.pose:
            # Laser sits 0.3 m ahead. Between queries the base translates 25 mm
            # along odom X and turns 0.05 rad about Z.
            expected = (0.3, 0, 0)
            angle = 0.0
            if name == "covered":
                angle = -0.05
                expected = (
                    0.3 * math.cos(angle) - 0.025 * math.cos(0.09),
                    0.3 * math.sin(angle) + 0.025 * math.sin(0.09),
                    0.0,
                )
            ok = (
                ok
                and math.dist(review.pose.translation, expected) < 1e-9
                and math.dist(
                    review.pose.rotation_xyzw, (0.0, 0.0, math.sin(angle / 2), math.cos(angle / 2))
                )
                < 1e-9
            )
        save_report(folder / f"{name}.html", report)
        (folder / f"{name}.json").write_text(report.model_dump_json(indent=2), encoding="utf-8")
        rows.append(
            dict(
                name=name,
                correct=ok,
                status=review.status if review else "unavailable",
                input_sha256=report.snapshot.input_sha256,
                run_id=report.snapshot.run_id,
            )
        )
    return rows
