"""Explicit approval of one immutable snapshot, destination, disclosure and budget."""

from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
from typing import Literal

from pydantic import Field

from nav2_triage.application.compatibility import require_d01
from nav2_triage.application.investigate import Investigation, Investigator
from nav2_triage.application.ports import InputError, RecordingReader
from nav2_triage.domain.evidence import Digest, Preflight
from nav2_triage.domain.incident import Contract
from nav2_triage.domain.verdict import Rules
from nav2_triage.harness.events import Limits
from nav2_triage.harness.protocol import Model


class Profile(Contract):
    provider: Literal["deepseek", "qwen"]
    endpoint: str
    model: str
    model_id: str
    key_variable: str
    prompt_sha256: Digest
    prompt_version: Literal[
        "d01_cloud_v1", "d01_cloud_v2", "d01_cloud_v3", "d01_cloud_v4", "d01_cloud_v5"
    ] = "d01_cloud_v1"
    thinking: Literal[False] = False
    temperature: Literal[0] = 0
    pricing: Literal["cny_20261224_peak_no_cache"] = "cny_20261224_peak_no_cache"
    input_microcny_per_token: Literal[2] = 2
    output_microcny_per_token: Literal[8] = 8
    fact_names: tuple[str, ...]


class Disclosure(Contract):
    rule_version: Literal["d01/1.0", "d01/1.1", "d01/1.2"] = Field(
        default="d01/1.0", exclude_if=lambda v: v == "d01/1.0"
    )
    schema_version: Literal["1"] = "1"
    input_sha256: Digest
    profile: Profile
    limits: Limits
    fields: tuple[str, ...] = (
        "static_instructions",
        "allowed_choices",
        "step",
        "correction_code",
        "receipt_number",
        "tool",
        "status",
        "facts",
        "quality_codes",
        "candidate_codes_and_receipt_numbers",
        "ranked_checks_and_remaining_slots",
    )
    excluded: tuple[str, ...] = (
        "mcap",
        "paths",
        "topic_names",
        "raw_logs",
        "identifiers",
        "absolute_timestamps",
        "coordinates",
        "raw_sensor_samples",
    )


class Preview(Contract):
    disclosure: Disclosure
    approval: Digest


def approval_for(disclosure: Disclosure) -> str:
    return sha256(disclosure.model_dump_json().encode()).hexdigest()


class CloudRun(Contract):
    disclosure: Disclosure
    approval: Digest


@dataclass(frozen=True)
class CloudGateway:
    profile: Profile
    connect: Callable[[], Model]

    def preview(self, snapshot: Preflight, budget: int) -> Preview:
        require_d01(snapshot)
        disclosure = Disclosure(
            rule_version=Rules().version,
            input_sha256=snapshot.input_sha256,
            profile=self.profile,
            limits=Limits(output_tokens=512, cost_microcny=budget),
        )
        return Preview(disclosure=disclosure, approval=approval_for(disclosure))

    def execute(
        self, snapshot: Preflight, reader: RecordingReader, budget: int, approval: str
    ) -> tuple[Investigation, CloudRun]:
        plan = self.preview(snapshot, budget)
        if approval != plan.approval:
            raise InputError(
                "approval_mismatch", "Preview the same recording, provider and budget first"
            )
        model = self.connect()
        if model.model_id != self.profile.model_id or model.accounting != "provider_tokens":
            raise InputError("provider_mismatch", "Provider does not match approval")
        result = Investigator(reader, model).run_snapshot(snapshot, limits=plan.disclosure.limits)
        return result, CloudRun(disclosure=plan.disclosure, approval=approval)
