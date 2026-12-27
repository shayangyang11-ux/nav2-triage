"""Bounded snapshot access and normalization. Decoding belongs to the input adapter."""

import hashlib
from pathlib import Path

from nav2_triage.application.inspect import resolve_file
from nav2_triage.application.ports import (
    InputError,
    LocatedParameters,
    RecordingReader,
    decoder_for,
)
from nav2_triage.diagnostics.jazzy import normalize
from nav2_triage.domain.incident import Manifest
from nav2_triage.domain.parameters import ParameterSnapshot

MAX_BYTES = 256 * 1024


def read_parameters(
    path: Path, manifest: Manifest, reader: RecordingReader
) -> ParameterSnapshot | None:
    binding = manifest.deployment.parameter_binding if manifest.deployment else None
    if binding is None:
        return None
    if not manifest.parameters:
        return ParameterSnapshot(binding=binding, sha256=None, settings=None)
    source = resolve_file(path.resolve().parent, manifest.parameters)
    return read_parameter_file(source, manifest, reader)[0]


def read_parameter_file(
    source: Path, manifest: Manifest, reader: RecordingReader
) -> tuple[ParameterSnapshot, dict[str, int]]:
    with source.open("rb") as stream:
        return decode_snapshot(stream.read(MAX_BYTES + 1), manifest, reader)


def decode_snapshot(
    data: bytes, manifest: Manifest, reader: RecordingReader
) -> tuple[ParameterSnapshot, dict[str, int]]:
    binding = manifest.deployment.parameter_binding if manifest.deployment else None
    if not binding:
        raise InputError("missing_binding", "Select a monitor node in deployment.parameter_binding")
    if len(data) > MAX_BYTES:
        raise InputError("invalid_parameters", "Parameter snapshot exceeds 256 KiB")
    digest = hashlib.sha256(data).hexdigest()
    try:
        selected = decoder_for(reader).decode_parameters(manifest, data, binding.node)
        if selected is None:
            return ParameterSnapshot(binding=binding, sha256=digest, settings=None), {}
        snapshot = normalize(
            binding,
            digest,
            selected,
            transforms=bool(manifest.deployment and manifest.deployment.transform_query),
        )
        return snapshot, selected.lines if isinstance(selected, LocatedParameters) else {}
    except (ValueError, RecursionError, OverflowError) as exc:
        raise InputError(
            "invalid_parameters", "Invalid, ambiguous or unsupported ROS 2 parameter snapshot"
        ) from exc
