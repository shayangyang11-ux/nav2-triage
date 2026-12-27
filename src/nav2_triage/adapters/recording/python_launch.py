"""Recognize literal LaunchDescription/Node calls with AST inspection only."""

import ast
import re
from decimal import Decimal
from typing import NoReturn

from nav2_triage.application.launch_trace import Layer
from nav2_triage.application.ports import InputError, LocatedParameters

_IMPORTS = {
    "LaunchDescription": "launch",
    "Node": "launch_ros.actions",
    "get_package_share_directory": "ament_index_python.packages",
}


def _reject(node: ast.stmt | ast.expr | ast.keyword) -> NoReturn:
    raise InputError(
        "unsupported_launch", f"Unsupported Python launch expression at line {node.lineno}"
    )


def _string(expr: ast.expr) -> str:
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str) and "$" not in expr.value:
        return expr.value
    _reject(expr)


def _dictionary(expr: ast.Dict) -> LocatedParameters:
    values = LocatedParameters()

    def walk(item: ast.Dict, prefix: str) -> None:
        seen: set[str] = set()
        for key, value in zip(item.keys, item.values, strict=True):
            if key is None:
                _reject(item)
            name = prefix + _string(key)
            if name in seen:
                _reject(key)
            seen.add(name)
            if isinstance(value, ast.Dict):
                walk(value, name + ".")
                continue
            if name in values or not isinstance(value, ast.Constant):
                _reject(value)
            v = value.value
            if isinstance(v, bool):
                values[name] = v
            elif isinstance(v, (int, float)) and re.fullmatch(r"\d{1,10}(?:\.\d{1,9})?", str(v)):
                values[name] = Decimal(str(v))
            elif (
                isinstance(v, str)
                and re.fullmatch(r"/?[A-Za-z_][A-Za-z0-9_./-]*", v)
                and v.lower() not in {"yes", "no", "on", "off", "true", "false", "null"}
            ):
                values[name] = v
            else:
                _reject(value)
            values.lines[name] = value.lineno

    walk(expr, "")
    return values


def _file(expr: ast.expr, imports: set[str]) -> str:
    if (
        not isinstance(expr, ast.Call)
        or expr.keywords
        or len(expr.args) < 2
        or ast.unparse(expr.func) != "os.path.join"
        or "os" not in imports
    ):
        _reject(expr)
    root, *names = expr.args
    if not isinstance(root, ast.Call) or root.keywords or len(root.args) != 1:
        _reject(root)
    if (
        ast.unparse(root.func) == "get_package_share_directory"
        and "get_package_share_directory" in imports
    ):
        prefix = "$(find-pkg-share " + _string(root.args[0]) + ")"
    elif ast.unparse(root) == "os.path.dirname(__file__)":
        prefix = "$(dirname)"
    else:
        _reject(root)
    parts = [_string(n) for n in names]
    if any(n.startswith("/") or not n for n in parts):
        _reject(expr)
    return "/".join([prefix, *parts])


def python_nodes(text: str) -> list[tuple[int, dict[str, str], list[Layer]]]:
    module = ast.parse(text)
    if sum(1 for _ in ast.walk(module)) > 4096:
        raise InputError("launch_budget", "Python launch exceeds the static analysis budget")
    imports: set[str] = set()
    function = None
    for stmt in module.body:
        if isinstance(stmt, ast.ImportFrom) and not stmt.level:
            for item in stmt.names:
                if item.asname or item.name not in _IMPORTS or _IMPORTS[item.name] != stmt.module:
                    _reject(stmt)
                imports.add(item.name)
        elif (
            isinstance(stmt, ast.Import)
            and len(stmt.names) == 1
            and stmt.names[0].name == "os"
            and not stmt.names[0].asname
        ):
            imports.add("os")
        elif (
            isinstance(stmt, ast.FunctionDef)
            and function is None
            and stmt.name == "generate_launch_description"
        ):
            function = stmt
        elif not (
            isinstance(stmt, ast.Expr)
            and isinstance(stmt.value, ast.Constant)
            and isinstance(stmt.value.value, str)
        ):
            _reject(stmt)
    if function is None or not {"Node", "LaunchDescription"} <= imports:
        raise InputError(
            "unsupported_launch", "Expected standard launch imports and generate_launch_description"
        )
    if (
        function.decorator_list
        or function.returns
        or ast.unparse(function.args)
        or function.type_params
    ):
        _reject(function)
    assignments: dict[str, ast.expr] = {}
    for statement in function.body[:-1]:
        if not (
            isinstance(statement, ast.Assign)
            and len(statement.targets) == 1
            and isinstance(statement.targets[0], ast.Name)
        ):
            _reject(statement)
        key = statement.targets[0].id
        if key in assignments or key in imports or key == "__file__":
            _reject(statement)
        assignments[key] = statement.value
    used: set[str] = set()

    def resolve(expr: ast.expr) -> ast.expr:
        if isinstance(expr, ast.Name):
            if expr.id not in assignments or assignments[expr.id].lineno >= expr.lineno:
                _reject(expr)
            used.add(expr.id)
            return assignments[expr.id]
        return expr

    last = function.body[-1]
    if not isinstance(last, ast.Return) or not last.value:
        _reject(last)
    description = resolve(last.value)
    if (
        not isinstance(description, ast.Call)
        or ast.unparse(description.func) != "LaunchDescription"
        or len(description.args) != 1
        or description.keywords
    ):
        _reject(description)
    actions = resolve(description.args[0])
    if not isinstance(actions, ast.List) or len(actions.elts) > 64:
        _reject(actions)
    nodes: list[tuple[int, dict[str, str], list[Layer]]] = []
    for action in actions.elts:
        call = resolve(action)
        if not isinstance(call, ast.Call) or call.args or ast.unparse(call.func) != "Node":
            _reject(call)
        attrs: dict[str, str] = {}
        layers: list[Layer] = []
        seen: set[str] = set()
        for kw in call.keywords:
            if not kw.arg or kw.arg in seen:
                _reject(kw)
            seen.add(kw.arg)
            value = resolve(kw.value)
            if kw.arg == "parameters":
                if not isinstance(value, ast.List) or len(value.elts) > 32:
                    _reject(value)
                for param in value.elts:
                    element = resolve(param)
                    content = (
                        _dictionary(element)
                        if isinstance(element, ast.Dict)
                        else _file(element, imports)
                    )
                    layers.append(Layer(element.lineno, content))
            elif kw.arg in ("package", "executable", "namespace", "name", "output"):
                attrs[{"package": "pkg", "executable": "exec"}.get(kw.arg, kw.arg)] = _string(value)
            else:
                _reject(kw)
        nodes.append((call.lineno, attrs, layers))
    for name, expression in assignments.items():
        if name not in used:
            _reject(expression)
    return nodes
