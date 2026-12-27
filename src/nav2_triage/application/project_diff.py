"""Bind one recorded incident to two pinned project versions without running project code."""

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from hashlib import sha256
from pathlib import Path, PurePosixPath
from typing import Annotated, Literal, Protocol

from pydantic import Field

from nav2_triage.application.inspect import relative_parts
from nav2_triage.application.parameter_diff import ParameterDiff, compare_snapshot
from nav2_triage.application.ports import InputError, RecordingReader
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.evidence import Digest

type Commit = Annotated[str, Field(pattern=r"^(?:[a-f0-9]{40}|[a-f0-9]{64})$")]
type Cue = Literal["timestamp", "timeout", "source", "protection"]
_SOURCE = {".py", ".cpp", ".cc", ".cxx", ".c", ".h", ".hpp", ".hxx", ".rs", ".xml"}
_MAX_SOURCES = 8
_MAX_EDITS = 160


@dataclass(frozen=True)
class Revision:
    commit: str
    files: dict[str, bytes]


class ProjectReader(Protocol):
    def snapshot(self, root: Path, ref: str, paths: tuple[str, ...]) -> Revision: ...


class EditedLine(Contract):
    side: Literal["base", "candidate"]
    line: int = Field(ge=1)
    text: str
    cues: tuple[Cue, ...]


class SourceDiff(Contract):
    path: str
    status: Literal["added", "deleted", "changed", "unchanged"]
    base_sha256: Digest | None
    candidate_sha256: Digest | None
    lines: tuple[EditedLine, ...] = Field(max_length=_MAX_EDITS)


class ProjectDiff(Contract):
    schema_version: Literal["project-diff/v1"] = "project-diff/v1"
    scope: Literal["selected_git_files_only"] = "selected_git_files_only"
    base_commit: Commit
    candidate_commit: Commit
    config: str
    parameters: ParameterDiff
    sources: tuple[SourceDiff, ...] = Field(max_length=_MAX_SOURCES)
    review_required: bool


def validate_project_path(name: str, extensions: set[str]) -> None:
    if (
        len(name) > 240
        or not name.isprintable()
        or "/".join(relative_parts(name)) != name
        or name.startswith("-")
        or any(part.lower() == ".git" for part in name.split("/"))
        or any(c in name for c in "*?[]")
        or PurePosixPath(name).suffix.lower() not in extensions
    ):
        raise InputError("invalid_path", "Select an explicit repository-relative file path")


def _cues(text: str, diff: ParameterDiff) -> tuple[Cue, ...]:
    # Literal review hints on edited lines only. They do not change the diagnosis.
    hits: list[Cue] = []
    if diff.baseline.observation.scan_age_ns is not None and re.search(
        r"\b(?:[a-zA-Z0-9_]*stamp(?:_ns)?|acquired_ns)\b", text, re.I
    ):
        hits.append("timestamp")
    if re.search(r"\bsource_timeout(?:_ns|_)?\b", text):
        hits.append("timeout")
    source = diff.baseline.review.selected_source
    if source and re.search(rf"\b{re.escape(source)}\b", text):
        hits.append("source")
    if any(re.search(rf"\b{re.escape(s)}\b", text) for s in diff.baseline.review.stop_zones):
        hits.append("protection")
    return tuple(hits)


def _text(data: bytes | None) -> list[str]:
    if data is None:
        return []
    try:
        lines = data.decode("utf8").splitlines(keepends=True)
    except UnicodeDecodeError as exc:
        raise InputError("invalid_source", "Expected UTF-8 source code") from exc
    if b"\0" in data or len(lines) > 4000 or any(len(line) > 2000 for line in lines):
        raise InputError("invalid_source", "Binary or oversized source file")
    return lines


def _source(name: str, a: bytes | None, b: bytes | None, diff: ParameterDiff) -> SourceDiff:
    if a is None and b is None:
        raise InputError("missing_source", "A selected source is absent from both revisions")
    left, right = _text(a), _text(b)
    edits: list[EditedLine] = []
    for op, i, j, k, end in SequenceMatcher(None, left, right).get_opcodes():
        if op == "equal":
            continue
        if len(edits) + j - i + end - k > _MAX_EDITS:
            raise InputError("diff_budget", "Too many edited lines in one source file")
        for n in range(i, j):
            text = left[n].rstrip("\r\n")
            edits.append(EditedLine(side="base", line=n + 1, text=text, cues=_cues(text, diff)))
        for n in range(k, end):
            text = right[n].rstrip("\r\n")
            edits.append(
                EditedLine(side="candidate", line=n + 1, text=text, cues=_cues(text, diff))
            )
    return SourceDiff(
        path=name,
        status="added"
        if a is None
        else "deleted"
        if b is None
        else "changed"
        if a != b
        else "unchanged",
        base_sha256=sha256(a).hexdigest() if a is not None else None,
        candidate_sha256=sha256(b).hexdigest() if b is not None else None,
        lines=tuple(edits),
    )


def compare_project(
    manifest: Path,
    repository: Path,
    base: str,
    candidate: str,
    config: str,
    sources: tuple[str, ...],
    reader: RecordingReader,
    project: ProjectReader,
) -> ProjectDiff:
    validate_project_path(config, {".yaml", ".yml"})
    if len(sources) > _MAX_SOURCES or len(set(sources)) != len(sources):
        raise InputError("invalid_selection", "Select up to eight distinct source files")
    for name in sources:
        validate_project_path(name, _SOURCE)
    paths = (config, *sources)
    a = project.snapshot(repository, base, paths)
    b = project.snapshot(repository, candidate, paths)
    if a.commit == b.commit:
        raise InputError("same_revision", "Choose two distinct commits")
    if config not in a.files or config not in b.files:
        raise InputError("missing_config", "The selected YAML must exist in both revisions")
    diff = compare_snapshot(manifest, b.files[config], reader, expected_baseline=a.files[config])
    changes = tuple(_source(name, a.files.get(name), b.files.get(name), diff) for name in sources)
    return ProjectDiff(
        base_commit=a.commit,
        candidate_commit=b.commit,
        config=config,
        parameters=diff,
        sources=changes,
        review_required=bool(
            diff.attention
            or diff.baseline.file_sha256 != diff.candidate.file_sha256
            or any(s.status != "unchanged" for s in changes)
        ),
    )
