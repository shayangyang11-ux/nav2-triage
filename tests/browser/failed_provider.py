"""Create a failed report for the browser with a local transport and no credentials."""

import sys
from pathlib import Path

from nav2_triage.adapters.models.cloud import PROFILES, CloudModel
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.cloud import CloudGateway
from nav2_triage.application.preflight import preflight
from nav2_triage.application.report import cloud_report
from nav2_triage.harness.protocol import ProviderFailure
from nav2_triage.interfaces.report import save_report


def unavailable(*args):
    raise ProviderFailure("provider_busy")


if __name__ == "__main__":
    reader = McapReader()
    snapshot = preflight(
        Path(__file__).resolve().parents[2] / "examples/incidents/stale.json", reader
    )
    profile = PROFILES["deepseek"]
    api = CloudGateway(profile, lambda: CloudModel(profile, "fixture", unavailable))
    plan = api.preview(snapshot, 200000)
    result, audit = api.execute(snapshot, reader, 200000, plan.approval)
    save_report(Path(sys.argv[1]), cloud_report(snapshot, result, audit))
