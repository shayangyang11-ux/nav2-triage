"""Resolve a statically declared monitor launch against a recorded parameter snapshot."""

from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from typing import Literal, Protocol, cast

from nav2_triage.application.inspect import resolve_file, resolve_incident
from nav2_triage.application.parameter_diff import (
    ParameterDiff,
    Value,
    compare_with_evidence,
    setting_values,
)
from nav2_triage.application.parameter_input import read_parameter_file
from nav2_triage.application.ports import (
    InputError,
    LocatedParameters,
    RecordingReader,
    decoder_for,
)
from nav2_triage.application.project_diff import Commit, ProjectReader, validate_project_path
from nav2_triage.diagnostics.jazzy import normalize
from nav2_triage.domain.collector import fingerprint
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.evidence import Digest, Preflight
from nav2_triage.domain.incident import Manifest


@dataclass(frozen=True)
class Layer:
    line: int
    content: str | LocatedParameters


class LaunchReader(Protocol):
    def parse(
        self, path: str, data: bytes, node: str, shares: dict[str, str]
    ) -> tuple[Layer, ...]: ...


class Origin(Contract):
    file: str
    sha256: Digest
    launch_line: int
    kind: Literal["yaml", "inline", "other_node"]


class Inputs(Contract):
    commit: Commit
    launch: str
    launch_sha256: Digest
    node: str
    layers: tuple[Origin, ...]


class Definition(Contract):
    layer: int
    line: int
    literal: str


class Resolution(Contract):
    field: str
    key: str
    result: Value
    definitions: tuple[Definition, ...]


class LaunchTrace(Contract):
    schema_version: Literal["launch-trace/v1"] = "launch-trace/v1"
    scope: Literal["static_launch_only"] = "static_launch_only"
    inputs: Inputs
    parameters: ParameterDiff
    resolutions: tuple[Resolution, ...]
    review_required: bool


@dataclass(frozen=True)
class LaunchContext:
    trace: LaunchTrace
    manifest: Manifest
    baseline: dict[str, Value] | None
    evidence: Preflight


def _display(value: object) -> str:
    if isinstance(value, tuple):
        return "[" + ", ".join(_display(v) for v in cast(tuple[object, ...], value)) + "]"
    if isinstance(value, Decimal):
        return format(value, "f")
    return str(value)


def trace_launch(
    path: Path,
    repository: Path,
    revision: str,
    launch: str,
    shares: dict[str, str],
    reader: RecordingReader,
    project: ProjectReader,
    parser: LaunchReader,
) -> LaunchTrace:
    return prepare_launch(path, repository, revision, launch, shares, reader, project, parser).trace


def prepare_launch(
    path: Path,
    repository: Path,
    revision: str,
    launch: str,
    shares: dict[str, str],
    reader: RecordingReader,
    project: ProjectReader,
    parser: LaunchReader,
    *,
    run_id: str | None = None,
) -> LaunchContext:
    validate_project_path(launch, {".py", ".xml"})
    manifest, recording = resolve_incident(path)
    binding = manifest.deployment.parameter_binding if manifest.deployment else None
    if not binding or not manifest.parameters:
        raise InputError("missing_binding", "Provide a monitor snapshot and full node name")
    baseline = read_parameter_file(
        resolve_file(path.resolve().parent, manifest.parameters), manifest, reader
    )
    source = project.snapshot(repository, revision, (launch,))
    data = source.files.get(launch)
    if data is None:
        raise InputError("missing_launch", "Launch file not found in the selected commit")
    layers = parser.parse(launch, data, binding.node, shares)
    names = tuple(dict.fromkeys(s.content for s in layers if isinstance(s.content, str)))
    if not 1 <= len(layers) <= 32 or len(names) > 8:
        raise InputError("launch_budget", "Expected 1-32 layers and at most eight YAML files")
    for name in names:
        validate_project_path(name, {".yaml", ".yml"})
    files: dict[str, bytes] = {}
    if names:
        # The branch can advance between the two reads. Only reuse its pinned object ID.
        pinned = project.snapshot(repository, source.commit, names)
        if pinned.commit != source.commit:
            raise InputError("revision_changed", "Launch and parameter revisions differ")
        files = pinned.files
    merged = LocatedParameters()
    history: dict[str, list[Definition]] = {}
    origins: list[Origin] = []
    digest = sha256(data).hexdigest()
    cache: dict[str, dict[str, object] | None] = {}
    total_keys = 0
    try:
        for i, layer in enumerate(layers, 1):
            selected: dict[str, object] | None
            if isinstance(layer.content, str):
                name = layer.content
                if name not in files:
                    raise InputError("missing_config", f"Missing YAML at launch line {layer.line}")
                if name not in cache:
                    cache[name] = decoder_for(reader).decode_parameters(
                        manifest, files[name], binding.node
                    )
                selected = cache[name]
                origins.append(
                    Origin(
                        file=name,
                        sha256=sha256(files[name]).hexdigest(),
                        launch_line=layer.line,
                        kind="yaml" if selected is not None else "other_node",
                    )
                )
                if selected is None:
                    continue
            else:
                selected = layer.content
                origins.append(
                    Origin(file=launch, sha256=digest, launch_line=layer.line, kind="inline")
                )
            if not isinstance(selected, LocatedParameters):
                raise InputError("missing_lines", "This parameter decoder lacks source locations")
            total_keys += len(selected)
            if total_keys > 4096:
                raise InputError("launch_budget", "Too many flattened parameter assignments")
            for key, value in selected.items():
                merged[key] = value
                merged.lines[key] = selected.lines[key]
                history.setdefault(key, []).append(
                    Definition(layer=i, line=selected.lines[key], literal=_display(value))
                )
        inputs = Inputs(
            commit=source.commit,
            launch=launch,
            launch_sha256=digest,
            node=binding.node,
            layers=tuple(origins),
        )
        snapshot = normalize(
            binding,
            fingerprint(inputs),
            merged,
            transforms=bool(manifest.deployment and manifest.deployment.transform_query),
        )
    except (ValueError, OverflowError, RecursionError) as exc:
        raise InputError(
            "invalid_parameters", "Cannot resolve the declared ROS parameters"
        ) from exc
    if not snapshot.settings:
        raise InputError(
            "incomplete_launch", "No complete monitor configuration for the bound node"
        )
    keys: dict[str, str] = {}
    values = setting_values(snapshot.settings, merged.lines, keys=keys)
    resolutions = tuple(
        Resolution(
            field=field,
            key=keys[field],
            result=value,
            definitions=tuple(history.get(keys[field], ())),
        )
        for field, value in values.items()
    )
    diff, evidence = compare_with_evidence(
        manifest, recording, reader, baseline, (snapshot, merged.lines), run_id=run_id
    )
    trace = LaunchTrace(
        inputs=inputs,
        parameters=diff,
        resolutions=resolutions,
        review_required=bool(
            diff.changes
            or diff.attention
            or any(o.kind == "other_node" for o in origins)
            or any(len({d.literal for d in r.definitions}) > 1 for r in resolutions)
        ),
    )
    settings = baseline[0].settings
    return LaunchContext(
        trace, manifest, setting_values(settings, baseline[1]) if settings else None, evidence
    )
