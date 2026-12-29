"""Compose a fresh, scoped preflight with the deterministic diagnosis."""

from pathlib import Path

from nav2_triage.application.compatibility import require_d01
from nav2_triage.application.ports import InputError, RecordingReader
from nav2_triage.application.preflight import preflight
from nav2_triage.diagnostics.baseline import diagnose
from nav2_triage.diagnostics.stamp_trace import trace_stamps
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.evidence import Digest, RunId
from nav2_triage.domain.parameters import ConfigurationReview, ParameterSnapshot
from nav2_triage.domain.stamp_trace import StampTrace
from nav2_triage.domain.verdict import Decision, Diagnosis, Rules


class ParameterCheck(Contract):
    run_id: RunId
    input_sha256: Digest
    recording_sha256: Digest
    parameters: ParameterSnapshot
    review: ConfigurationReview
    decision: Decision
    evidence_ids: tuple[Digest, ...]


def check_parameters(path: Path, reader: RecordingReader) -> ParameterCheck:
    snapshot = preflight(path, reader)
    if not snapshot.parameters:
        raise InputError(
            "missing_binding", "Set deployment.parameter_binding to select a monitor node"
        )
    require_d01(snapshot)
    result = diagnose(snapshot)
    assert result.configuration is not None
    return ParameterCheck(
        run_id=snapshot.run_id,
        input_sha256=snapshot.input_sha256,
        recording_sha256=snapshot.recording_sha256,
        parameters=snapshot.parameters,
        review=result.configuration,
        decision=result.decision,
        evidence_ids=result.observation.evidence_ids,
    )


def stamp_trace(path: Path, reader: RecordingReader) -> StampTrace:
    snapshot = preflight(path, reader)
    require_d01(snapshot)
    return trace_stamps(snapshot, Rules())


def diagnose_incident(
    path: Path, reader: RecordingReader, *, run_id: str | None = None
) -> Diagnosis:
    snapshot = preflight(path, reader, run_id=run_id)
    require_d01(snapshot)
    return diagnose(snapshot)
