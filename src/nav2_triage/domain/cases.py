"""Identity and lineage of a case, independent of any recording or agent policy."""

from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from nav2_triage.domain.capture import CapturePlan
from nav2_triage.domain.collector import FollowUp, fingerprint
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.device import DeviceId
from nav2_triage.domain.evidence import Digest, RunId
from nav2_triage.domain.field import FieldContext
from nav2_triage.domain.incident import Window

Relation = Literal["initial", "supplement", "correction", "reproduction"]
Label = Annotated[str, Field(min_length=1, max_length=240, pattern=r"^[^\x00-\x1f\x7f]+$")]


Workflow = Literal["investigate", "review", "collect", "closed"]
Action = Literal["collect", "dispute", "close", "reopen"]


class Review(Contract):
    version: int = Field(ge=2)
    previous_version: int | None
    revision_id: RunId
    run_id: RunId
    action: Action
    actor: Label
    reason: Label
    created_utc: str
    evidence_ids: tuple[Digest, ...] = Field(max_length=16)
    plan: CapturePlan | None

    @model_validator(mode="after")
    def valid(self) -> Self:
        if not self.actor.strip() or not self.reason.strip():
            raise ValueError("Reviewer and reason are required")
        if len(set(self.evidence_ids)) != len(self.evidence_ids) or (
            self.action == "dispute" and not self.evidence_ids
        ):
            raise ValueError("Disputes require evidence and references must be unique")
        if (self.action == "collect") != bool(self.plan) or (
            self.plan and self.plan.run_id != self.run_id
        ):
            raise ValueError("Collection requires the source investigation plan")
        return self


class Assessment(Contract):
    item: int = Field(ge=0, lt=48)
    status: Literal["covered", "missing", "incomparable"]
    reason: Label


class Handoff(Contract):
    actor: Label
    review_version: int | None
    items: tuple[Assessment, ...] = Field(max_length=48)


class CaptureOrigin(Contract):
    recording_window: Window | None = Field(default=None, exclude_if=lambda v: v is None)
    field_context: FieldContext | None = Field(default=None, exclude_if=lambda v: v is None)
    archive_sha256: Digest
    recording_sha256: Digest
    external_target_sha256: Digest | None
    task_sha256: Digest
    task_id: DeviceId
    mode: Literal["ros2", "offline_replay"]
    origin: Literal["capture", "recovery"]
    state: Literal["completed", "partial"]
    messages: int = Field(gt=0)
    findings: tuple[str, ...]
    follow_up: FollowUp | None

    @model_validator(mode="after")
    def recovered_is_partial(self) -> Self:
        context = self.field_context
        if context:
            span = self.recording_window
            if (
                context.archive_sha256 != self.archive_sha256
                or not span
                or int(context.window.start_ns) - int(context.history_ns) < int(span.start_ns)
                or int(context.window.end_ns) > int(span.end_ns)
            ):
                raise ValueError("Invalid incident window or archive reference")
        if self.origin == "recovery" and self.state != "partial":
            raise ValueError("Recovery cannot establish a complete recording")
        return self


class Material(Contract):
    capture: CaptureOrigin | None = Field(default=None, exclude_if=lambda v: v is None)
    bundle_id: Digest
    manifest_sha256: Digest
    recording_sha256: Digest
    parameters_sha256: Digest | None
    input_sha256: Digest
    incident_id: str
    device_id: str | None
    size_bytes: int = Field(gt=0)
    coverage: Literal["ok", "partial", "no_data"]
    warnings: tuple[str, ...]

    @model_validator(mode="after")
    def capture_matches(self) -> Self:
        if self.capture and (
            self.capture.recording_sha256 != self.recording_sha256
            or self.capture.task_id != self.incident_id
        ):
            raise ValueError("Capture refers to a different recording or task")
        return self


class RunLink(Contract):
    run_id: RunId
    linked_utc: str
    version: int = Field(ge=1)


class Revision(Contract):
    revision_id: RunId
    ordinal: int = Field(ge=1)
    parent_revision_id: RunId | None
    source_run_id: RunId | None
    relation: Relation
    reason: Label
    created_utc: str
    version: int = Field(ge=1)
    material: Material
    runs: tuple[RunLink, ...] = ()
    handoff: Handoff | None = Field(default=None, exclude_if=lambda v: v is None)


