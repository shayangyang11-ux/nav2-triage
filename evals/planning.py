"""Score decisions against independent expectations on the same exported reports."""

import json
from pathlib import Path

# Report / preferred follow-up / capture purpose / one mandatory stream or no request.
EXPECTED = (
    ("followups/first-frame", "inspect_scan_history", "scan_delivery", "/demo/scan"),
    ("followups/stale", "inspect_scan_history", "scan_timing", "/demo/scan"),
    ("followups/tf", "inspect_tf_log", "tf_query", "/tf_static"),
    ("transforms/covered", "inspect_tf_chain", "tf_buffer", "/rosout"),
    ("transforms/future", "inspect_tf_chain", "tf_timing", "/tf"),
    ("transforms/broken", "inspect_tf_chain", "tf_connectivity", "/tf_static"),
    ("transforms/unknown", "inspect_tf_chain", "tf_context", "/rosout"),
    ("configuration/multiple", None, "source_attribution", "/demo/rear_points"),
    ("configuration/conflict", None, "deployment_snapshot", "/demo/collision_monitor_state"),
    ("configuration/protection", None, None, None),
)


def check_planning(root: Path) -> list[dict]:
    rows = []
    for name, preferred, purpose, topic in EXPECTED:
        report = json.loads((root / (name + ".json")).read_bytes())
        trace = report["investigation"]["trace"]
        requests = [e for e in trace["events"] if e["kind"] == "request" and e["attempt"] == 1]
        plan = report.get("capture_plan")
        correct = bool(requests and all(r.get("guidance") for r in requests))
        if correct:
            final = requests[-1]["guidance"]
            correct = (
                not final["options"] and final["tools_left"] == 6 - trace["metrics"]["executions"]
            )
            if preferred:
                before = requests[-2]["guidance"]
                correct = bool(
                    correct
                    and before["options"]
                    and before["options"][0]["tool"] == preferred
                    and trace["receipts"][-1]["tool"] == preferred
                    and before["tools_left"] == 1
                    and before["candidates"] != final["candidates"]
                )
        if purpose:
            correct = bool(
                correct
                and plan
                and plan["purpose"] == purpose
                and plan["run_id"] == trace["run_id"]
                and topic in {s["topic"] for s in plan["streams"]}
                and int(plan["window"]["start_ns"]) <= 1_995_000_000 < int(plan["window"]["end_ns"])
            )
        else:
            correct = correct and plan is None
        rows.append(dict(name=name, correct=correct, purpose=plan["purpose"] if plan else None))
    return rows
