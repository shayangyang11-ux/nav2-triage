"""Closed tool contract for simulation decisions. Never send identifiers or raw case text."""

import json
import os
import re
from hashlib import sha256
from queue import Empty, Queue
from threading import Thread

from nav2_triage.adapters.models.cloud import PROFILES, CloudModel, Transport, post
from nav2_triage.application.experiments.guidance import Choice, Observation, PlannerSpec, Selection
from nav2_triage.application.ports import InputError
from nav2_triage.harness.protocol import ProviderFailure, Reply

PROMPT = """Plan a differential-drive simulation, never control hardware. Use decide exactly once.
For hypothesis, test_stamp predicts advancing scan delivery with frozen headers; test_delivery tests
the competing explanation that frames stopped. A large reduction from age_ms to adjusted_ms favors
test_stamp. For contrast, first verify the baseline measured both stops. Choose compare_default to
change the timeout by 300 ms, or compare_alternate to use the other listed qualified value if the
response is close to the tolerance boundary. Avoid running with inadequate evidence.
For followup respect the independent outcome. collect_headers requests paired sensor and receipt
timestamps; collect_transport requests publisher and subscriber delivery records; inspect_motion
requests controller output and motion evidence; inspect_sources checks other observation sources;
repeat_build requires a common simulator build. Only use allowed choices. Copy all supplied reference
numbers in order. Reference 1 is the investigation; numbers 2 and 3 identify measured trials.
No explanations, commands or claims of a verified physical cause."""


def body(obs: Observation, model: str, deepseek: bool) -> bytes:
    function = {
        "name": "decide",
        "parameters": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "choice": {"type": "string", "enum": obs.allowed},
                "references": {"type": "array", "items": {"type": "integer"}},
            },
            "required": ["choice", "references"],
        },
    }
    return json.dumps(
        {
            "model": model,
            "temperature": 0,
            "stream": False,
            "max_tokens": 256,
            "messages": [
                {"role": "system", "content": PROMPT},
                {"role": "user", "content": obs.model_dump_json()},
            ],
            "tools": [{"type": "function", "function": function}],
            "tool_choice": {"type": "function", "function": {"name": "decide"}},
            **({"thinking": {"type": "disabled"}} if deepseek else {"enable_thinking": False}),
        },
        separators=(",", ":"),
    ).encode()


class OfflinePlanner:
    spec = PlannerSpec(
        provider="offline",
        model="navigation-policy-v1",
        endpoint="local",
        policy_sha256=sha256(b"offline-nav-v1:timing-gap:residual-120").hexdigest(),
        max_microcny=0,
    )

    def respond(self, obs: Observation) -> Reply:
        choice: Choice
        if obs.phase == "hypothesis":
            choice = "test_stamp" if obs.adjusted_ms < obs.timeout_ms else "collect_headers"
        elif obs.phase == "contrast" and "compare_default" in obs.allowed:
            first = obs.measurements[0]
            residual = max(
                abs((v or 0) - obs.timeout_ms) for v in (first.freeze_ms, first.blackout_ms)
            )
            choice = (
                "compare_alternate"
                if residual >= 120 and abs(obs.alternate_ms - obs.timeout_ms) > 300
                else "compare_default"
            )
        elif (
            obs.phase == "followup"
            and obs.hypothesis == "delivery_loss"
            and "collect_transport" in obs.allowed
        ):
            choice = "collect_transport"
        else:
            choice = obs.allowed[0]
        return Reply(
            content=Selection(choice=choice, references=obs.references).model_dump_json(),
            usage=None,
        )


class RemotePlanner:
    def __init__(self, name: str, transport: Transport = post):
        if name not in PROFILES:
            raise InputError("unknown_provider", "Expected offline, deepseek or qwen")
        self.profile = PROFILES[name]
        self.transport = transport
        self.spec = PlannerSpec(
            provider=self.profile.provider,
            model=self.profile.model,
            endpoint=self.profile.endpoint,
            policy_sha256=sha256(PROMPT.encode()).hexdigest(),
            max_microcny=30720,
        )

    def respond(self, obs: Observation) -> Reply:
        key = os.environ.get(self.profile.key_variable, "")
        if not re.fullmatch(r"[!-~]{8,512}", key):
            raise ProviderFailure("provider_auth")
        payload = body(obs, self.spec.model, self.spec.provider == "deepseek")
        if len(payload) + 1024 > self.spec.input_limit:
            raise ProviderFailure("provider_quota")
        result: Queue[Reply | ProviderFailure] = Queue(maxsize=1)

        def send() -> None:
            try:
                model = CloudModel(self.profile, key, self.transport)
                result.put(model.complete_tool(payload, self.spec.timeout_ms, lambda args: args))
            except ProviderFailure as exc:
                result.put(exc)
            except Exception:
                result.put(ProviderFailure("provider_protocol"))

        Thread(target=send, daemon=True, name="navigation-advisor").start()
        try:
            value = result.get(timeout=self.spec.timeout_ms / 1000)
        except Empty:
            raise ProviderFailure("provider_timeout") from None
        if isinstance(value, ProviderFailure):
            raise value
        return value
