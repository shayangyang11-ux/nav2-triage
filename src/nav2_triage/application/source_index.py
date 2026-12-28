"""Bounded, non-executing index of selected rclpy declarations in one Git tree."""

import ast
import re
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, model_validator

from nav2_triage.application.ports import InputError
from nav2_triage.application.project_diff import (
    Commit,
    ProjectReader,
    Revision,
    validate_project_path,
)
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.evidence import Digest

type Finding = Literal[
    "no_publisher",
    "ambiguous_publisher",
    "unresolved_declaration",
    "unresolved_flow",
    "member_stamp",
]


class SourceFile(Contract):
    path: str
    sha256: Digest


class StampSite(Contract):
    file: SourceFile
    node: str
    topic: str
    message_type: Literal["sensor_msgs/msg/LaserScan"] = "sensor_msgs/msg/LaserScan"
    symbol: str
    member: str
    publisher_line: int = Field(ge=1)
    stamp_line: int = Field(ge=1)
    publish_line: int = Field(ge=1)
    line_sha256: Digest


class SourceIndex(Contract):
    commit: Commit
    files: tuple[SourceFile, ...] = Field(min_length=1, max_length=8)
    topic: str
    matching_publishers: int = Field(ge=0)
    unresolved_declarations: int = Field(ge=0)
    site: StampSite | None

    @property
    def finding(self) -> Finding:
        if self.unresolved_declarations:
            return "unresolved_declaration"
        if not self.matching_publishers:
            return "no_publisher"
        if self.matching_publishers > 1:
            return "ambiguous_publisher"
        return "member_stamp" if self.site else "unresolved_flow"

    @model_validator(mode="after")
    def check_selection(self) -> Self:
        paths = [f.path for f in self.files]
        if sorted(set(paths)) != paths:
            raise ValueError("Expected unique ordered sources")
        try:
            for path in paths:
                validate_project_path(path, {".py"})
        except InputError as exc:
            raise ValueError("Invalid source selection") from exc
        if self.site and (
            self.finding != "member_stamp"
            or self.site.file not in self.files
            or self.site.topic != self.topic
            or self.site.stamp_line >= self.site.publish_line
        ):
            raise ValueError("Ambiguous or unbound source site")
        return self


def _literal(expr: ast.expr | None) -> str | None:
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        return expr.value
    return None


def _member(expr: ast.expr, name: str) -> str | None:
    if (
        isinstance(expr, ast.Attribute)
        and isinstance(expr.value, ast.Name)
        and expr.value.id == name
    ):
        return expr.attr
    return None


def _identity(init: ast.FunctionDef) -> tuple[str, str] | None:
    calls = [
        s.value
        for s in init.body
        if isinstance(s, ast.Expr)
        and isinstance(s.value, ast.Call)
        and isinstance(s.value.func, ast.Attribute)
        and s.value.func.attr == "__init__"
        and isinstance(s.value.func.value, ast.Call)
        and isinstance(s.value.func.value.func, ast.Name)
        and s.value.func.value.func.id == "super"
    ]
    if len(calls) != 1 or len(calls[0].args) != 1:
        return None
    name = _literal(calls[0].args[0])
    ns = ""
    for kw in calls[0].keywords:
        if kw.arg == "namespace":
            value = _literal(kw.value)
            if not value or not re.fullmatch(
                r"/(?:[a-zA-Z_]\w*(?:/[a-zA-Z_]\w*)*)?", value, re.ASCII
            ):
                return None
            ns = value.rstrip("/")
        elif kw.arg in (None, "cli_args", "node_name"):
            return None
    if not name or not re.fullmatch(r"[a-zA-Z_]\w*", name, re.ASCII):
        return None
    return f"{ns}/{name}", ns


@dataclass(frozen=True)
class _Publisher:
    owner: ast.ClassDef
    declaration: ast.Assign
    handle: str
    node: str
    topic: str


