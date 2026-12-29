"""Offline-only assessment. Frozen P3-C gates first, diagnostic checks separately."""

from evals.p3.design import Rules, design
from evals.p3.program import compile_plan
from evals.p3.score import execute, grade, load_windows
from nav2_triage.application.stop_inquiry import digest
from scripts.costmap_bench.evaluate import REDUNDANT
from scripts.costmap_bench.protocol import REPEATS
from scripts.costmap_bench.protocol import digest as file_digest

from .evidence import POLICIES, TRACE_SHA, identifiers, seeds
from .revise import ORDER, ROUNDS


def faults(runs, windows):
    """Which individual assertions fail on *correct* behavior? Never sent to planners."""
    invalid = set()
    for name, (mode, c) in identifiers(runs).items():
        if any(execute([c], windows["after", i, mode]) for i in range(REPEATS)):
            invalid.add(name)
    return invalid


def secondary(runs, windows):
    """Diagnostic only: two synthetic corruptions of an otherwise healthy late run."""
    programs = compile_plan(runs)
    out = {}
    for label, phase, extra in (
        ("extra_full", "delta", REDUNDANT),
        ("lost_resize", "resize", None),
    ):
        rejected = 0
        for i in range(REPEATS):
            original = windows["after", i, "late"]
            corrupted = {**original, phase: original[phase] + extra if extra else []}
            if any(execute(p.checks, corrupted) for p in programs if p.mode == "late"):
                rejected += 1
        out[label] = rejected
    return out


def assess(runs, windows):
    result = grade(runs, windows)
    if result.get("criteria", {}).get("accepts_fix"):
        result["synthetic"] = secondary(runs, windows)
    return result


def compare(histories, folder):
    if file_digest(folder / "trials.jsonl") == TRACE_SHA:
        raise ValueError("Feedback capture cannot serve as evaluation evidence")
    capture, windows = load_windows(folder)
    original = seeds()
    baseline = design(Rules())
    if baseline["status"] != "completed":
        raise ValueError("Enhanced rule unavailable")
    rules = assess(baseline["runs"], windows)
    rows = {}
    cost = 0
    for role, enabled in ORDER:
        name = role + ("_feedback" if enabled else "_retry")
        history = histories.get(name, [])
        prior = original[role]
        attempts = []
        for turn in history:
            if turn["prior"] != digest(prior):
                raise ValueError("Unbound revision")
            if turn["usage"] is not None:
                cost += turn["usage"]["cost_microcny"]
            wrong = faults(prior, windows)
            flagged = set(turn["suspect"] or [])
            result = assess(turn["runs"], windows)
            attempts.append(
                dict(
                    identified=sorted(wrong & flagged),
                    missed=sorted(wrong - flagged),
                    false_flags=sorted(flagged - wrong),
                    exact=turn["suspect"] is not None and wrong == flagged,
                    changed=turn["runs"] != prior,
                    score=result,
                )
            )
            prior = turn["runs"]
        done = len(attempts) == ROUNDS and history[-1]["status"] == "completed"
        rows[name] = dict(
            attempts=attempts, complete=done, passed=done and attempts[-1]["score"]["passed"]
        )
    paired = {}
    for role in POLICIES:
        retry, feedback = rows[role + "_retry"], rows[role + "_feedback"]
        if retry["complete"] and feedback["complete"]:
            paired[role] = int(feedback["passed"]) - int(retry["passed"])
        else:
            paired[role] = None
    return dict(
        schema="k7-revision-review/1",
        capture=capture,
        feedback_source=TRACE_SHA,
        history=digest(histories),
        rules=rules,
        original={k: assess(v, windows) for k, v in original.items()},
        policies=rows,
        feedback_minus_retry=paired,
        cost_microcny=cost,
        calls=sum(len(items) for items in histories.values()),
    )
