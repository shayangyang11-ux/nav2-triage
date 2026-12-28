"""Trace a narrow rclpy timestamp assignment through explicitly selected Git modules."""

import ast
import keyword
import re
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from nav2_triage.application.ports import InputError
from nav2_triage.application.project_diff import ProjectReader, validate_project_path
from nav2_triage.application.source_index import selected_publisher
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.evidence import Digest


class Hop(Contract):
    module: str
    file: str
    sha256: Digest | None
    input_topic: str | None = None
    symbol: str
    line: int | None = None
    publish_line: int | None = None
    subscription_line: int | None = None
    import_line: int | None = None
    next_module: str | None = None
    next_symbol: str | None = None
    finding: str


@dataclass(frozen=True)
class Step:
    symbol: str
    line: int
    result: str
    call: str | None = None
    publish_line: int | None = None
    input_topic: str | None = None
    subscription_line: int | None = None


def _simple(fn: ast.FunctionDef, count: int) -> bool:
    args = fn.args
    return not (
        fn.decorator_list
        or args.posonlyargs
        or args.vararg
        or args.kwarg
        or args.kwonlyargs
        or args.defaults
        or len(args.args) != count
        or len({a.arg for a in args.args}) != count
    )


def _callee(expr: ast.expr, msg: str, cache: str) -> str | None:
    if (
        isinstance(expr, ast.Call)
        and isinstance(expr.func, ast.Name)
        and not expr.keywords
        and len(expr.args) == 2
        and [ast.unparse(a) for a in expr.args] == [msg, cache]
    ):
        return expr.func.id
    return None


def _entry(tree: ast.Module, topic: str) -> Step | None:
    selected = selected_publisher(tree, topic)
    if not selected:
        return None
    owner, handle, declaration, node = selected
    methods = [m for m in owner.body if isinstance(m, ast.FunctionDef)]
    if len(set(m.name for m in methods)) != len(methods):
        return None
    init = next(m for m in methods if m.name == "__init__")
    callbacks = [
        s
        for s in ast.walk(init)
        if isinstance(s, ast.Call)
        and ast.unparse(s.func) == "self.create_subscription"
        and len(s.args) >= 3
        and ast.unparse(s.args[0]) == "LaserScan"
    ]
    uses = [
        n
        for n in ast.walk(owner)
        if isinstance(n, ast.Attribute) and ast.unparse(n) == f"self.{handle}"
    ]
    if len(uses) != 2 or not any(n.lineno == declaration for n in uses):
        return None
    for fn in methods:
        bindings = [s for s in callbacks if ast.unparse(s.args[2]) == f"self.{fn.name}"]
        if len(bindings) != 1 or not _simple(fn, 2) or fn.args.args[0].arg != "self":
            continue
        sub = bindings[0]
        raw = sub.args[1]
        if (
            not isinstance(raw, ast.Constant)
            or not isinstance(raw.value, str)
            or not re.fullmatch(r"/?[A-Za-z_]\w*(?:/[A-Za-z_]\w*)*", raw.value, re.ASCII)
        ):
            return None
        upstream = (
            raw.value if raw.value.startswith("/") else node.rpartition("/")[0] + "/" + raw.value
        )
        msg = fn.args.args[1].arg
        if not fn.body or ast.unparse(fn.body[-1]) != f"self.{handle}.publish({msg})":
            continue
        symbol = f"{owner.name}.{fn.name}"
        send = fn.body[-1].lineno
        if len(fn.body) == 1:
            return Step(
                symbol,
                send,
                "passthrough",
                publish_line=send,
                input_topic=upstream,
                subscription_line=sub.lineno,
            )
        stmt = fn.body[0]
        if (
            len(fn.body) != 2
            or not isinstance(stmt, ast.Assign)
            or len(stmt.targets) != 1
            or ast.unparse(stmt.targets[0]) != f"{msg}.header.stamp"
        ):
            return None
        call = stmt.value
        if not isinstance(call, ast.Call) or len(call.args) != 2:
            return None
        store = call.args[1]
        if not isinstance(store, ast.Attribute) or ast.unparse(store.value) != "self":
            return None
        cache = ast.unparse(store)
        if not any(ast.unparse(s) == f"{cache} = {{}}" for s in init.body):
            return None
        if (
            sum(isinstance(n, ast.Attribute) and ast.unparse(n) == cache for n in ast.walk(owner))
            != 2
        ):
            return None
        name = _callee(call, msg, cache)
        if name and name not in (msg, "self"):
            return Step(symbol, stmt.lineno, "follow", name, send, upstream, sub.lineno)
    return None


