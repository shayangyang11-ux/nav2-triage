"""Freeze a validated reusable adapter into the input covered by the run fingerprint."""

from pathlib import Path

from nav2_triage.application.inspect import MAX_MANIFEST_BYTES, load_document, resolve_incident
from nav2_triage.application.ports import InputError
from nav2_triage.domain.device import DeviceProfile
from nav2_triage.domain.incident import Deployment
from nav2_triage.domain.motion import MotionProfile


def apply_profile(manifest: Path, profile: Path, output: Path) -> None:
    _embed(manifest, load_document(profile, MotionProfile), output)


def apply_device(manifest: Path, profile: Path, output: Path) -> None:
    _embed(manifest, load_document(profile, DeviceProfile), output)


def _embed(manifest: Path, profile: DeviceProfile | MotionProfile, output: Path) -> None:
    incident, _ = resolve_incident(manifest)
    if output.parent.resolve() != manifest.resolve().parent or output.suffix.lower() != ".json":
        raise InputError("invalid_output", "Choose a new JSON beside the incident manifest")
    key = "device" if isinstance(profile, DeviceProfile) else "motion"
    deployment = incident.deployment or Deployment(config_id=key + "-only")
    configured = deployment.model_copy(update={key: profile})
    updated = incident.model_copy(update={"deployment": configured})
    data = (updated.model_dump_json(indent=2) + "\n").encode()
    if len(data) > MAX_MANIFEST_BYTES:
        raise InputError("invalid_manifest", "Combined manifest exceeds 64 KiB")
    try:
        with output.open("xb") as stream:
            stream.write(data)
    except FileExistsError as exc:
        raise InputError("output_exists", "Choose a new output manifest") from exc
