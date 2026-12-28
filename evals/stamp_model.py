"""Optional one-shot DeepSeek selection over a pinned anonymous numerical table."""

import json
import os
import re
from typing import Literal

from pydantic import Field

from evals.stamp_inquiry import PER_REQUEST, action, readings
from nav2_triage.adapters.models.cloud import PROFILES, CloudModel, post
from nav2_triage.adapters.models.disclosure import unique
from nav2_triage.application.stop_inquiry import digest
from nav2_triage.diagnostics.stamp_hypotheses import NAMES
from nav2_triage.harness.protocol import ProviderFailure, Quote, Reply, Usage, Wire

PROFILE = PROFILES["deepseek"]
PIN = "d478a039178d60f0cc2b4a61118b76f6e6e1b85f0b5a75e5f39497b8d0c95eaf"
LABELS = {f"h{i}": name for i, name in enumerate(NAMES)}
PROMPT = """Identify one timestamp behavior from an anonymous table. Each p row is an independent experiment. Columns h0 through h6 predict the final timestamp in nanoseconds. Only hypotheses matching ALL measured values exactly survive. Call decide once per turn with one action. Choose an unused p to measure, with at most two measurements. Prefer a row that separates hypotheses into small groups, considering the next measurement too. Each hypothesis is equally plausible. If exactly one survives, return its h immediately. For zero survivors return conflict. If multiple survive, use another informative p if possible, otherwise return ambiguous. No prose."""


class Turn(Wire):
    selection: str | None = Field(default=None, pattern=r"^(p[0-5]|h[0-6]|conflict|ambiguous)$")
    model: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9._-]{1,96}$")
    usage: Usage | None = None
    refused: bool = False
    failure: (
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


def payload(table, observed):
    options = [k for k in table if k not in observed] if len(observed) < 2 else []
    if observed:
        options.extend([*LABELS, "conflict", "ambiguous"])
    spec = dict(
        type="object",
        properties=dict(action=dict(type="string", enum=options)),
        required=["action"],
        additionalProperties=False,
    )
    view = dict(
        columns=list(LABELS), predictions=table, measured=observed, remaining=2 - len(observed)
    )
    body = dict(
        model=PROFILE.model,
        temperature=0,
        stream=False,
        max_tokens=256,
        thinking={"type": "disabled"},
        messages=[
            dict(role="system", content=PROMPT),
            dict(role="user", content=json.dumps(view, separators=(",", ":"))),
        ],
        tools=[dict(type="function", function=dict(name="decide", parameters=spec))],
        tool_choice=dict(type="function", function=dict(name="decide")),
    )
    data = json.dumps(body, separators=(",", ":")).encode()
    if len(data) + 1024 > 4096:
        raise ValueError("Oversized summary")
    return data, options


def disclosure(panels):
    values = [(p.table, [s.published_ns for s in p.probes]) for p in panels]
    if digest(values) != PIN or len(panels) != 3:
        raise ValueError("Only the fixed simulation panels may leave the host")
    details = dict(
        protocol="anonymous_stamp_v1",
        endpoint=PROFILE.endpoint,
        model=PROFILE.model,
        maximum_requests=9,
        reserved_microcny=9 * PER_REQUEST,
        source_pin=PIN,
        initial_request=json.loads(payload(panels[0].table, {})[0]),
        possible_results=[values[i][1] for i in range(3)],
    )
    return dict(**details, approval=digest(details))


class TrialModel:
    model_id = "stamp_flash_v1"
    accounting = "provider_tokens"

    def __init__(self, table, record=None):
        self.table = table
        self.record = record
        self.turns = []
        self._client = None

    @classmethod
    def campaign(cls, panels, approval, transport=post):
        if disclosure(panels)["approval"] != approval:
            raise ValueError("Approval mismatch")
        key = os.environ.get(PROFILE.key_variable, "")
        if not re.fullmatch(r"[!-~]{8,512}", key):
            raise ValueError("Missing provider key")
        models = []
        for panel in panels:
            instance = cls(panel.table)
            instance._client = CloudModel(PROFILE, key, transport)
            instance._expected = {f"p{i}": int(p.published_ns) for i, p in enumerate(panel.probes)}
            models.append(instance)
        return models

    def quote(self, context):
        return Quote(input_tokens=4096, cost_microusd=0, cost_microcny=PER_REQUEST)

    def respond(self, context, *, timeout_ms):
        if context.step != len(self.turns) + 1 or context.step > 3 or context.output_limit != 256:
            raise ProviderFailure("provider_quota")
        measured = readings(context.receipts)
        body, options = payload(self.table, measured)

        def select(token):
            if token not in options:
                raise ValueError("Out of scope action")
            return action(LABELS.get(token, token), context).model_dump_json()

        if self._client is None:
            turn = self.record[len(self.turns)]
            self.turns.append(turn)
            if turn.failure:
                raise ProviderFailure(turn.failure)
            return Reply(
                content=select(turn.selection) if turn.selection else "",
                refused=turn.refused,
                complete=bool(turn.selection or turn.refused),
                usage=turn.usage,
                returned_model=turn.model,
            )
        if any(self._expected.get(k) != v for k, v in measured.items()):
            raise ProviderFailure("provider_protocol")
        selection = None

        def decode(raw):
            nonlocal selection
            data = json.loads(raw, object_pairs_hook=unique)
            if (
                not isinstance(data, dict)
                or set(data) != {"action"}
                or not isinstance(data["action"], str)
            ):
                raise ValueError("Expected exactly one token")
            response = select(data["action"])
            selection = data["action"]
            return response

        try:
            reply = self._client.complete_tool(body, timeout_ms, decode)
        except ProviderFailure as exc:
            self.turns.append(Turn(failure=exc.code))
            raise
        self.turns.append(
            Turn(
                selection=selection,
                model=reply.returned_model,
                usage=reply.usage,
                refused=reply.refused,
            )
        )
        return reply
