"""Closed three-turn blind probe protocol. No arbitrary source, identifiers or free-form replies."""

import json
import os
import re
from hashlib import sha256
from typing import Literal

from pydantic import Field

from evals.probe_fixtures import CASES, LIMIT, NOW, SAMPLES, fixture_pin, public_source
from nav2_triage.adapters.models.cloud import PROFILES, CloudModel, post
from nav2_triage.adapters.models.disclosure import unique
from nav2_triage.harness.protocol import (
    Citation,
    Collect,
    Inspect,
    ProviderFailure,
    Quote,
    Reply,
    Submit,
    Usage,
    Wire,
)

PIN = "b35d322365d09272a8944fd9b83e91c61a817dea4832eaacf930b4416e0ebd35"
RESERVE = 10240
OUTPUT = 256
PROMPT = """Investigate a synthetic scan publisher in ms. The first return value is the published timestamp. The second is telemetry only. Options are hidden booleans fixed within this incident. A stop is required iff now - packet.stamp > timeout. A false_stop changes fresh to expired. A missed_stop changes expired to fresh. Find a probe that flips this decision. Call decide exactly once per turn.
Turns 1 and 2: pick one unused sample, predict the incident hypothesis and the line assigning the suspect timestamp. Reconsider using measured output. Turn 3: choose report. Report a flip only if measured and give the assignment line that caused it. Otherwise report no_flip and line 0 (tested samples only). Use refs=[] for tests and refs=[1,2] for report. No prose."""


class Choice(Wire):
    action: Literal["steady", "edge", "batch", "retry", "late", "report"]
    hypothesis: Literal["false_stop", "missed_stop", "no_flip"]
    line: int = Field(ge=0, le=32)
    refs: list[int] = Field(max_length=2)


class Turn(Wire):
    choice: Choice | None = None
    usage: Usage | None = None
    returned_model: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9._-]{1,96}$")
    refused: bool = False
    error: (
        Literal[
            "provider_auth",
            "provider_quota",
            "provider_busy",
            "provider_unavailable",
            "provider_protocol",
            "provider_timeout",
            "provider_rejected",
        ]
        | None
    ) = None


def actions(context):
    if len(context.receipts) == 2:
        return ["report"]
    return [t.name for t in context.tools]


def translate(choice, context, line_count):
    if (
        choice.action not in actions(context)
        or choice.line > line_count
        or ((choice.line == 0) != (choice.hypothesis == "no_flip"))
    ):
        raise ValueError("Invalid selection")
    if choice.action != "report":
        if choice.refs:
            raise ValueError("A probe takes no references")
        return Inspect(kind="inspect", tool=choice.action, arguments=context.scope)
    if choice.refs != [1, 2]:
        raise ValueError("Both original probe references required")
    refs = tuple(
        Citation(call_id=r.call_id, evidence_ids=r.result.evidence_ids) for r in context.receipts
    )
    if choice.hypothesis == "no_flip":
        return Collect(kind="collect", need="more_coverage", citations=refs)
    return Submit(kind="submit", verdict=choice.hypothesis, citations=refs)


def payload(index, context, profile, history=()):
    if fixture_pin() != PIN or index not in range(len(CASES)):
        raise ValueError("Unapproved synthetic sources")
    options = actions(context)
    if not set(options) <= set(SAMPLES) | {"report"}:
        raise ValueError("Unknown probe")
    measurements = []
    for i, r in enumerate(context.receipts, 1):
        if r.tool not in SAMPLES:
            raise ValueError("Unknown receipt")
        published = int(r.result.get("published_ms"))
        if not 0 < published <= SAMPLES[r.tool].arrival:
            raise ValueError("Invalid measurement")
        measurements.append([i, r.tool, published])
    view = dict(
        source=public_source(CASES[index]),
        now=NOW,
        timeout=LIMIT,
        fields=next(iter(SAMPLES.values()))._fields,
        samples=SAMPLES,
        measurements_ref_sample_published=measurements,
        previous_predictions=[[c.action, c.hypothesis, c.line] for c in history],
        turn=context.step,
    )
    properties = dict(
        action=dict(type="string", enum=options),
        hypothesis=dict(type="string", enum=["false_stop", "missed_stop", "no_flip"]),
        line=dict(type="integer"),
        refs=dict(type="array", items=dict(type="integer")),
    )
    parameters = dict(
        type="object", properties=properties, required=list(properties), additionalProperties=False
    )
    messages = [
        dict(role="system", content=PROMPT),
        dict(role="user", content=json.dumps(view, separators=(",", ":"))),
    ]
    request = dict(
        model=profile.model,
        temperature=0,
        stream=False,
        max_tokens=OUTPUT,
        messages=messages,
        tools=[dict(type="function", function=dict(name="decide", parameters=parameters))],
        tool_choice=dict(type="function", function=dict(name="decide")),
    )
    if profile.provider == "deepseek":
        request["thinking"] = {"type": "disabled"}
    else:
        request["enable_thinking"] = False
    data = json.dumps(request, separators=(",", ":")).encode()
    if len(data) + 1024 > 4096:
        raise ValueError("Request too large")
    return data


