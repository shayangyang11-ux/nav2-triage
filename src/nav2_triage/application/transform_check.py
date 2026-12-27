"""Read-only CLI projection of the same query and coverage review as the agent."""

from pathlib import Path

from nav2_triage.application.compatibility import require_d01
from nav2_triage.application.ports import InputError, RecordingReader
from nav2_triage.application.preflight import preflight
from nav2_triage.diagnostics.baseline import diagnose
from nav2_triage.diagnostics.transforms import review_transforms
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.evidence import Digest, RunId
from nav2_triage.domain.incident import TransformQuery
from nav2_triage.domain.transforms import TransformReview


class TransformCheck(Contract):
    run_id: RunId
    input_sha256: Digest
    recording_sha256: Digest
    query: TransformQuery
    review: TransformReview


def check_transforms(path: Path, reader: RecordingReader) -> TransformCheck:
    report = preflight(path, reader)
    query = report.deployment.transform_query if report.deployment else None
    if not query:
        raise InputError(
            "missing_transform_query", "Set deployment.transform_query to enable transform review"
        )
    if "inspect_tf_chain" not in require_d01(report):
        raise InputError(
            "unavailable_transform_check",
            "Check device capabilities and monitor, scan and navigation inputs",
        )
    diagnosis = diagnose(report)
    return TransformCheck(
        run_id=report.run_id,
        input_sha256=report.input_sha256,
        recording_sha256=report.recording_sha256,
        query=query,
        review=review_transforms(report, diagnosis.observation, diagnosis.rules),
    )
