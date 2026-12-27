"""Resolve fixed, local source locations without importing or executing the simulation stack."""

import ast
import hashlib
import json

import yaml

from nav2_triage.application.experiments.navigation import ParameterOrigin


def runner_digest(files: dict[str, bytes]) -> str:
    hashes = {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}
    return hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()


def _locations(files: dict[str, bytes]) -> tuple[int, int] | None:
    stack = ast.parse(files["navigation_bench/stack.py"])
    worker = ast.parse(files["navigation_bench/worker.py"])
    generators = [
        kw.lineno
        for node in ast.walk(stack)
        if isinstance(node, ast.Call) and ast.unparse(node.func) == "monitor.update"
        for kw in node.keywords
        if kw.arg == "source_timeout"
    ]
    readers = [
        node.lineno
        for node in ast.walk(worker)
        if isinstance(node, ast.Call)
        and ast.unparse(node.func) == "GetParameters.Request"
        and any(
            kw.arg == "names"
            and isinstance(kw.value, ast.List)
            and any(
                isinstance(v, ast.Constant) and v.value == "source_timeout" for v in kw.value.elts
            )
            for kw in node.keywords
        )
    ]
    if len(generators) != 1 or len(readers) != 1:
        return None
    return generators[0], readers[0]


def _yaml_line(data: bytes) -> int | None:
    current = yaml.compose(data, Loader=yaml.SafeLoader)
    for key in ("collision_monitor", "ros__parameters", "source_timeout"):
        if not isinstance(current, yaml.MappingNode):
            return None
        items = [
            (k, v) for k, v in current.value if isinstance(k, yaml.ScalarNode) and k.value == key
        ]
        if len(items) != 1:
            return None
        node, current = items[0]
        if key == "source_timeout":
            return node.start_mark.line + 1
    return None


def origin(
    files: dict[str, bytes], approved: str, params: bytes, configured: float, observed: float
) -> ParameterOrigin:
    actual = runner_digest(files) if files else None
    locations = None
    if actual == approved:
        try:
            locations = _locations(files)
        except (KeyError, SyntaxError, ValueError, RecursionError):
            pass
    return ParameterOrigin(
        approved_sha256=approved,
        current_sha256=actual,
        generator_line=locations[0] if locations else None,
        reader_line=locations[1] if locations else None,
        config_line=_yaml_line(params),
        configured_s=configured,
        effective_s=observed,
    )