def disclosure(provider):
    profile = PROFILES[provider]
    if fixture_pin() != PIN:
        raise ValueError("Unapproved source change")
    return dict(
        protocol="blind_probe_v1",
        provider=provider,
        model=profile.model,
        endpoint=profile.endpoint,
        prompt=PROMPT,
        source_pin=PIN,
        sources=[public_source(c) for c in CASES],
        samples=SAMPLES,
        now_ms=NOW,
        timeout_ms=LIMIT,
        output_limit=OUTPUT,
        input_reserve=4096,
        max_requests=len(CASES) * 3,
        max_microcny=RESERVE * 3 * len(CASES),
        fields=[
            "turn",
            "allowed actions",
            "references",
            "sample name",
            "published ms",
            "previous predictions (sample, hypothesis, line)",
            "tool schema",
        ],
    )


def approval(provider):
    return sha256(
        json.dumps(disclosure(provider), sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


class ProbeCloud:
    accounting = "provider_tokens"

    def __init__(self, provider, index, expected, transport=post):
        if approval(provider) != expected:
            raise ValueError("Preview approval mismatch")
        self.profile = PROFILES[provider]
        self.index = index
        self.model_id = provider + "_probe_v1"
        key = os.environ.get(self.profile.key_variable, "")
        if not re.fullmatch(r"[!-~]{8,512}", key):
            raise ValueError("Missing local provider key")
        self.client = CloudModel(self.profile, key, transport)
        self.choices = []
        self.turns = []

    def quote(self, context):
        payload(self.index, context, self.profile, self.choices)
        return Quote(input_tokens=4096, cost_microusd=0, cost_microcny=RESERVE)

    def respond(self, context, *, timeout_ms):
        if context.step > 3 or context.output_limit != OUTPUT:
            raise ProviderFailure("provider_quota")

        def decode(raw):
            choice = Choice.model_validate(json.loads(raw, object_pairs_hook=unique), strict=True)
            action = translate(choice, context, len(CASES[self.index].code.splitlines()))
            self.choices.append(choice)
            return action.model_dump_json()

        if len(self.turns) != context.step - 1:
            raise ProviderFailure("provider_quota")
        try:
            reply = self.client.complete_tool(
                payload(self.index, context, self.profile, self.choices), timeout_ms, decode
            )
        except ProviderFailure as exc:
            self.turns.append(Turn(error=exc.code))
            raise
        self.turns.append(
            Turn(
                choice=self.choices[-1] if reply.complete and not reply.refused else None,
                usage=reply.usage,
                returned_model=reply.returned_model,
                refused=reply.refused,
            )
        )
        return reply


class Replay:
    """Reconstruct only normalized replies. No key lookup or HTTP client."""

    accounting = "provider_tokens"
    quote = ProbeCloud.quote

    def __init__(self, provider, index, turns):
        self.model_id = provider + "_probe_v1"
        self.profile = PROFILES[provider]
        self.index = index
        self.turns = turns
        self.choices = []
        self.consumed = 0

    def respond(self, context, *, timeout_ms):
        turn = self.turns[self.consumed]
        self.consumed += 1
        if turn.error:
            raise ProviderFailure(turn.error)
        content = ""
        if turn.choice:
            content = translate(
                turn.choice, context, len(CASES[self.index].code.splitlines())
            ).model_dump_json()
            self.choices.append(turn.choice)
        return Reply(
            content=content,
            usage=turn.usage,
            returned_model=turn.returned_model,
            refused=turn.refused,
            complete=bool(content or turn.refused),
        )
