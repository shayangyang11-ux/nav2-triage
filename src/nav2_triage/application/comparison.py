"""Pair two independent runs without triggering inference or excluding failed attempts."""

from pathlib import Path
from typing import Literal

from pydantic import ValidationError

from nav2_triage.application.ports import InputError
from nav2_triage.application.report import Report
from nav2_triage.domain.evidence import Digest, RunId
from nav2_triage.domain.incident import Contract

MAX_FILE = 64 * 1024 * 1024


class Summary(Contract):
    provider: str
    requested_model: str
    returned_models: tuple[str, ...]
    run_id: RunId
    status: str
    reason: str
    verdict: str | None
    attempts: int
    executions: int
    rejected: int
    elapsed_ms: int
    input_tokens: int
    output_tokens: int
    usage_known: bool
    known_estimate_microcny: int


class Comparison(Contract):
    schema_version: Literal["1"] = "1"
    input_sha256: Digest
    same_decision: bool | None
    runs: tuple[Summary, Summary]


def read_report(path: Path) -> Report:
    if not path.is_file():
        raise InputError("missing_report", "Expected a local JSON report")
    with path.open("rb") as stream:
        data = stream.read(MAX_FILE + 1)
    if len(data) > MAX_FILE:
        raise InputError("report_limit", "Report exceeds 64 MiB")
    try:
        return Report.model_validate_json(data)
    except (ValidationError, ValueError, RecursionError):
        raise InputError("invalid_report", "Expected a validated report v1 JSON file") from None


def _summary(report: Report) -> Summary:
    assert report.cloud
    profile = report.cloud.disclosure.profile
    trace = report.investigation.trace
    metrics = trace.metrics
    usage = metrics.usage
    decision = report.investigation.decision
    return Summary(
        provider=profile.provider,
        requested_model=profile.model,
        returned_models=tuple(
            dict.fromkeys(e.returned_model for e in trace.events if e.returned_model)
        ),
        run_id=trace.run_id,
        status=trace.status,
        reason=trace.reason,
        verdict=decision.verdict if decision else None,
        attempts=metrics.attempts,
        executions=metrics.executions,
        rejected=metrics.rejected,
        elapsed_ms=metrics.elapsed_ms,
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        usage_known=metrics.usage_known,
        known_estimate_microcny=usage.cost_microcny,
    )


def compare(left: Path, right: Path) -> Comparison:
    a, b = read_report(left), read_report(right)
    if not a.cloud or not b.cloud:
        raise InputError("missing_cloud_run", "Both reports must have provider provenance")
    x, y = a.cloud.disclosure, b.cloud.disclosure
    if (
        x.input_sha256 != y.input_sha256
        or a.snapshot.run_id == b.snapshot.run_id
        or a.investigation.rules != b.investigation.rules
        or x.profile.provider == y.profile.provider
        or x.limits != y.limits
        or x.profile.prompt_sha256 != y.profile.prompt_sha256
        or x.profile.fact_names != y.profile.fact_names
        or x.fields != y.fields
        or a.investigation.trace.tools != b.investigation.trace.tools
    ):
        raise InputError(
            "comparison_mismatch",
            "Use independent providers with the same input, policy and limits",
        )
    first, second = a.investigation.decision, b.investigation.decision
    return Comparison(
        input_sha256=x.input_sha256,
        same_decision=first == second if first and second else None,
        runs=(_summary(a), _summary(b)),
    )
