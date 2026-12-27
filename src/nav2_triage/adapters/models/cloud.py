"""Non-streaming, single-destination HTTPS transport. No redirects, retries or raw logs."""

import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from http.client import HTTPException, HTTPSConnection
from typing import Literal
from urllib.parse import urlsplit

from nav2_triage.adapters.models.disclosure import FACTS, PROMPT_HASH, request, translate, unique
from nav2_triage.application.cloud import CloudGateway, Profile
from nav2_triage.application.ports import InputError
from nav2_triage.harness.protocol import Context, ProviderFailure, Quote, Reply, Usage

MAX_RESPONSE = 128 * 1024
PROFILES = {
    "deepseek": Profile(
        provider="deepseek",
        endpoint="https://api.deepseek.com/chat/completions",
        model="deepseek-flash",
        model_id="deepseek_flash_d01_v1",
        key_variable="DEEPSEEK_API_KEY",
        prompt_version="d01_cloud_v5",
        prompt_sha256=PROMPT_HASH,
        fact_names=FACTS,
    ),
    "qwen": Profile(
        provider="qwen",
        endpoint="https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
        model="qwen3.7-plus",
        model_id="qwen_3_7_plus_d01_v1",
        key_variable="DASHSCOPE_API_KEY",
        prompt_version="d01_cloud_v5",
        prompt_sha256=PROMPT_HASH,
        fact_names=FACTS,
    ),
}
Transport = Callable[[Profile, str, bytes, int], bytes]


def post(profile: Profile, key: str, body: bytes, timeout_ms: int) -> bytes:
    if profile != PROFILES[profile.provider]:
        raise ValueError("Unapproved destination")
    url = urlsplit(profile.endpoint)
    connection = HTTPSConnection(url.netloc, timeout=timeout_ms / 1000)
    try:
        connection.request(
            "POST",
            url.path,
            body,
            {
                "Authorization": "Bearer " + key,
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        response = connection.getresponse()
        if response.status in (401, 403):
            raise ProviderFailure("provider_auth")
        if response.status == 402:
            raise ProviderFailure("provider_quota")
        if response.status == 429:
            raise ProviderFailure("provider_busy")
        if response.status >= 500:
            raise ProviderFailure("provider_unavailable")
        if response.status != 200:
            raise ProviderFailure("provider_rejected")
        data = response.read(MAX_RESPONSE + 1)
        if len(data) > MAX_RESPONSE:
            raise ProviderFailure("provider_protocol")
        return data
    except TimeoutError:
        raise ProviderFailure("provider_timeout") from None
    except (HTTPException, OSError):
        raise ProviderFailure("provider_unavailable") from None
    finally:
        connection.close()


def _meter(data: object) -> tuple[int, int] | None:
    match data:
        case None:
            return None
        case {"prompt_tokens": int(a), "completion_tokens": int(b), "total_tokens": int(total)}:
            if (
                not any(isinstance(v, bool) for v in (a, b, total))
                and 0 < a <= 2_000_000
                and 0 <= b <= 2_000_000
                and total == a + b
            ):
                return a, b
        case _:
            pass
    raise ValueError("Invalid usage")


def _arguments(data: object) -> str:
    # Require one complete function call. Ignore text and provider-specific metadata.
    match data:
        case {
            "choices": [
                {
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "tool_calls": [
                            {
                                "type": "function",
                                "function": {"name": "decide", "arguments": str(args)},
                            }
                        ],
                    },
                }
            ]
        }:
            return args
        case _:
            raise ValueError("Expected one complete action")


@dataclass(frozen=True, slots=True)
class CloudModel:
    profile: Profile
    key: str = field(repr=False)
    transport: Transport = post
    accounting: Literal["provider_tokens"] = "provider_tokens"

    @property
    def model_id(self) -> str:
        return self.profile.model_id

    def _body(self, context: Context) -> bytes:
        return request(context, self.profile.model, deepseek=self.profile.provider == "deepseek")

    def _estimate(self, inputs: int, outputs: int) -> int:
        return (
            inputs * self.profile.input_microcny_per_token
            + outputs * self.profile.output_microcny_per_token
        )

    def quote(self, context: Context) -> Quote:
        # Reserve one token per serialized byte plus provider chat-template headroom.
        tokens = len(self._body(context)) + 1024
        return Quote(
            input_tokens=tokens,
            cost_microusd=0,
            cost_microcny=self._estimate(tokens, context.output_limit),
        )

    def respond(self, context: Context, *, timeout_ms: int) -> Reply:
        return self.complete_tool(
            self._body(context), timeout_ms, lambda args: translate(args, context)
        )

    def complete_tool(self, body: bytes, timeout_ms: int, decode: Callable[[str], str]) -> Reply:
        raw = self.transport(self.profile, self.key, body, timeout_ms)
        try:
            if len(raw) > MAX_RESPONSE:
                raise ValueError
            data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
            match data:
                case {"model": str(model)}:
                    pass
                case _:
                    raise ValueError
            family = (
                r"deepseek-(?:v[0-9.]+-)?flash(?:-[a-zA-Z0-9.-]+)?"
                if self.profile.provider == "deepseek"
                else r"qwen3\.7-plus(?:-[0-9-]+)?"
            )
            if (
                len(model) > 96
                or not re.fullmatch(family, model, re.I | re.ASCII)
                or self.key in model
            ):
                raise ValueError
            tokens = _meter(data["usage"] if "usage" in data else None)
        except (ValueError, RecursionError):
            raise ProviderFailure("provider_protocol") from None
        usage = (
            Usage(
                input_tokens=tokens[0],
                output_tokens=tokens[1],
                cost_microusd=0,
                cost_microcny=self._estimate(*tokens),
            )
            if tokens
            else None
        )
        # Refusal is terminal. Never log provider prose or retry a declined request.
        match data:
            case {"choices": [{"message": {"refusal": str(text)}}]} if text.strip():
                return Reply(content="", usage=usage, refused=True, returned_model=model)
            case {"choices": [{"finish_reason": "content_filter"}]}:
                return Reply(content="", usage=usage, refused=True, returned_model=model)
            case _:
                pass
        # Preserve metering even for truncated, malformed and parallel tool calls.
        try:
            action = decode(_arguments(data))
        except (ValueError, RecursionError):
            action = ""
        return Reply(content=action, usage=usage, complete=bool(action), returned_model=model)


def gateway(name: str) -> CloudGateway:
    if name not in PROFILES:
        raise InputError("unknown_provider", "Choose deepseek or qwen")
    profile = PROFILES[name]

    def connect() -> CloudModel:
        key = os.environ.get(profile.key_variable, "")
        if not re.fullmatch(r"[!-~]{8,512}", key):
            raise InputError("missing_key", "Set " + profile.key_variable + " locally")
        return CloudModel(profile, key)

    return CloudGateway(profile, connect)
