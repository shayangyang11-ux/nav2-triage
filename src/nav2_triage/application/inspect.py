"""Read a versioned incident manifest and scope every file to its directory."""

import json
import re
from pathlib import Path, PureWindowsPath
from typing import NoReturn

from pydantic import ValidationError

from nav2_triage.application.ports import InputError, RecordingReader
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.incident import Inspection, Manifest

MAX_MANIFEST_BYTES = 64 * 1024
_DEVICE = re.compile(r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³])", re.I)


def _unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise InputError("invalid_manifest", "Duplicate JSON keys are not allowed")
    return obj


def _invalid_number(_: str) -> NoReturn:
    raise InputError("invalid_manifest", "Non-finite JSON numbers are not allowed")


def load_manifest(path: Path) -> Manifest:
    return load_document(path, Manifest)


def load_document[T: Contract](path: Path, model: type[T]) -> T:
    if not path.is_file():
        raise InputError("missing_manifest", "Expected a local manifest file")
    with path.open("rb") as stream:
        data = stream.read(MAX_MANIFEST_BYTES + 1)
    return parse_document(data, model)


def parse_document[T: Contract](data: bytes, model: type[T]) -> T:
    """Use identical size, duplicate-key and strict schema checks for files and archive members."""
    if len(data) > MAX_MANIFEST_BYTES:
        raise InputError("invalid_manifest", "Manifest exceeds 64 KiB")
    try:
        payload = data.decode("utf-8-sig")
        json.loads(payload, object_pairs_hook=_unique_keys, parse_constant=_invalid_number)
        return model.model_validate_json(payload)
    except ValidationError as exc:
        issue = exc.errors(include_input=False, include_url=False)[0]
        location = ".".join(map(str, issue["loc"])) or "root"
        raise InputError("invalid_manifest", f"{location}: {issue['msg']}") from exc
    except (ValueError, RecursionError) as exc:
        raise InputError("invalid_manifest", "Expected valid UTF-8 JSON") from exc


def relative_parts(reference: str) -> tuple[str, ...]:
    # Check portable syntax before touching the filesystem, including UNC and drive paths.
    windows = PureWindowsPath(reference)
    if (
        not windows.parts
        or windows.anchor
        or ".." in windows.parts
        or ":" in reference
        or "\x00" in reference
        or any(
            part.endswith((" ", ".")) or _DEVICE.fullmatch(part.split(".")[0].rstrip())
            for part in windows.parts
        )
    ):
        raise InputError("invalid_path", "Expected a relative file within the incident directory")
    return windows.parts


def resolve_file(root: Path, reference: str) -> Path:
    current = root
    for part in relative_parts(reference):
        current = current / part
        if current.is_symlink() or current.is_junction():
            raise InputError("invalid_path", "Symlinks and junctions are not accepted")
    resolved = current.resolve()
    if not resolved.is_relative_to(root):
        raise InputError("invalid_path", "Reference leaves the incident directory")
    if not resolved.is_file():
        raise InputError("missing_file", "A referenced local file is missing")
    return resolved


def resolve_incident(path: Path) -> tuple[Manifest, Path]:
    if str(path).startswith(("//", "\\\\")):
        raise InputError("invalid_path", "Network manifests are not accepted")
    path = path.resolve()
    manifest = load_manifest(path)
    recording = resolve_file(path.parent, manifest.recording)
    if manifest.parameters is not None:
        resolve_file(path.parent, manifest.parameters)
    return manifest, recording


def inspect_incident(path: Path, reader: RecordingReader) -> Inspection:
    manifest, recording = resolve_incident(path)
    return reader.inspect(recording, manifest)
