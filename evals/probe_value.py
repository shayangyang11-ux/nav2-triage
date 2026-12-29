"""Compare file-order, greedy and contingent selection through the same two-tool Harness."""

from dataclasses import replace
from itertools import combinations

from evals.stamp_inquiry import Selector, action, readings, run, summary
from nav2_triage.diagnostics.stamp_hypotheses import conclusion, remaining


class FixedOrder(Selector):
    def __init__(self, table):
        super().__init__(table, False)
        self.model_id = "stamp_fixed_order_v1"

    def select(self, context):
        seen = readings(context.receipts)
        active = remaining(self.table, seen)
        choice = conclusion(active)
        if len(active) > 1 and len(seen) < 2:
            choice = next(k for k in self.table if k not in seen)
        return action(choice, context)


def _compare(panel):
    models = {
        "fixed": FixedOrder(panel.table),
        "greedy": Selector(panel.table, False),
        "lookahead": Selector(panel.table, True),
    }
    rows = {}
    for name, model in models.items():
        row = run(panel, model)
        if row["status"] != "completed":
            raise ValueError(f"Incomplete local investigation: {name}")
        rows[name] = row
    return rows


def _summarize(rows):
    result = summary(rows)
    result["fully_cited"] = sum(
        bool(r["accepted"])
        and bool(r["history"])
        and sorted(ref for c in r["accepted"]["citations"] for ref in c["evidence_ids"])
        == sorted(h["id"] for h in r["history"])
        for r in rows
    )
    return result


def evaluate(panels):
    cases = []
    masks = []
    for p in panels:
        base = _compare(p)
        cases.append(dict(label=p.label, identity=p.identity, methods=base))
        for hidden in combinations(range(len(p.probes)), 2):
            visible = [i for i in range(len(p.probes)) if i not in hidden]
            reduced = replace(
                p,
                probes=tuple(p.probes[i] for i in visible),
                controls=p.controls + tuple(p.probes[i] for i in hidden),
            )
            rows = _compare(reduced)
            masks.append(dict(label=p.label, hidden=list(hidden), visible=visible, methods=rows))

    def totals(samples):
        return {
            name: _summarize([s["methods"][name] for s in samples]) for name in cases[0]["methods"]
        }

    return dict(
        cases=cases,
        summary=totals(cases),
        masks=masks,
        mask_summary=totals(masks),
        max_probes=2,
        max_steps=3,
        model_replay=False,
    )
