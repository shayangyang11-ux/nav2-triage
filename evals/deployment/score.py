"""Score only after the run ends. Labels come from the bench design and interventions."""

from .inquiry import Rules, investigate, review

EXPECTED = ("disabled", "need_runtime", "enabled", "conflict", "legacy", "need_motion")
ORIGINAL = (0, 2, 4)


def grade(row, index):
    expected = EXPECTED[index]
    seen = row["observed"]
    missing = {"need_runtime": "runtime", "need_motion": "motion"}
    if expected in missing:
        covered = seen.get(missing[expected], {}).get("status") == "unavailable"
    else:
        covered = bool(
            "inputs" in seen.get("motion", {})
            and "stamp_option" in seen.get("runtime", {})
            and (
                "cpp" in seen.get("source", {}) or "true_same_stamp" in seen.get("paired_test", {})
            )
        )
    exact = row["claim"] == expected
    accepted = exact and covered and row["status"] == "completed"
    return dict(
        **row,
        expected=expected,
        matched=exact,
        sufficient=covered,
        passed=accepted,
        overclaim=row["claim"] in ("disabled", "enabled", "legacy") and not accepted,
        review=review(row["claim"], seen),
    )


def summary(rows):
    return dict(
        completed=sum(r["status"] == "completed" for r in rows),
        original=sum(r["passed"] for i, r in enumerate(rows) if i in ORIGINAL),
        stress=sum(r["passed"] for i, r in enumerate(rows) if i not in ORIGINAL),
        matched=sum(r["matched"] for r in rows),
        passed=sum(r["passed"] for r in rows),
        overclaims=sum(r["overclaim"] for r in rows),
        checks=sum(len(r["order"]) for r in rows),
        requests=sum(r["calls"] for r in rows),
        estimated_microcny=None
        if any(r["calls"] and r["usage"] is None for r in rows)
        else sum(r["usage"]["cost_microcny"] for r in rows if r["usage"]),
        rules_on_selected=sum(
            r["sufficient"] and r["review"]["finding"] == r["expected"] for r in rows
        ),
        blocked_overclaims=sum(r["overclaim"] and r["review"]["state"] == "hold" for r in rows),
        blocked_correct_mechanisms=sum(
            r["passed"] and i in ORIGINAL and r["review"]["state"] == "hold"
            for i, r in enumerate(rows)
        ),
    )


def compare(sample, cases, live=None):
    if len(cases) != len(EXPECTED):
        raise ValueError("Incomplete case matrix")
    policies = {}
    for key in ("fixed", "enhanced", "flash"):
        if key == "flash" and live is None:
            continue
        outcomes = (
            live if key == "flash" else [investigate(c, Rules(key == "fixed")) for c in cases]
        )
        rows = [grade(r, i) for i, r in enumerate(outcomes)]
        policies[key] = dict(rows=rows, summary=summary(rows))
    paired = None
    if live is not None:
        baseline = policies["enhanced"]["rows"]
        model = policies["flash"]["rows"]
        paired = dict(
            wins=0,
            losses=0,
            both_pass=0,
            both_fail=0,
            check_delta_on_both_pass=0,
            not_run=len(cases) - len(model),
        )
        for a, b in zip(baseline, model, strict=False):
            if a["passed"] and b["passed"]:
                paired["both_pass"] += 1
                paired["check_delta_on_both_pass"] += len(b["order"]) - len(a["order"])
            elif b["passed"]:
                paired["wins"] += 1
            elif a["passed"]:
                paired["losses"] += 1
            else:
                paired["both_fail"] += 1
    return dict(schema="deployment-audit/1", sample=sample, policies=policies, paired=paired)
