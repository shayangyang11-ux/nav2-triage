"""Verified read models and review commands. Decisions always come from the archived run."""

import hashlib
from datetime import UTC, datetime
from typing import Literal

from pydantic import Field

from nav2_triage.application.ports import InputError
from nav2_triage.application.report import Report
from nav2_triage.application.workbench.jobs import Detail, Runtime
from nav2_triage.domain.capture import CapturePlan
from nav2_triage.domain.cases import Action, Assessment, Handoff, Label, Review, Revision
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.evidence import Digest, RunId
from nav2_triage.domain.field import FieldCheck
from nav2_triage.domain.incident import Nanoseconds, Role, Window
from nav2_triage.domain.verdict import Decision


class Opinion(Contract):
    run_id: RunId
    actor: Label
    reason: Label
    evidence_ids: list[Digest] = Field(default_factory=list, max_length=16)


class Submit(Opinion):
    action: Literal["close", "collect", "dispute"]


class Append(Contract):
    import_id: RunId
    bundle_id: Digest
    source_run_id: RunId
    relation: Literal["correction", "supplement", "reproduction"]
    actor: Label
    reason: Label
    review_version: int | None = None
    items: list[Assessment] = Field(default_factory=list[Assessment], max_length=48)

    def handoff(self) -> Handoff:
        return Handoff(
            actor=self.actor.strip() or self.actor,
            review_version=self.review_version,
            items=tuple(self.items),
        )


def check_current(detail: Detail, version: int, run: str, *, reopen: bool = False) -> None:
    if detail.case.version != version:
        raise InputError("stale_case", "Check the latest case")
    if (detail.workflow == "closed") != reopen:
        raise InputError("case_closed" if not reopen else "not_closed", "Check the case state")
    if run != detail.selected_run_id:
        raise InputError("historical_revision", "Select the latest completed run")


def verified(runtime: Runtime, cid: str, run: str) -> Report:
    snap = runtime.queue.snapshot(run)
    if snap.case_id != cid:
        raise InputError("unknown_link", "Not linked to this case")
    if snap.status != "completed" or not snap.decision:
        raise InputError("no_result", "Only completed investigations can be reviewed")
    report = runtime.bench.report(cid, run, runtime.archive(None))
    if report.investigation.decision != snap.decision:
        raise InputError("snapshot_changed", "Review decision does not match replay")
    return report


def submit(runtime: Runtime, cid: str, version: int, key: str, command: Opinion) -> Review:
    action: Action = command.action if isinstance(command, Submit) else "reopen"
    digest = hashlib.sha256(
        f"{cid}/{version}/{action}/{command.model_dump_json()}".encode()
    ).hexdigest()
    if existing := runtime.queue.review(cid, key, digest):
        return existing
    d = runtime.queue.detail(cid)
    check_current(d, version, command.run_id, reopen=action == "reopen")
    report = verified(runtime, cid, command.run_id)
    if set(command.evidence_ids).difference(e.evidence_id for e in report.snapshot.evidence):
        raise InputError("evidence_not_found", "References must belong to the selected run")
    try:
        entry = Review(
            version=version + 1,
            previous_version=d.case.reviews[-1].version if d.case.reviews else None,
            revision_id=d.current_revision_id,
            run_id=command.run_id,
            action=action,
            actor=command.actor.strip(),
            reason=command.reason.strip(),
            created_utc=datetime.now(UTC).isoformat(),
            evidence_ids=tuple(command.evidence_ids),
            plan=report.capture_plan if action == "collect" else None,
        )
    except ValueError as exc:
        raise InputError(
            "invalid_review", "Check reviewer, reason, evidence and collection plan"
        ) from exc
    saved = runtime.queue.review(cid, key, digest, entry)
    assert saved is not None
    return saved


class Anchor(Contract):
    role: Role
    topic: str
    log_ns: Nanoseconds
    evidence_id: Digest
    count: int


class Findings(Contract):
    field_check: FieldCheck | None = None
    revision: Revision
    run_id: RunId
    config_id: str | None
    software_version: str | None
    query_ns: Nanoseconds | None
    transform: str | None
    window: Window
    decision: Decision
    plan: CapturePlan | None
    anchors: tuple[Anchor, ...]
    reviews: tuple[Review, ...]


def findings(detail: Detail, report: Report) -> Findings:
    snap = report.snapshot
    rev = next(
        r for r in detail.case.revisions if any(link.run_id == snap.run_id for link in r.runs)
    )
    spec = snap.deployment
    tf = report.transform_review
    onset = (
        {m.role: m.onset_ns for m in report.diagnosis.velocity_chain} if report.diagnosis else {}
    )
    refs = set(tf.evidence_ids if tf else ())
    if tf and tf.nearby_log_id:
        refs.add(tf.nearby_log_id)
    anchors: list[Anchor] = []
    for binding in snap.bindings:
        rows = [e for e in snap.evidence if e.role == binding.role]
        if not rows:
            continue
        best = min(
            rows,
            key=lambda e: (
                e.sample.log_ns != onset.get(e.role),
                e.evidence_id not in refs,
                e.phase != "event",
                int(e.sample.log_ns),
            ),
        )
        anchors.append(
            Anchor(
                role=best.role,
                topic=best.topic,
                log_ns=best.sample.log_ns,
                evidence_id=best.evidence_id,
                count=len(rows),
            )
        )
    decision = report.investigation.decision
    assert decision
    return Findings(
        field_check=report.field_check,
        revision=rev,
        run_id=snap.run_id,
        config_id=spec.config_id if spec else None,
        software_version=spec.software_version if spec else None,
        query_ns=spec.transform_query.target_time_ns if spec and spec.transform_query else None,
        transform=tf.status if tf else None,
        window=snap.window,
        decision=decision,
        plan=report.capture_plan,
        anchors=tuple(anchors),
        reviews=tuple(r for r in detail.case.reviews if r.run_id == snap.run_id),
    )


class Comparison(Contract):
    left: Findings
    right: Findings
    comparable: bool
    blockers: tuple[str, ...]


def compare(runtime: Runtime, cid: str, left: str, right: str) -> Comparison:
    d = runtime.queue.detail(cid)
    if left == right or not {left, right}.issubset(d.completed_runs):
        raise InputError("invalid_pair", "Select two different completed runs of this case")
    a, b = verified(runtime, cid, left), verified(runtime, cid, right)
    before, after = findings(d, a), findings(d, b)
    x, y = a.snapshot, b.snapshot
    lo, hi = sorted([before.revision.ordinal, after.revision.ordinal])
    blockers: list[str] = []
    if any(r.relation == "reproduction" for r in d.case.revisions[lo:hi]):
        blockers.append("separate_trial")
    if x.recording_sha256 != y.recording_sha256:
        blockers.append("different_recording")
    clocks_a = {i.role: i.clock for i in x.bindings}
    clocks_b = {i.role: i.clock for i in y.bindings}
    if clocks_a.keys() != clocks_b.keys():
        blockers.append("different_roles")
    if (
        not x.clock.comparable
        or not y.clock.comparable
        or any(clocks_a[r] != clocks_b[r] for r in clocks_a.keys() & clocks_b.keys())
    ):
        blockers.append("clock_mismatch")
    if max(int(x.window.start_ns), int(y.window.start_ns)) >= min(
        int(x.window.end_ns), int(y.window.end_ns)
    ):
        blockers.append("no_overlap")
    return Comparison(left=before, right=after, comparable=not blockers, blockers=tuple(blockers))
