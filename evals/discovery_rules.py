"""Source-aware baseline. Expand pure return expressions without importing a repository."""

import ast
from pathlib import PurePosixPath
from typing import Literal

from pydantic import Field

from evals.discovery_cases import parse_source
from nav2_triage.diagnostics.stamp_expression import FIELDS, Expression
from nav2_triage.domain.contracts import Contract


class Proposal(Contract):
    expression: str = Field(min_length=1, max_length=320)
    file: Literal["entry", "helper"]
    line: int = Field(ge=1, le=1500)


def _function(tree, name):
    matches = [s for s in tree.body if isinstance(s, ast.FunctionDef) and s.name == name]
    if len(matches) != 1:
        raise ValueError("No unique function")
    fn = matches[0]
    args = fn.args
    if (
        fn.decorator_list
        or args.vararg
        or args.kwarg
        or args.kwonlyargs
        or args.posonlyargs
        or args.defaults
        or not isinstance(fn.body[-1], ast.Return)
        or len(fn.body) > 24
    ):
        raise ValueError("Dynamic signature or body")
    return fn


def _module(text):
    tree = parse_source(text)
    names = []
    for s in tree.body:
        if isinstance(s, ast.ImportFrom):
            names.extend(n.asname or n.name for n in s.names)
        elif isinstance(s, ast.FunctionDef):
            names.append(s.name)
        elif not (
            isinstance(s, ast.Expr)
            and isinstance(s.value, ast.Constant)
            and isinstance(s.value.value, str)
        ):
            raise ValueError("Unsupported global statement")
    if set(names) & {"min", "max", "divmod", "*"} or len(names) != len(set(names)):
        raise ValueError("Shadowed name")
    return tree


class Substitute(ast.NodeTransformer):
    def __init__(self, env):
        self.env = env

    def visit_Name(self, node):
        if node.id in self.env:
            return self.env[node.id]
        if node.id in ("min", "max"):
            return node
        raise ValueError("Unknown local")


def _expand(expr, env):
    # Parse fresh nodes for substitution. Keep expansion bounded even with repeated aliases.
    if expr is None or sum(1 for _ in ast.walk(expr)) > 72:
        raise ValueError("Oversized expression")
    node = Substitute(env).visit(expr)
    if sum(1 for _ in ast.walk(node)) > 72:
        raise ValueError("Oversized substitution")
    return Expression.parse(ast.unparse(node)).root


def _resolve(fn, values):
    params = [a.arg for a in fn.args.args]
    if len(set(params)) != len(params) or set(params) & {"max", "min", "divmod"}:
        raise ValueError("Ambiguous argument")
    env = dict(zip(params, values, strict=True))
    for stmt in fn.body[:-1]:
        if not isinstance(stmt, ast.Assign) or len(stmt.targets) != 1:
            raise ValueError("Not a straight-line function")
        target = stmt.targets[0]
        if isinstance(target, ast.Name):
            if target.id in ("max", "min", "divmod"):
                raise ValueError("Shadowed primitive")
            env[target.id] = _expand(stmt.value, env)
            continue
        call = stmt.value
        if not (
            isinstance(target, ast.Tuple)
            and len(target.elts) == 2
            and all(
                isinstance(t, ast.Name) and t.id not in ("max", "min", "divmod")
                for t in target.elts
            )
            and isinstance(call, ast.Call)
            and isinstance(call.func, ast.Name)
            and call.func.id == "divmod"
            and len(call.args) == 2
            and not call.keywords
        ):
            raise ValueError("Unsupported unpacking")
        left, right = (_expand(arg, env) for arg in call.args)
        for item, op in zip(target.elts, (ast.FloorDiv(), ast.Mod()), strict=True):
            env[item.id] = Expression.parse(ast.unparse(ast.BinOp(left, op, right))).root
    return env, fn.body[-1]


def static_proposal(files, paths):
    try:
        tree = _module(files["entry"])
        fn = _function(tree, "publish")
        if tuple(a.arg for a in fn.args.args) != FIELDS:
            return None
        env = {key: ast.Name(id=key, ctx=ast.Load()) for key in FIELDS}
        origin = "entry"
        if len(fn.body) == 1:
            stmt = fn.body[-1]
        else:
            # Only inline an imported helper on the returned path. A direct return
            # of an unchanged input can also follow an unrelated telemetry assignment.
            if (
                isinstance(fn.body[-1].value, ast.Name)
                and fn.body[-1].value.id in env
                and all(
                    isinstance(s, ast.Assign)
                    and len(s.targets) == 1
                    and isinstance(s.targets[0], ast.Name)
                    and s.targets[0].id not in env
                    for s in fn.body[:-1]
                )
            ):
                stmt = fn.body[-1]
            else:
                env, stmt = _resolve(fn, env.values())
        expr = stmt.value
        if (
            isinstance(expr, ast.Call)
            and isinstance(expr.func, ast.Name)
            and expr.func.id not in ("min", "max")
        ):
            if "helper" not in files or expr.keywords or expr.func.id in env:
                return None
            module = PurePosixPath(paths["helper"]).stem
            imports = [
                a.name
                for s in tree.body
                if isinstance(s, ast.ImportFrom) and s.level == 1 and s.module == module
                for a in s.names
                if (a.asname or a.name) == expr.func.id
            ]
            if len(imports) != 1:
                return None
            target = _function(_module(files["helper"]), imports[0])
            env, stmt = _resolve(target, [_expand(a, env) for a in expr.args])
            origin = "helper"
        formula = _expand(stmt.value, env)
        return Proposal(expression=ast.unparse(formula), file=origin, line=stmt.lineno)
    except (ValueError, RecursionError, OverflowError):
        return None
