from pathlib import Path
from typing import Protocol, runtime_checkable

from nav2_triage.domain.device import DevicePlan
from nav2_triage.domain.evidence import Evidence, Preflight, WindowScan
from nav2_triage.domain.incident import Failure, Inspection, Manifest

__all__ = [
    "DevicePlan",
    "Evidence",
    "Failure",
    "InputError",
    "Inspection",
    "LocatedParameters",
    "ParameterDecoder",
    "Preflight",
    "RecordingReader",
    "decoder_for",
]


class InputError(Exception):
    """Stable error code and safe user message for invalid inputs."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


class LocatedParameters(dict[str, object]):
    """Optional one-based source map for decoded values. Kept outside evidence identities."""

    def __init__(self) -> None:
        super().__init__()
        self.lines: dict[str, int] = {}


@runtime_checkable
class ParameterDecoder(Protocol):
    def decode_parameters(
        self, manifest: Manifest, data: bytes, node: str
    ) -> dict[str, object] | None: ...


def decoder_for(reader: object) -> ParameterDecoder:
    if not isinstance(reader, ParameterDecoder):
        raise InputError("unsupported_parameters", "No parameter decoder for the selected adapter")
    return reader


class RecordingReader(Protocol):
    def inspect(self, recording: Path, manifest: Manifest) -> Inspection: ...

    def read_window(self, recording: Path, manifest: Manifest) -> WindowScan: ...
