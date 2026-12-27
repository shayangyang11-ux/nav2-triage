"""Independently replay and verify all cited tool results before publication."""

from nav2_triage.application.hypotheses import Hypothesis, reduce_hypotheses
from nav2_triage.application.investigate import Investigation
from nav2_triage.application.tools import Checks, snapshot_scope
from nav2_triage.application.verify import INVALID_SOURCE, Review
from nav2_triage.domain.evidence import Preflight
from nav2_triage.harness.protocol import Inspect, Receipt


def _replay(snapshot: Preflight, result: Investigation) -> dict[str, Receipt]:
    scope = snapshot_scope(snapshot)
    registry = Checks(snapshot, result.rules).registry()
    originals: dict[str, Receipt] = {}
    prior: tuple[Receipt, ...] = ()
    receipts = iter(result.trace.receipts)
    for event in result.trace.events:
        if event.kind == "request" and event.guidance:
            permitted = registry.available(scope, prior, lambda name, target: target == scope)
            if not set(event.offered or ()) <= {s.name for s in permitted}:
                raise ValueError("Unauthorized tool in planning context")
        if event.kind not in ("receipt", "cache_hit"):
            continue
        receipt = next(receipts)
        if receipt.cached_from:
            continue
        action = Inspect(kind="inspect", tool=receipt.tool, arguments=scope)
        offered = registry.available(scope, prior, lambda name, target: target == scope)
        if receipt.tool in originals or not any(t.name == receipt.tool for t in offered):
            raise ValueError("Invalid investigation path")
        tool = registry.resolve(action, scope, offered, lambda name, target: target == scope)
        if tool.handler(scope) != receipt.result:
            raise ValueError("Receipt differs from the evidence snapshot")
        prior += (receipt,)
        originals[receipt.tool] = receipt
    accepted = result.trace.accepted
    if not accepted or Review(snapshot)(accepted, prior) != result.decision:
        raise ValueError("Investigation failed independent review")
    return originals


def findings(snapshot: Preflight, result: Investigation) -> tuple[Hypothesis, ...]:
    if not (
        snapshot.deployment
        and result.decision
        and (snapshot.deployment.investigation or snapshot.parameters)
    ):
        return ()
    receipts = _replay(snapshot, result)
    if not snapshot.deployment.investigation or result.decision.reason not in INVALID_SOURCE:
        return ()
    return reduce_hypotheses(receipts, any(t.name == "inspect_tf_log" for t in result.trace.tools))
