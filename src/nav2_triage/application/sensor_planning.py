"""Prioritize timing evidence using only permitted tools and committed receipts."""

from nav2_triage.harness.policy import Halt
from nav2_triage.harness.protocol import Candidate, Guidance, Option, Receipt, ToolSpec

CLOCK = "scan_clocks"
PEERS = ("odom_continuity", "imu_continuity")
JOINT = "common_overlap"
FOLLOW = "scan_followup"
POLICY = "sensor_evidence_v2"


def guidance(
    offered: tuple[ToolSpec, ...],
    prior: tuple[Receipt, ...],
    tools_left: int,
    steps_left: int,
) -> Guidance:
    rows = {r.tool: r.result for r in prior if not r.cached_from}
    fresh = {t.name: t for t in offered if t.name not in rows}
    options: list[Option] = []
    candidates: list[Candidate] = []

    def suggest(tool: str, reason: str) -> None:
        if tool in fresh:
            options.append(Option(tool=tool, reason=reason, timeout_ms=fresh[tool].timeout_ms))

    def note(name: str, status: str, signal: str, *basis: str) -> None:
        refs = tuple(i for i, key in enumerate(rows, 1) if key in basis)
        candidates.append(Candidate(name=name, status=status, signal=signal, references=refs))

    if CLOCK not in rows:
        suggest(CLOCK, "compare_clocks")
    else:
        pattern = rows[CLOCK].get("pattern") or "unknown"
        states = {rows[t].get("state") for t in PEERS if t in rows}
        pending = any(t in fresh for t in PEERS)
        if pattern in ("unknown", "header_only"):
            note("source_clock", "unresolved", pattern, CLOCK)
        elif not states <= {"continuous", "shared"}:
            note("reference_coverage", "unresolved", "weak_reference", *PEERS)
        elif pending:
            for tool in PEERS:
                suggest(tool, "test_common_path" if not states else "cross_check_peer")
            for hypothesis in ("scan_path", "common_path"):
                note(hypothesis, "unresolved", pattern, CLOCK, *PEERS)
        elif states == {"continuous"}:
            note("common_path", "counterevidence", "continuous", *PEERS)
            note("scan_path", "supported", pattern, CLOCK, *PEERS)
            if pattern == "record_only":
                suggest(FOLLOW, "check_next_frames")
                if FOLLOW in rows:
                    state = rows[FOLLOW].get("state") or "unknown"
                    status = {"compressed": "supported", "not_compressed": "counterevidence"}
                    note("record_burst", status.get(state, "unresolved"), state, CLOCK, FOLLOW)
                elif FOLLOW in fresh:
                    note("record_burst", "unresolved", "not_checked", CLOCK)
        elif states == {"shared"}:
            suggest(JOINT, "check_joint_silence")
            if JOINT in fresh:
                note("common_path", "unresolved", "check_overlap", CLOCK, *PEERS)
            elif JOINT in rows and rows[JOINT].get("aligned") != "yes":
                note("common_path", "counterevidence", "disjoint", CLOCK, *PEERS, JOINT)
            else:
                note("common_path", "supported", "shared", CLOCK, *PEERS, JOINT)
        else:
            note("common_path", "unresolved", "split_paths", *PEERS)
    if options and not tools_left:
        raise Halt("tool_limit")
    if options and steps_left < 2:
        raise Halt("step_limit")
    return Guidance(
        policy=POLICY,
        tools_left=tools_left,
        steps_left=steps_left,
        candidates=tuple(candidates),
        options=tuple(options),
    )
