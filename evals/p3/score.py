"""Run frozen tests on real event windows. Never copy the reference classifier's verdict."""

from collections import Counter
from dataclasses import asdict

from nav2_triage.application.stop_inquiry import digest
from scripts.costmap_bench.evaluate import DELTA, INITIAL, RESIZE, evaluate, same, samples
from scripts.costmap_bench.protocol import ARMS, REPEATS

from .program import CHANNELS, compile_plan

PHASES = {"initial": INITIAL, "delta": DELTA, "resize": RESIZE}


def load_windows(folder):
    review, trials = evaluate(folder)
    if not review["passed"]:
        raise ValueError("Reference behavior changed; recalibrate the fixture before scoring")
    windows = {}
    for row in trials:
        observation = samples(row.get("events"), row["mode"] == "late")
        if observation is None or "error" in row or row["rmw"] != "rmw_fastrtps_cpp":
            raise ValueError("Inconclusive observation; no comparison possible")
        windows[row["arm"], row["repeat"], row["mode"]] = dict(
            zip(PHASES, observation, strict=True)
        )
    return review["capture"], windows


def execute(checks, window):
    failures = []
    for check in checks:
        received = [msg for msg in window[check.phase] if msg[0] == check.channel]
        expected = [msg for msg in PHASES[check.phase] if msg[0] == check.channel]
        ok = same(received, expected) and len(expected) == 1 if check.present else not received
        if not ok:
            failures.append(asdict(check))
    return failures


def audit(programs):
    """Explain potential gaps from the submitted instructions only. No repair or credit."""
    notes = []
    if len({p.mode for p in programs}) < 2:
        notes.append("single_order")
    if any(
        c.present and c.phase == "initial" and c.channel.endswith("_update")
        for p in programs
        for c in p.checks
    ):
        notes.append("update_before_edit")
    if not any(c.phase == "delta" for p in programs for c in p.checks):
        notes.append("no_edit_checks")
    return notes


def grade(runs, windows):
    if not runs:
        return dict(passed=False, reason="no_valid_program")
    programs = compile_plan(runs)
    failed = set()
    summaries = {}
    coverage = set()
    for arm in ARMS:
        counts = Counter()
        for repeat in range(REPEATS):
            for program in programs:
                mode = program.mode
                failures = execute(program.checks, windows[arm, repeat, mode])
                if failures:
                    failed.add((arm, repeat, mode))
                for f in failures:
                    counts[(mode, f["phase"], f["channel"], f["present"])] += 1
        summaries[arm] = [
            dict(mode=m, phase=p, channel=c, present=s, count=n)
            for (m, p, c, s), n in sorted(counts.items())
        ]
    for program in programs:
        for check in program.checks:
            if check.present and any(m[0] == check.channel for m in PHASES[check.phase]):
                coverage.add((program.mode, check.phase, check.channel))

    def fails(arm, repeat, mode):
        return (arm, repeat, mode) in failed

    def rejected(arm):
        return all(any(fails(arm, i, p.mode) for p in programs) for i in range(REPEATS))

    def controlled(i):
        return (
            all(
                ("early", "initial", c) in coverage and ("late", "initial", c) in coverage
                for c in CHANNELS[:2]
            )
            and not fails("before", i, "early")
            and fails("before", i, "late")
        )

    fixed = not any(fails("after", i, p.mode) for i in range(REPEATS) for p in programs)
    criteria = dict(
        detects_original=fixed and rejected("before"),
        accepts_fix=fixed,
        rejects_partial=fixed and rejected("grid_only"),
        rejects_full=fixed and rejected("full_only"),
        isolates_order=fixed and all(controlled(i) for i in range(REPEATS)),
        checks_incremental=fixed and all(("late", "delta", c) in coverage for c in CHANNELS[2:]),
    )
    return dict(
        passed=all(criteria.values()),
        audit=audit(programs),
        criteria=criteria,
        covers_recovery=all(("late", "resize", c) in coverage for c in CHANNELS[:2]),
        assertions=sum(len(p.checks) for p in programs),
        failures=summaries,
        rejected_repeats={
            arm: sum(any(fails(arm, i, p.mode) for p in programs) for i in range(REPEATS))
            for arm in ARMS
        },
    )


def compare(frozen, folder):
    capture, windows = load_windows(folder)
    return dict(
        schema="k7-comparison/1",
        design_sha256=digest(frozen),
        capture=capture,
        policies={name: grade(row["runs"], windows) for name, row in frozen.items()},
    )
