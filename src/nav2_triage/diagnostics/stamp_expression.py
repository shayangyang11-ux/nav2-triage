"""Bounded integer hypotheses. Never compile, import or execute a proposed expression."""

import ast
import operator
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

FIELDS = ("stamp", "arrival", "prev", "first")
LIMIT = 2**63 - 1
OPS: dict[type[ast.operator], Callable[[int, int], int]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.FloorDiv: lambda a, b: a // b,
    ast.Mod: operator.mod,
}
TESTS: dict[type[ast.cmpop], Callable[[int, int], bool]] = {
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
}


def inputs(frames: Sequence[tuple[str, str]]) -> dict[str, int]:
    return dict(
        stamp=int(frames[-1][1]),
        arrival=int(frames[-1][0]),
        prev=int(frames[-2][1] if len(frames) > 1 else frames[0][1]),
        first=int(frames[0][1]),
    )


def _bounded(n: int) -> int:
    if not -LIMIT <= n <= LIMIT:
        raise ValueError("Integer outside hypothesis domain")
    return n


def _validate(n: ast.expr, depth: int = 0) -> None:
    if depth > 10:
        raise ValueError("Expression too deep")
    children: tuple[ast.expr, ...]
    if isinstance(n, ast.Constant) and type(n.value) is int:
        _bounded(n.value)
        return
    if isinstance(n, ast.Name) and n.id in FIELDS:
        return
    if isinstance(n, ast.BinOp) and type(n.op) in OPS:
        children = (n.left, n.right)
    elif isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.USub):
        children = (n.operand,)
    elif (
        isinstance(n, ast.Call)
        and isinstance(n.func, ast.Name)
        and n.func.id in ("min", "max")
        and len(n.args) == 2
        and not n.keywords
    ):
        children = tuple(n.args)
    elif (
        isinstance(n, ast.IfExp)
        and isinstance(n.test, ast.Compare)
        and len(n.test.ops) == 1
        and type(n.test.ops[0]) in TESTS
    ):
        children = (n.test.left, n.test.comparators[0], n.body, n.orelse)
    else:
        raise ValueError("Unsupported expression")
    for child in children:
        _validate(child, depth + 1)


def _value(n: ast.expr, env: Mapping[str, int]) -> int:
    def read(node: ast.expr) -> int:
        return _bounded(_value(node, env))

    if isinstance(n, ast.Name):
        return env[n.id]
    if isinstance(n, ast.Constant) and type(n.value) is int:
        return n.value
    if isinstance(n, ast.UnaryOp):
        return -read(n.operand)
    if isinstance(n, ast.BinOp):
        lhs, rhs = read(n.left), read(n.right)
        if isinstance(n.op, (ast.FloorDiv, ast.Mod)) and rhs <= 0:
            raise ValueError("Divisor must be positive")
        return OPS[type(n.op)](lhs, rhs)
    if isinstance(n, ast.Call) and isinstance(n.func, ast.Name):
        a, b = read(n.args[0]), read(n.args[1])
        return min(a, b) if n.func.id == "min" else max(a, b)
    if isinstance(n, ast.IfExp) and isinstance(n.test, ast.Compare):
        ok = TESTS[type(n.test.ops[0])](read(n.test.left), read(n.test.comparators[0]))
        return read(n.body if ok else n.orelse)
    raise ValueError("Unsupported expression")


@dataclass(frozen=True)
class Expression:
    root: ast.expr

    @classmethod
    def parse(cls, text: str) -> "Expression":
        if len(text) > 320 or not re.fullmatch(r"[a-zA-Z0-9_ +*/%(),<>=!-]+", text):
            raise ValueError("Invalid expression alphabet")
        try:
            root = ast.parse(text.strip(), mode="eval").body
        except (SyntaxError, RecursionError, OverflowError) as exc:
            raise ValueError("Malformed expression") from exc
        if sum(1 for _ in ast.walk(root)) > 72:
            raise ValueError("Expression too large")
        _validate(root)
        return cls(root)

    def predict(self, frames: Sequence[tuple[str, str]]) -> int:
        env = inputs(frames)
        value = _bounded(_value(self.root, env))
        if not 0 <= value <= env["arrival"]:
            raise ValueError("Unsupported timestamp")
        return value
