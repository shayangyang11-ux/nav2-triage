"""Also catch illegal edges that a coarse layer contract cannot distinguish."""

import ast
import sys
from graphlib import TopologicalSorter
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src" / "nav2_triage"
ALLOWED = {
    "domain": set(),
    "diagnostics": {"domain"},
    "harness": set(),
    "application": {"domain", "diagnostics", "harness"},
    "adapters": {"domain", "application", "harness"},
    "interfaces": {"application"},
    "bootstrap": {"interfaces", "adapters", "application"},
}
EXTERNAL = {
    "domain": {"pydantic"},
    "diagnostics": set(),
    "harness": {"pydantic"},
    "application": {"pydantic"},
    "adapters": {"mcap", "mcap_ros2", "zstandard", "yaml"},
    "interfaces": {"typer"},
    "bootstrap": {"uvicorn"},
}


def dependencies(owner: str, source: str, *, module: str = "") -> set[str]:
    result = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imports = [name.name for name in node.names]
        elif isinstance(node, ast.ImportFrom):
            assert not node.level, "Use absolute imports in src"
            imports = [node.module]
        else:
            continue
        for name in imports:
            root, _, path = name.partition(".")
            if root == "nav2_triage":
                layer = path.split(".")[0]
                assert layer == owner or layer in ALLOWED[owner], f"{owner} -> {name}"
                if owner == "adapters" and layer == "harness":
                    assert path == "harness.protocol", name
                result.add(path)
            else:
                if root == "sqlite3":
                    assert owner == "adapters", "SQLite access belongs in the storage adapter"
                if (
                    owner == "interfaces"
                    and module.startswith("interfaces.http.")
                    and root in {"fastapi", "starlette"}
                ):
                    continue
                assert root in sys.stdlib_module_names or root in EXTERNAL[owner], name
    return result


@pytest.mark.parametrize("owner", ["application", "diagnostics", "harness", "domain", "interfaces"])
def test_yaml_remains_an_adapter_dependency(owner):
    with pytest.raises(AssertionError):
        dependencies(owner, "import yaml")


def test_http_frameworks_stay_at_the_transport_boundary():
    for framework in ("fastapi", "starlette"):
        dependencies("interfaces", f"import {framework}", module="interfaces.http.app")
        for owner in ("application", "domain", "interfaces", "harness", "adapters"):
            with pytest.raises(AssertionError):
                dependencies(owner, f"import {framework}")


def test_import_graph():
    graph = TopologicalSorter()
    for path in SRC.rglob("*.py"):
        module = ".".join(path.relative_to(SRC).with_suffix("").parts)
        if module == "__init__":
            continue
        owner = module.split(".")[0]
        assert owner in ALLOWED
        graph.add(module, *dependencies(owner, path.read_text(encoding="utf-8"), module=module))
    graph.prepare()


@pytest.mark.parametrize(
    "forbidden",
    [
        "from nav2_triage.adapters.recording.mcap import McapReader",
        "import mcap.reader",
        "import sqlite3",
        "import typing, typer",
    ],
)
def test_domain_rejects_forbidden_import(forbidden):
    with pytest.raises(AssertionError):
        dependencies("domain", forbidden)


@pytest.mark.parametrize(
    "forbidden",
    [
        "nav2_triage.domain.incident",
        "nav2_triage.diagnostics",
        "nav2_triage.application.tools",
        "mcap",
        "openai",
    ],
)
def test_harness_remains_portable(forbidden):
    with pytest.raises(AssertionError):
        dependencies("harness", f"import {forbidden}")
