"""Line-oriented offline agent interface. Only selected evidence leaves the host."""

import json
import sys

from nav2_triage.adapters.models.scripted import ScriptedModel

from .inquiry import FINDINGS, GAPS, action, observed, resolve


class Session(ScriptedModel):
    model_id = "chain_session"

    def __init__(self, exchange):
        self.exchange = exchange

    def select(self, context):
        request = dict(
            task="Investigate command delivery. Inspect runtime and deployment files. Submit a supported finding or request evidence.",
            step=context.step,
            available=[s.name for s in context.tools],
            seen=observed(context.receipts),
            conclusions=FINDINGS,
        )
        return action(self.exchange(request), context)


def stdio(request):
    print(json.dumps(request, separators=(",", ":")), flush=True)
    answer = sys.stdin.readline(66)
    if not answer.endswith("\n") or len(answer) > 65:
        raise ValueError("Expected one action name per line")
    return answer.strip()


def review(row):
    # Never publish the agent's proposed cause as confirmed unless its own evidence suffices.
    if row["status"] != "completed":
        return "unresolved"
    supported = resolve(row["observed"])
    if supported in GAPS:
        return supported
    return row["claim"] if supported == row["claim"] else "unresolved"
