"""Source cues for ordering probes, and paired observations that can refute those cues."""

import ast
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Literal


@dataclass(frozen=True)
class Cue:
    writes: tuple[int, ...]
    conditional: tuple[int, ...]
    changed: tuple[int, ...]

    @property
    def priority(self) -> str:
        # A conditional rewrite can hide delayed frames. Absence of a cue never waives a check.
        return "recovery" if self.writes and not self.conditional else "old_frames"


def inspect_change(before: bytes, after: bytes) -> Cue:
    if max(len(before), len(after)) > 65536:
        raise ValueError("Source budget exceeded")
    left, right = (s.decode("utf-8-sig").splitlines() for s in (before, after))
    if max(len(left), len(right)) > 1200:
        raise ValueError("Too many source lines")
    changed = {
        line
        for op, _, _, start, end in SequenceMatcher(None, left, right).get_opcodes()
        if op != "equal"
        for line in range(start + 1, end + 1)
    }
    tree = ast.parse(after.decode("utf-8-sig"))
    if sum(1 for _ in ast.walk(tree)) > 4096:
        raise ValueError("AST budget exceeded")
    funcs = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "forward" and len(node.args.args) == 2
    ]
    if len(funcs) != 1:
        return Cue((), (), tuple(sorted(changed)))
    fn = funcs[0]
    msg = fn.args.args[1].arg
    aliases: set[str] = set()
    writes: set[int] = set()
    conditional: set[int] = set()

    def stamp(node: ast.expr) -> bool:
        return (isinstance(node, ast.Name) and node.id in aliases) or (
            isinstance(node, ast.Attribute)
            and node.attr == "stamp"
            and isinstance(node.value, ast.Attribute)
            and node.value.attr == "header"
            and isinstance(node.value.value, ast.Name)
            and node.value.value.id == msg
        )

    def walk(statements: list[ast.stmt], guarded: bool) -> None:
        for stmt in statements:
            if isinstance(stmt, ast.If):
                walk(stmt.body, True)
                walk(stmt.orelse, True)
            if not isinstance(stmt, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
                continue
            targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
            for target in targets:
                if isinstance(target, ast.Name):
                    if stmt.value and stamp(stmt.value):
                        aliases.add(target.id)
                    else:
                        aliases.discard(target.id)
                for attr in ast.walk(target):
                    if not isinstance(attr, ast.Attribute) or not isinstance(attr.ctx, ast.Store):
                        continue
                    if not (stamp(attr) or (attr.attr in ("sec", "nanosec") and stamp(attr.value))):
                        continue
                    if changed.intersection(
                        range(stmt.lineno, (stmt.end_lineno or stmt.lineno) + 1)
                    ):
                        writes.add(stmt.lineno)
                        if guarded:
                            conditional.add(stmt.lineno)

    walk(fn.body, False)
    return Cue(tuple(sorted(writes)), tuple(sorted(conditional)), tuple(sorted(changed)))


@dataclass(frozen=True)
class Pair:
    scenario: str
    limit_ns: int
    arrival_ns: int
    ticks: tuple[int, int]
    input_stamp: int
    published_stamp: int
    stopped: tuple[bool, bool]
    recording_sha256: str
    reference_sha256: str

    def __post_init__(self) -> None:
        if not (
            0 < self.input_stamp <= self.arrival_ns <= self.ticks[0] < self.ticks[1]
            and 0 < self.published_stamp <= self.arrival_ns
            and self.limit_ns > 0
            and self.ticks[1] - self.ticks[0] in (10_000_000, 20_000_000)
        ):
            raise ValueError("Unaligned stamp probe")

    def stale(self, stamp: int) -> tuple[bool, bool]:
        return (self.ticks[0] - stamp > self.limit_ns, self.ticks[1] - stamp > self.limit_ns)

    @property
    def effect(self) -> Literal["preserved", "false_stop", "missed_stop", "inconclusive"]:
        if self.stale(self.published_stamp) != self.stopped:
            return "inconclusive"
        if self.input_stamp == self.published_stamp:
            return "preserved"
        previous = self.stale(self.input_stamp)
        if all(previous) and not any(self.stopped):
            return "missed_stop"
        if not any(previous) and all(self.stopped):
            return "false_stop"
        return "inconclusive"


def classify(pairs: tuple[Pair, ...]) -> str:
    effects = {p.effect for p in pairs}
    if len(pairs) != 2 or len({p.scenario for p in pairs}) != 2 or len(effects) != 1:
        return "inconclusive"
    return pairs[0].effect