def _shadowed(tree: ast.Module) -> bool:
    names = {"Node", "LaserScan", "super"}
    for item in ast.walk(tree):
        if (
            isinstance(item, ast.Name)
            and isinstance(item.ctx, (ast.Store, ast.Del))
            and item.id in names
        ):
            return True
        if (
            isinstance(item, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and item.name in names
        ):
            return True
        if isinstance(item, ast.arg) and item.arg in names:
            return True
        if isinstance(item, (ast.Import, ast.ImportFrom)):
            for alias in item.names:
                if alias.name == "*":
                    return True
                if (alias.asname or alias.name.split(".")[0]) not in names:
                    continue
                if (
                    not isinstance(item, ast.ImportFrom)
                    or item.level
                    or alias.asname
                    or (item.module, alias.name)
                    not in {("rclpy.node", "Node"), ("sensor_msgs.msg", "LaserScan")}
                ):
                    return True
    return False


def _publisher(
    tree: ast.Module, call: ast.Call, parents: dict[ast.AST, ast.AST]
) -> _Publisher | None:
    stmt = parents.get(call)
    if not isinstance(stmt, ast.Assign) or len(stmt.targets) != 1:
        return None
    init = parents.get(stmt)
    if not isinstance(init, ast.FunctionDef) or init.name != "__init__":
        return None
    owner = parents.get(init)
    if not isinstance(owner, ast.ClassDef) or owner not in tree.body or len(owner.bases) != 1:
        return None
    imports = {
        (s.module, alias.name)
        for s in tree.body
        if isinstance(s, ast.ImportFrom) and not s.level and s.lineno < owner.lineno
        for alias in s.names
        if alias.asname is None
    }
    if not {("rclpy.node", "Node"), ("sensor_msgs.msg", "LaserScan")} <= imports:
        return None
    base = owner.bases[0]
    handle = _member(stmt.targets[0], "self")
    identity = _identity(init)
    if (
        not isinstance(base, ast.Name)
        or base.id != "Node"
        or owner.decorator_list
        or init.decorator_list
        or not init.args.args
        or init.args.args[0].arg != "self"
        or any(isinstance(s, ast.FunctionDef) and s.name == "create_publisher" for s in owner.body)
        or not identity
        or not handle
        or _member(call.func, "self") != "create_publisher"
        or len(call.args) < 2
        or not isinstance(call.args[0], ast.Name)
        or call.args[0].id != "LaserScan"
    ):
        return None
    topic = _literal(call.args[1])
    if not topic or not re.fullmatch(r"/?[A-Za-z_]\w*(?:/[A-Za-z_]\w*)*", topic, re.ASCII):
        return None
    node, ns = identity
    return _Publisher(
        owner, stmt, handle, node, topic if topic.startswith("/") else f"{ns}/{topic}"
    )


def selected_publisher(tree: ast.Module, topic: str) -> tuple[ast.ClassDef, str, int, str] | None:
    """Require an unambiguous publisher within a caller-selected entry module."""
    if _shadowed(tree):
        return None
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    matches: list[_Publisher] = []
    for call in parents:
        if not (
            isinstance(call, ast.Call)
            and isinstance(call.func, ast.Attribute)
            and call.func.attr == "create_publisher"
        ):
            continue
        pub = _publisher(tree, call, parents)
        if pub is None:
            return None
        if pub.topic == topic:
            matches.append(pub)
    if len(matches) != 1:
        return None
    pub = matches[0]
    return pub.owner, pub.handle, pub.declaration.lineno, pub.node


def _site(pub: _Publisher, file: SourceFile, data: bytes) -> StampSite | None:
    # Require a single direct use of this handle, with no aliases or reassignments.
    uses = [
        n
        for n in ast.walk(pub.owner)
        if isinstance(n, ast.Attribute)
        and _member(n, "self") == pub.handle
        and n is not pub.declaration.targets[0]
    ]
    if len(uses) != 1:
        return None
    for method in pub.owner.body:
        if (
            not isinstance(method, ast.FunctionDef)
            or method.decorator_list
            or not method.args.args
            or method.args.args[0].arg != "self"
            or sum(isinstance(s, ast.FunctionDef) and s.name == method.name for s in pub.owner.body)
            != 1
        ):
            continue
        for stamp, send in zip(method.body, method.body[1:], strict=False):
            if not isinstance(send, ast.Expr) or not isinstance(send.value, ast.Call):
                continue
            call = send.value
            if (
                not isinstance(call.func, ast.Attribute)
                or call.func.attr != "publish"
                or call.func.value is not uses[0]
                or len(call.args) != 1
                or call.keywords
                or not isinstance(call.args[0], ast.Name)
            ):
                continue
            msg = call.args[0].id
            if (
                msg == "self"
                or not any(a.arg == msg for a in method.args.args)
                or not isinstance(stamp, ast.Assign)
                or len(stamp.targets) != 1
                or stamp.lineno != stamp.end_lineno
                or stamp.lineno >= send.lineno
            ):
                return None
            target = stamp.targets[0]
            member = _member(stamp.value, "self")
            if (
                not member
                or not isinstance(target, ast.Attribute)
                or target.attr != "stamp"
                or _member(target.value, msg) != "header"
            ):
                return None
            for item in ast.walk(method):
                if isinstance(item, ast.stmt) and item is not stamp and item.lineno == stamp.lineno:
                    return None
                if (
                    isinstance(item, ast.Name)
                    and item.id == msg
                    and not isinstance(item.ctx, ast.Load)
                ):
                    return None
                if (
                    isinstance(item, ast.Attribute)
                    and not isinstance(item.ctx, ast.Load)
                    and item is not target
                    and (
                        _member(item, msg) == "header"
                        or (item.attr == "stamp" and _member(item.value, msg) == "header")
                    )
                ):
                    return None
            line = data.splitlines()[stamp.lineno - 1]
            return StampSite(
                file=file,
                node=pub.node,
                topic=pub.topic,
                symbol=f"{pub.owner.name}.{method.name}",
                member=member,
                publisher_line=pub.declaration.lineno,
                stamp_line=stamp.lineno,
                publish_line=send.lineno,
                line_sha256=sha256(line).hexdigest(),
            )
    return None


def build_index(
    root: Path, reader: ProjectReader, commit: str, paths: tuple[str, ...], topic: str
) -> SourceIndex:
    if not 1 <= len(paths) <= 8 or len(set(paths)) != len(paths):
        raise InputError("source_selection", "Select one to eight distinct Python source files")
    for path in paths:
        validate_project_path(path, {".py"})
    snapshot = reader.snapshot(root, commit, tuple(sorted(paths)))
    if snapshot.commit != commit or set(snapshot.files) != set(paths):
        raise InputError("source_snapshot", "All selected files must exist at the launch commit")
    return index_snapshot(snapshot, topic)


def index_snapshot(snapshot: Revision, topic: str) -> SourceIndex:
    """Index already pinned bytes, including the exact input to the patch generator."""
    if not 1 <= len(snapshot.files) <= 8:
        raise InputError("source_selection", "Expected one to eight files")
    sizes = [len(data) for data in snapshot.files.values()]
    if max(sizes) > 262144 or sum(sizes) > 524288:
        raise InputError("source_budget", "Sources exceed 256 KiB per file or 512 KiB total")
    files: list[SourceFile] = []
    hits: list[StampSite | None] = []
    unresolved = 0
    for name, data in sorted(snapshot.files.items()):
        file = SourceFile(path=name, sha256=sha256(data).hexdigest())
        files.append(file)
        try:
            tree = ast.parse(data.decode("utf-8-sig"))
        except (SyntaxError, ValueError, RecursionError, OverflowError) as exc:
            raise InputError("source_parse", "Expected valid UTF-8 Python sources") from exc
        parents = {
            child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)
        }
        calls = [
            n
            for n in parents
            if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute)
            and n.func.attr == "create_publisher"
        ]
        if len(calls) > 64 or len(parents) > 40000:
            raise InputError("source_budget", "Python source exceeds static analysis limits")
        shadowed = _shadowed(tree) if calls else False
        for call in calls:
            declared = _literal(call.args[1]) if len(call.args) > 1 else None
            if declared and declared.startswith("/") and declared != topic:
                continue
            pub = None if shadowed else _publisher(tree, call, parents)
            if not pub:
                unresolved += 1
            elif pub.topic == topic:
                hits.append(_site(pub, file, data) if not hits else None)
    return SourceIndex(
        commit=snapshot.commit,
        files=tuple(files),
        topic=topic,
        matching_publishers=len(hits),
        unresolved_declarations=unresolved,
        site=hits[0] if len(hits) == 1 and not unresolved else None,
    )
