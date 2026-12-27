"""Compile a pinned workbench revision to a small, data-only timing experiment."""

from nav2_triage.application.experiments.contracts import (
    MAX_SCANS,
    Engine,
    ExperimentRequest,
    Frozen,
    Plan,
    TimingAnchor,
    TimingInput,
)
from nav2_triage.application.history import Archive
from nav2_triage.application.ports import InputError
from nav2_triage.application.report import Report
from nav2_triage.application.verify import INVALID_SOURCE
from nav2_triage.application.workbench.cases import Workbench
from nav2_triage.diagnostics.configuration import effective_timeout
from nav2_triage.domain.collector import fingerprint


def timing_input(report: Report, request: ExperimentRequest) -> TimingInput:
    s, d = report.snapshot, report.diagnosis
    if not d or report.investigation.trace.status != "completed":
        raise InputError("incomplete_run", "Select a completed investigation")
    timeout = effective_timeout(s, d.configuration)
    if not timeout or not int(timeout):
        raise InputError("unverified_timeout", "Expected an enabled, consistent source timeout")
    if not s.clock.comparable or not any(
        b.role == "observation" and b.status == "resolved" for b in s.bindings
    ):
        raise InputError(
            "unverified_scan", "Expected comparable clocks and a resolved scan channel"
        )
    scans: list[tuple[str, str]] = []
    for e in s.evidence:
        if e.role != "observation":
            continue
        sample = e.sample
        if len(scans) >= MAX_SCANS:
            raise InputError("experiment_budget", "Reduce the window to at most 4096 scans")
        if (
            not e.clock.header_on_log_clock
            or not sample.header_ns
            or sample.scan is None
            or sample.scan_frame_matches is False
        ):
            raise InputError("unverified_scan", "Check scan headers, decoding and frame mapping")
        scans.append((sample.log_ns, sample.header_ns))
    try:
        return TimingInput(
            window=s.window, tick_ms=request.tick_ms, timeout_ns=timeout, scans=tuple(scans)
        )
    except ValueError as exc:
        raise InputError(
            "invalid_timeline", "Check scan history, ordering and tick budget"
        ) from exc


def _anchor(report: Report) -> TimingAnchor | None:
    diagnosis = report.diagnosis
    if not diagnosis or diagnosis.decision.reason not in INVALID_SOURCE:
        return None
    obs = diagnosis.observation
    if (
        not obs.monitor
        or obs.scan_age_ns is None
        or len(obs.evidence_ids) < 2
        or obs.state not in ("fresh", "stale", "uncertain")
    ):
        return None
    rows = report.snapshot.evidence
    event = next(
        (e for e in rows if e.role == "monitor" and e.evidence_id == obs.evidence_ids[0]), None
    )
    if not event or event.phase != "event":
        return None
    at = int(event.sample.log_ns)
    scans = [e for e in rows if e.role == "observation" and int(e.sample.log_ns) < at]
    if not scans or scans[-1].evidence_id != obs.evidence_ids[1]:
        return None
    signal = next((h.signal for h in report.hypotheses if h.name == "scan_delivery"), None)
    return TimingAnchor(
        event_ns=event.sample.log_ns,
        monitor_id=event.evidence_id,
        scan_id=scans[-1].evidence_id,
        previous_scan_id=scans[-2].evidence_id if len(scans) > 1 else None,
        observed_age_ns=obs.scan_age_ns,
        scan_state=obs.state,
        alignment_ns=diagnosis.rules.alignment_ns,
        history=signal
        if signal in ("repeated_stamp", "advancing_stamp", "history_unclear")
        else "not_checked",
    )


def prepare(
    request: ExperimentRequest, bench: Workbench, archive: Archive, engine: Engine
) -> Frozen:
    with bench.repository.writer(create=False):
        case = bench.verify(request.case_id)
        if case.version != request.version:
            raise InputError("stale_case", "Case changed. Review the latest revision")
        revision = case.revisions[-1]
        if not revision.runs or revision.runs[-1].run_id != request.run_id:
            raise InputError("not_latest_run", "Select the latest investigation on this revision")
        report = bench.report(case.case_id, request.run_id, archive)
        data = timing_input(report, request)
    return Frozen(
        plan=Plan(
            request=request,
            anchor=_anchor(report),
            engine=engine,
            revision_id=revision.revision_id,
            input_sha256=report.snapshot.input_sha256,
            recording_sha256=report.snapshot.recording_sha256,
            timing_sha256=fingerprint(data),
            timeout_ns=data.timeout_ns,
            scan_count=len(data.scans),
            window=data.window,
        ),
        timing=data,
    )