class Case(Contract):
    schema_version: Literal["case/v1"] = "case/v1"
    case_id: RunId
    title: Label
    version: int = Field(ge=1)
    revisions: tuple[Revision, ...] = Field(min_length=1)

    reviews: tuple[Review, ...] = Field(default=(), exclude_if=lambda v: not v)

    def workflow(self, selected: str | None) -> Workflow:
        return workflow(selected, self.reviews[-1] if self.reviews else None)

    @model_validator(mode="after")
    def lineage(self) -> Self:
        previous = None
        seen: set[str] = set()
        runs: set[str] = set()
        versions: list[int] = []
        for index, item in enumerate(self.revisions, 1):
            if (
                item.ordinal != index
                or item.parent_revision_id != (previous.revision_id if previous else None)
                or (item.relation == "initial") != (index == 1)
                or item.material.bundle_id in seen
                or not item.reason.strip()
            ):
                raise ValueError("Invalid revision lineage")
            if item.source_run_id and not (
                previous
                and any(
                    r.run_id == item.source_run_id and r.version < item.version
                    for r in previous.runs
                )
            ):
                raise ValueError("Source run must precede the revision and belong to its parent")
            if previous:
                if item.version <= previous.version:
                    raise ValueError("Invalid revision order")
                before, after = previous.material, item.material
                if (
                    item.relation == "correction"
                    and before.recording_sha256 != after.recording_sha256
                ):
                    raise ValueError("A correction must keep the same recording")
                if before.device_id != after.device_id and item.relation != "reproduction":
                    raise ValueError("Device identity changed, use a separate reproduction")
            seen.add(item.material.bundle_id)
            versions.append(item.version)
            last_link = item.version - 1
            for link in item.runs:
                if link.run_id in runs or link.version <= last_link:
                    raise ValueError("Invalid run link")
                last_link = link.version
                runs.add(link.run_id)
                if link.version != item.version:
                    versions.append(link.version)
            previous = item
        by_run = {link.run_id: (r, link.version) for r in self.revisions for link in r.runs}
        prior: Review | None = None
        for entry in self.reviews:
            bound = by_run.get(entry.run_id)
            if (
                not bound
                or bound[0].revision_id != entry.revision_id
                or bound[1] >= entry.version
                or entry.previous_version != (prior.version if prior else None)
                or (prior and entry.version <= prior.version)
                or (entry.action == "reopen") != bool(prior and prior.action == "close")
                or (
                    prior
                    and prior.action == "close"
                    and (entry.run_id != prior.run_id or entry.version != prior.version + 1)
                )
                or (entry.plan and entry.plan.input_sha256 != bound[0].material.input_sha256)
                or (
                    bound[0].ordinal < len(self.revisions)
                    and self.revisions[bound[0].ordinal].version <= entry.version
                )
            ):
                raise ValueError("Invalid review lineage")
            prior = entry
            versions.append(entry.version)
        if prior and prior.action == "close" and prior.version != self.version:
            raise ValueError("Closed case must be reopened first")
        for revision in self.revisions:
            handoff = revision.handoff
            capture = revision.material.capture
            if capture and capture.follow_up:
                link = capture.follow_up
                source = next(
                    (r for r in reversed(self.reviews) if r.version < revision.version), None
                )
                if (
                    not source
                    or not source.plan
                    or source.run_id != link.run_id
                    or revision.source_run_id != link.run_id
                    or fingerprint(source.plan) != link.plan_sha256
                    or source.plan.include_startup != link.include_startup
                    or not handoff
                    or handoff.review_version != source.version
                ):
                    raise ValueError("Capture does not answer the active collection plan")
            if not handoff:
                continue
            origin = next((e for e in reversed(self.reviews) if e.version < revision.version), None)
            request = (
                origin
                if origin and origin.run_id == revision.source_run_id and origin.plan
                else None
            )
            count = len(request.plan.streams) if request and request.plan else 0
            if (
                not revision.source_run_id
                or not handoff.actor.strip()
                or handoff.review_version != (request.version if request else None)
                or sorted(i.item for i in handoff.items) != list(range(count))
                or any(
                    not i.reason.strip()
                    or (revision.relation == "reproduction" and i.status != "incomparable")
                    for i in handoff.items
                )
            ):
                raise ValueError("Invalid collection assessment")
        if (
            not self.title.strip()
            or sorted(versions) != list(range(1, len(versions) + 1))
            or len(versions) != self.version
        ):
            raise ValueError("Invalid case title or change history")
        return self


def workflow(selected: str | None, latest: Review | None) -> Workflow:
    if not selected:
        return "investigate"
    if latest and latest.run_id == selected:
        action = latest.action
        if action == "close":
            return "closed"
        if action == "collect":
            return "collect"
    return "review"


class CaseSummary(Contract):
    device_id: str | None = None
    workflow: Workflow = "investigate"
    case_id: RunId
    title: Label
    version: int
    revisions: int
    updated_utc: str


class CaseList(Contract):
    schema_version: Literal["cases/v1"] = "cases/v1"
    cases: tuple[CaseSummary, ...]


class Migration(Contract):
    schema_version: Literal["migration/v1"] = "migration/v1"
    source_version: Literal[1] = 1
    target_version: Literal[2] = 2
    runs: int
    events: int
    calls: int
    evidence: int
