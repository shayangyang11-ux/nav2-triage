"""Host-owned adapters and scoped tools. Input documents select names, never callables."""

from collections.abc import Callable, Mapping
from pathlib import Path
from types import MappingProxyType

from nav2_triage.application.ports import InputError, RecordingReader, decoder_for
from nav2_triage.domain.device import Plugin
from nav2_triage.domain.evidence import WindowScan
from nav2_triage.domain.incident import Inspection, Manifest
from nav2_triage.harness.policy import Eligible, Registry, Tool
from nav2_triage.harness.protocol import Handler, Result, Scope, ToolSpec


class RecordingSources:
    """Use one explicit selection for metadata and for window reads."""

    def __init__(self, readers: Mapping[str, RecordingReader]) -> None:
        self._readers = MappingProxyType(dict(readers))

    def _select(self, manifest: Manifest) -> RecordingReader:
        reader = self._readers.get(manifest.recording_adapter)
        if reader is None:
            raise InputError(
                "unsupported_recording_adapter", "No installed reader for this recording adapter"
            )
        return reader

    def decode_parameters(
        self, manifest: Manifest, data: bytes, node: str
    ) -> dict[str, object] | None:
        return decoder_for(self._select(manifest)).decode_parameters(manifest, data, node)

    def inspect(self, recording: Path, manifest: Manifest) -> Inspection:
        return self._select(manifest).inspect(recording, manifest)

    def read_window(self, recording: Path, manifest: Manifest) -> WindowScan:
        return self._select(manifest).read_window(recording, manifest)


def bind_tools(
    plugin: Plugin,
    bound: Scope,
    enabled: tuple[str, ...],
    handlers: Mapping[str, Callable[[], Result]],
    *,
    eligible: Eligible | None = None,
) -> Registry:
    """Ensure plugin metadata, implementation and the capability plan agree."""
    declared = {t.name for t in plugin.tools}
    if len(declared) != len(plugin.tools) or set(handlers) != declared:
        raise ValueError("Plugin handlers must exactly match the declared tools")
    if len(set(enabled)) != len(enabled) or not set(enabled) <= declared:
        raise ValueError("Unexpected tool in capability plan")

    def bind(check: Callable[[], Result]) -> Handler:
        def read(scope: Scope) -> Result:
            if scope != bound:
                raise ValueError("Different snapshot")
            return check()

        return read

    return Registry(
        tuple(
            Tool(ToolSpec(name=t.name, requires=t.requires), bind(handlers[t.name]))
            for t in plugin.tools
            if t.name in enabled
        ),
        eligible=eligible,
    )
