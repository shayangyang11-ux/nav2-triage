"""Build observation panels from validated simulation archives or a declared Git capture."""

from dataclasses import dataclass
from hashlib import sha256
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from nav2_triage.adapters.storage.git_project import LocalGit
from nav2_triage.application.experiments.patch_regression import build_schedule
from nav2_triage.application.experiments.repair import adapter_inputs
from nav2_triage.application.inspect import load_document
from nav2_triage.application.project_diff import Commit, validate_project_path
from nav2_triage.application.stop_inquiry import digest
from nav2_triage.diagnostics.stamp_hypotheses import predictions
from nav2_triage.domain.collector import fingerprint
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.evidence import Digest
from scripts.engineering_catalog import demo_catalog

Ns = Annotated[str, Field(pattern=r"^(0|[1-9][0-9]{0,18})$")]


class Probe(Contract):
    frames: tuple[tuple[Ns, Ns], ...] = Field(min_length=1, max_length=128)
    published_ns: Ns
    evidence_sha256: Digest

    @model_validator(mode="after")
    def consistent(self) -> Self:
        last = -1
        for arrival, acquired in self.frames:
            if not last < int(arrival) or int(arrival) < int(acquired):
                raise ValueError("Expected ordered arrivals and comparable capture stamps")
            last = int(arrival)
        if int(self.published_ns) > last:
            raise ValueError("Future stamp outside supported model")
        return self

    def predict(self):
        return predictions(tuple((int(a), int(s)) for a, s in self.frames))


class Observations(Contract):
    schema_version: Literal["stamp-observations/v1"]
    commit: Commit
    entry: str
    entry_sha256: Digest
    topic: str = Field(
        pattern=r"^/[A-Za-z_][A-Za-z0-9_]*(/[A-Za-z_][A-Za-z0-9_]*)*$", max_length=160
    )
    reset_each_run: Literal[True]
    same_clock: Literal[True]
    probes: tuple[Probe, ...] = Field(min_length=3, max_length=12)

    @model_validator(mode="after")
    def validate_capture(self) -> Self:
        if len({p.evidence_sha256 for p in self.probes}) != len(self.probes):
            raise ValueError("Repeated capture reference")
        return self


@dataclass(frozen=True)
class Panel:
    label: str
    binding: dict
    probes: tuple[Probe, ...]
    controls: tuple[Probe, ...] = ()

    @property
    def table(self):
        return {f"p{i}": probe.predict() for i, probe in enumerate(self.probes)}

    @property
    def identity(self):
        return digest(
            "stamp-panel/v1", self.binding, [fingerprint(p) for p in self.probes + self.controls]
        )


def external(path, repo):
    if str(path).startswith(("//", chr(92) * 2)):
        raise ValueError("Local file required")
    data = load_document(path, Observations)
    validate_project_path(data.entry, {".py"})
    rev = LocalGit().snapshot(repo, data.commit, (data.entry,))
    if (
        rev.commit != data.commit
        or data.entry not in rev.files
        or sha256(rev.files[data.entry]).hexdigest() != data.entry_sha256
    ):
        raise ValueError("Entry does not match selected Git snapshot")
    return Panel("local", data.model_dump(exclude={"probes"}), data.probes)


def examples():
    catalog = demo_catalog()
    schedule = build_schedule(catalog.case.spec.trial)
    panels = []
    for version in catalog.versions:
        probes = []
        controls = []
        for trial, source, check, row in zip(
            schedule.trials,
            adapter_inputs(schedule),
            version.gate.checks,
            version.review.observations,
            strict=True,
        ):
            if trial.arm == "original":
                continue
            samples = row.probes
            stamps = {int(p.tick_ns) - int(p.age_ns) for p in samples}
            scans = source.stimulus.timing.scans
            if (
                len(samples) != 2
                or len(stamps) != 1
                or len({p.scan_ordinal for p in samples}) != 1
                or tuple(p.tick_ns for p in samples) != trial.probes_ns
                or tuple(p.age_ns for p in samples) != check.observed.ages_ns
                or row.recording_sha256 != check.observed.recording_sha256
                or int(scans[-1][0]) > int(samples[0].tick_ns)
            ):
                raise ValueError("Unbound simulation probe")
            probe = Probe(
                frames=scans, published_ns=str(stamps.pop()), evidence_sha256=row.recording_sha256
            )
            if trial.arm in ("candidate", "normal", "delayed"):
                probes.append(probe)
            else:
                controls.append(probe)
        if len(probes) != 6 or len(controls) != 4:
            raise ValueError("Expected two complete cadences")
        candidate = version.gate.request.candidate
        panels.append(
            Panel(
                candidate.name,
                dict(source_sha256=candidate.sha256, gate=fingerprint(version.gate)),
                tuple(probes),
                tuple(controls),
            )
        )
    return panels
