"""Paired, source-masked replay with an independent conditional baseline."""

from dataclasses import asdict, replace
from itertools import combinations

from nav2_triage.adapters.models.stop import StopPlanner
from nav2_triage.application.stop_inquiry import LIMITS, Reading, digest, investigate
from nav2_triage.diagnostics.stop_evidence import BASE, INPUT, SOURCES

# Scoring only. Never pass the fixture arm to the tool registry or model.
EXPECTED = dict(
    original="stamp_changed",
    delayed="already_old",
    normal="forward",
    candidate="forward",
    obstacle="guard_stop",
    blackout="arrival_gap",
)


def subset(case, hidden):
    return replace(case, readings=tuple(r for r in case.readings if r.source not in hidden))


def rule(case, *, cross_check=False):
    """Ordinary nested checks, same input fields, no hypothesis catalogue."""
    facts = {r.source: r.state for r in case.readings}
    if (facts.get("command"), facts.get("motion")) in (("pass", "still"), ("blocked", "moving")):
        return "review_conflict", ()
    if cross_check and (facts.get("monitor"), facts.get("motion")) in (
        ("clear", "still"),
        ("invalid", "moving"),
        ("guard", "moving"),
    ):
        return "review_conflict", ()
    required = BASE + ((INPUT,) if facts.get("scan") == "expired" else ())
    if missing := tuple(k for k in required if k not in facts):
        return "collect_evidence", missing
    signals = tuple(facts[k] for k in BASE)
    if signals == ("pass", "moving", "clear", "fresh"):
        return "forward", ()
    if signals == ("blocked", "still", "guard", "near"):
        return "guard_stop", ()
    if signals == ("blocked", "still", "invalid", "gap"):
        return "arrival_gap", ()
    if signals == ("blocked", "still", "invalid", "expired"):
        return {"fresh_changed": "stamp_changed", "old_preserved": "already_old"}.get(
            facts[INPUT], "review_conflict"
        ), ()
    return "review_conflict", ()


def inspect(case):
    trace, decision = investigate(case, StopPlanner())
    fixed, needs = rule(case)
    return dict(
        run_id=trace.run_id,
        scope=trace.scope.model_dump(),
        decision=decision.decision,
        evidence=asdict(decision),
        rule=fixed,
        rule_needs=needs,
        cross_rule=rule(case, cross_check=True)[0],
        calls=[r.model_dump(mode="json", exclude={"elapsed_ms"}) for r in trace.receipts],
        plans=[e.guidance.model_dump(mode="json") for e in trace.events if e.guidance],
        accepted=trace.accepted.model_dump(mode="json"),
    )


def reverse_motion(case):
    def change(r):
        if r.source != "motion":
            return r
        state = "moving" if r.state == "still" else "still"
        values = tuple(
            (k, ("1000" if state == "moving" else "0") if k.startswith("travel_um") else v)
            for k, v in r.details
        )
        return Reading("motion", state, digest("injected_motion", r.origin_sha256), values)

    return replace(case, readings=tuple(change(r) for r in case.readings))


def play(case, hidden, strategy, cache):
    absent = set(hidden)
    rounds = []
    while True:
        view = subset(case, absent)
        if strategy == "planner":
            key = tuple(sorted(absent))
            if key not in cache:
                cache[key] = investigate(view, StopPlanner())[1]
            result = cache[key]
            verdict, requested = result.decision, result.required
        else:
            verdict, requested = rule(view, cross_check=strategy == "cross_rule")
            if strategy == "serial":
                requested = requested[:1]
            elif strategy == "all" and requested:
                requested = tuple(sorted(absent))
        if not requested:
            return dict(rounds=rounds, decision=verdict)
        if not set(requested) <= absent:
            raise ValueError("Repeated or unrelated capture request")
        rounds.append(requested)
        absent.difference_update(requested)


def evaluate(entries):
    cases, masks = [], []
    policies = ("serial", "all", "rule", "cross_rule", "planner")
    for i, (case, provenance, name, arm) in enumerate(entries):
        full = inspect(case)
        downstream = subset(case, {INPUT})
        limited = inspect(downstream)
        reversed_motion = reverse_motion(case)
        conflict = inspect(reversed_motion)
        partial = {}
        for missing in SOURCES:
            view = subset(reversed_motion, {missing})
            trace, decision = investigate(view, StopPlanner())
            fixed, needs = rule(view)
            partial[missing] = dict(
                planner=decision.decision,
                rule=fixed,
                rule_needs=needs,
                cross_rule=rule(view, cross_check=True)[0],
                conflicts=decision.conflicts,
                required=decision.required,
                calls=[r.tool for r in trace.receipts],
                expected="collect_evidence" if missing == "motion" else "review_conflict",
            )
        signature = digest(sorted((r.source, r.state, r.details) for r in downstream.readings))
        cache = {}
        for hidden in combinations(SOURCES, 2):
            comparisons = {key: play(case, hidden, key, cache) for key in policies}
            masks.append(dict(trial=i, hidden=hidden, policies=comparisons))
        expected = EXPECTED[arm]
        needs_input = expected in ("stamp_changed", "already_old")
        cases.append(
            dict(
                trial=i,
                case=name,
                arm=arm,
                expected=expected,
                sources=provenance,
                projected_sha256=signature,
                full=full,
                without_input=limited,
                expected_without_input="collect_evidence" if needs_input else expected,
                injected_conflict=conflict,
                partial_conflicts=partial,
            )
        )
    if not cases:
        raise ValueError("No verified trials")
    aliases = [
        [a["trial"], b["trial"]]
        for a, b in combinations(cases, 2)
        if a["projected_sha256"] == b["projected_sha256"] and a["expected"] != b["expected"]
    ]
    scores = {}
    for strategy in policies:
        rounds = items = extra = errors = 0
        for challenge in masks:
            expected = cases[challenge["trial"]]["expected"]
            outcome = challenge["policies"][strategy]
            rounds += len(outcome["rounds"])
            requested = [k for batch in outcome["rounds"] for k in batch]
            items += len(requested)
            extra += int(INPUT in requested and expected not in ("stamp_changed", "already_old"))
            errors += outcome["decision"] != expected
        scores[strategy] = dict(rounds=rounds, items=items, unnecessary=extra, errors=errors)
    checks = {}
    for strategy, field in (
        ("planner", "decision"),
        ("rule", "rule"),
        ("cross_rule", "cross_rule"),
    ):
        checks[strategy] = dict(
            complete_matches=sum(r["full"][field] == r["expected"] for r in cases),
            withheld_matches=sum(
                r["without_input"][field] == r["expected_without_input"] for r in cases
            ),
            conflicts_held=sum(r["injected_conflict"][field] == "review_conflict" for r in cases),
            partial_conflicts_found=sum(
                p[strategy] == "review_conflict"
                for r in cases
                for p in r["partial_conflicts"].values()
                if p["expected"] == "review_conflict"
            ),
            hidden_motion_held=sum(
                r["partial_conflicts"]["motion"][strategy] == "collect_evidence" for r in cases
            ),
            partial_unsupported_claims=sum(
                p[strategy] not in ("review_conflict", "collect_evidence")
                for r in cases
                for p in r["partial_conflicts"].values()
            ),
        )
    return dict(
        schema_version="stop-comparison/v1",
        scope="verified_simulation_and_derived_challenges",
        admission_eligible=False,
        model=StopPlanner.model_id,
        limits=LIMITS.model_dump(),
        cases=cases,
        indistinguishable_pairs=aliases,
        checks=checks,
        masks=masks,
        scores=scores,
    )