def _helper(tree: ast.Module, symbol: str) -> Step | None:
    candidates = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == symbol]
    if len(candidates) != 1 or not _simple(candidates[0], 2):
        return None
    fn = candidates[0]
    msg, cache = (a.arg for a in fn.args.args)
    if len(fn.body) != 1 or not isinstance(fn.body[0], ast.Return) or fn.body[0].value is None:
        return None
    expr = fn.body[0].value
    if ast.unparse(expr) == f"{msg}.header.stamp":
        return Step(symbol, expr.lineno, "passthrough")
    if ast.unparse(expr) == f"{cache}.setdefault({msg}.header.frame_id, {msg}.header.stamp)":
        return Step(symbol, expr.lineno, "frame_cache")
    name = _callee(expr, msg, cache)
    if name and name not in (msg, cache):
        return Step(symbol, expr.lineno, "follow", name)
    return None


def _binding(tree: ast.Module, module: str, name: str) -> tuple[str, str, int] | None:
    matches: list[tuple[str, str, int]] = []
    for stmt in tree.body:
        if not isinstance(stmt, ast.ImportFrom) or not stmt.module:
            continue
        for alias in stmt.names:
            if (alias.asname or alias.name) == name:
                parts = module.split(".")
                if stmt.level >= len(parts):
                    return None
                prefix = parts[: -stmt.level] if stmt.level else []
                matches.append((".".join([*prefix, stmt.module]), alias.name, stmt.lineno))
    return matches[0] if len(matches) == 1 else None


def _unambiguous(tree: ast.Module) -> bool:
    names: list[str] = []
    for stmt in tree.body:
        if isinstance(stmt, (ast.Import, ast.ImportFrom)):
            names.extend(a.asname or a.name.split(".")[0] for a in stmt.names)
        elif isinstance(stmt, (ast.FunctionDef, ast.ClassDef)):
            names.append(stmt.name)
        elif (
            isinstance(stmt, ast.If)
            and stmt is tree.body[-1]
            and ast.unparse(stmt.test) == "__name__ == '__main__'"
            and not stmt.orelse
            and len(stmt.body) == 1
            and ast.unparse(stmt.body[0]) == "main()"
        ):
            continue
        elif not (
            isinstance(stmt, ast.Expr)
            and isinstance(stmt.value, ast.Constant)
            and isinstance(stmt.value.value, str)
        ):
            return False
    return "*" not in names and len(set(names)) == len(names)


def _parse(
    data: bytes, module: str, symbol: str, topic: str
) -> tuple[Step | None, tuple[str, str, int] | None]:
    try:
        tree = ast.parse(data.decode("utf-8-sig"))
        if sum(1 for _ in ast.walk(tree)) > 40000 or not _unambiguous(tree):
            return None, None
        step = _helper(tree, symbol) if symbol else _entry(tree, topic)
        return step, _binding(tree, module, step.call) if step and step.call else None
    except (SyntaxError, ValueError, OverflowError, RecursionError):
        return None, None


def project_modules(root: str, names: tuple[str, ...]) -> dict[str, str]:
    if not 1 <= len(names) <= 8 or len(set(names)) != len(names):
        raise InputError("source_selection", "Choose one to eight distinct modules")
    paths: dict[str, str] = {}
    for name in names:
        if not re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*", name, re.ASCII) or any(
            keyword.iskeyword(s) for s in name.split(".")
        ):
            raise InputError("source_selection", "Expected dotted Python module names")
        path = ("" if root == "." else root + "/") + name.replace(".", "/") + ".py"
        validate_project_path(path, {".py"})
        paths[name] = path
    return paths


def inspect_module(
    reader: ProjectReader,
    repo: Path,
    commit: str,
    paths: dict[str, str],
    topic: str,
    module: str,
    symbol: str,
    visited: tuple[str, ...],
) -> Hop:
    path = paths[module]
    validate_project_path(path, {".py"})
    snapshot = reader.snapshot(repo, commit, (path,))
    if snapshot.commit != commit or not set(snapshot.files) <= {path}:
        raise InputError("source_snapshot", "Missing or changed module at selected commit")
    if not snapshot.files:
        return Hop(module=module, file=path, sha256=None, symbol=symbol, finding="missing_module")
    data = snapshot.files[path]
    if len(data) > 262144:
        raise InputError("source_budget", "Module exceeds 256 KiB")
    step, target = _parse(data, module, symbol, topic)
    finding = step.result if step else "unsupported"
    if step and step.call:
        if not target:
            finding = "unresolved_import"
        elif target[0] in (*visited, module):
            finding = "cycle"
        elif target[0] not in paths:
            finding = "outside_selection"
        elif len(visited) >= 2:
            finding = "depth_limit"
    return Hop(
        module=module,
        file=path,
        sha256=sha256(data).hexdigest(),
        symbol=step.symbol if step else symbol,
        line=step.line if step else None,
        publish_line=step.publish_line if step else None,
        input_topic=step.input_topic if step else None,
        subscription_line=step.subscription_line if step else None,
        import_line=target[2] if target else None,
        next_module=target[0] if target else None,
        next_symbol=target[1] if target else None,
        finding=finding,
    )
