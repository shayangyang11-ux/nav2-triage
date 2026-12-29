"""Standard-library checks for P2 evidence. Never import or execute archive members."""

import json
from hashlib import sha256

PATHS = {
    "at-input": "input_repeat",
    "at-smoother": "downstream_repeat",
    "one-input": "single_input",
}
MEMBERS = (
    "index.html",
    "deployment/audit.json",
    "deployment/index.html",
    "strategy/value.json",
    "strategy/index.html",
    *(f"{case}/{name}" for case in PATHS for name in ("manifest.json", "motion.mcap")),
)
EXPECTED = {
    "intake": "confirmed",
    "db3": "both_transition",
    "db3_changed": 1,
    "db3_repeated": 6,
    "source_catalogs": 4,
    "stamp_paths": PATHS,
    "unconfirmed_stops": 3,
    "same_stamp": [90, 90, 0],
    "tool_checks": {"fixed": 18, "enhanced": 15},
    "verified_masks": {"fixed": 26, "greedy": 39, "lookahead": 43},
}
SCHEMA = "p2-acceptance/v1"


def validate(receipt, build, read):
    if (
        receipt["schema"] != SCHEMA
        or receipt["build"] != build
        or receipt["scope"] != "offline_synthetic_and_snapshot"
        or type(receipt["model_requests"]) is not int
        or receipt["model_requests"] != 0
        or json.dumps(receipt["results"], sort_keys=True) != json.dumps(EXPECTED, sort_keys=True)
        or set(receipt["files"]) != set(MEMBERS)
    ):
        raise ValueError("Unexpected P2 acceptance record")
    for name in MEMBERS:
        if sha256(read(name)).hexdigest() != receipt["files"][name]:
            raise ValueError(f"P2 evidence mismatch: {name}")
    audit = json.loads(read("deployment/audit.json"))
    value = json.loads(read("strategy/value.json"))
    if (
        audit["schema"] != "deployment-audit/1"
        or set(audit["policies"]) != {"fixed", "enhanced"}
        or audit["paired"] is not None
        or value["schema_version"] != "agent-value/v1"
        or value["new_requests"] != 0
        or value["source"] is not None
        or value["field"] is not None
    ):
        raise ValueError("Unexpected P2 evidence scope")
    for name, count in EXPECTED["tool_checks"].items():
        policy = audit["policies"][name]
        rows = policy["rows"]
        if (
            len(rows) != 6
            or any(r["passed"] is not True or r["calls"] != 0 for r in rows)
            or rows[3]["claim"] != "conflict"
            or rows[3]["review"]["state"] != "hold"
            or sum(len(r["order"]) for r in rows) != count
            or policy["summary"]["passed"] != 6
        ):
            raise ValueError("Unexpected deployment comparison")
    for name, count in EXPECTED["verified_masks"].items():
        row = value["probes"]["mask_summary"][name]
        if row["verified"] != count or row["fully_cited"] != 45 or row["cases"] != 45:
            raise ValueError("Unexpected masked replay")
