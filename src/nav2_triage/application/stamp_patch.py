"""One narrowly supported ROS scan transformation, checked without running project code."""

import ast
import re
from hashlib import sha256
from io import BytesIO
from tokenize import detect_encoding

from nav2_triage.application.ports import InputError
from nav2_triage.application.source_index import StampSite


def _unsupported() -> InputError:
    return InputError(
        "unsupported_stamp_flow",
        "Expected one direct LaserScan subscription with an unmodified first-frame cache",
    )


def _same(node: ast.stmt, pattern: str) -> bool:
    return ast.dump(node) == ast.dump(ast.parse(pattern).body[0])


def _cache_write(tree: ast.Module, site: StampSite) -> ast.Assign:
    """Accept only a known cache lifecycle, not every member-to-stamp assignment."""
    owners = [
        s
        for s in tree.body
        if isinstance(s, ast.ClassDef) and s.name == site.symbol.partition(".")[0]
    ]
    if len(owners) != 1:
        raise _unsupported()
    owner = owners[0]
    init = [s for s in owner.body if isinstance(s, ast.FunctionDef) and s.name == "__init__"]
    callbacks = [
        s
        for s in owner.body
        if isinstance(s, ast.FunctionDef) and f"{owner.name}.{s.name}" == site.symbol
    ]
    if len(init) != 1 or len(callbacks) != 1:
        raise _unsupported()
    callback = callbacks[0]
    if len(callback.args.args) != 2 or len(callback.body) != 3:
        raise _unsupported()
    msg = callback.args.args[1].arg
    cache = f"self.{site.member}"
    guard, overwrite, publish = callback.body
    if (
        not _same(guard, f"if {cache} is None:\n    {cache} = {msg}.header.stamp")
        or not isinstance(overwrite, ast.Assign)
        or not _same(overwrite, f"{msg}.header.stamp = {cache}")
        or overwrite.lineno != site.stamp_line
        or overwrite.end_lineno != site.stamp_line
        or publish.lineno != site.publish_line
    ):
        raise _unsupported()
    uses = [
        n
        for n in ast.walk(owner)
        if isinstance(n, ast.Attribute)
        and isinstance(n.value, ast.Name)
        and n.value.id == "self"
        and n.attr == site.member
    ]
    # None initialization, first-read guard, first-frame capture, and the suspect write.
    if len(uses) != 4 or not any(_same(s, f"{cache} = None") for s in init[0].body):
        raise _unsupported()
    subscriptions = [
        n
        for n in ast.walk(init[0])
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and n.func.attr == "create_subscription"
        and isinstance(n.func.value, ast.Name)
        and n.func.value.id == "self"
        and len(n.args) >= 3
        and isinstance(n.args[2], ast.Attribute)
        and isinstance(n.args[2].value, ast.Name)
        and n.args[2].value.id == "self"
        and n.args[2].attr == callback.name
    ]
    refs = [
        n
        for n in ast.walk(owner)
        if isinstance(n, ast.Attribute)
        and isinstance(n.value, ast.Name)
        and n.value.id == "self"
        and n.attr == callback.name
    ]
    if (
        len(subscriptions) != 1
        or len(refs) != 1
        or not any(
            isinstance(stmt, (ast.Assign, ast.Expr)) and stmt.value is subscriptions[0]
            for stmt in init[0].body
        )
    ):
        raise _unsupported()
    message_type = subscriptions[0].args[0]
    if not isinstance(message_type, ast.Name) or message_type.id != "LaserScan":
        raise _unsupported()
    return overwrite


def transform(source: bytes, site: StampSite) -> tuple[bytes, bytes]:
    """Produce a deletion-only Git diff. Reparse and compare the complete remaining AST."""
    path = site.file.path
    if not re.fullmatch(r"[A-Za-z0-9_./+-]+", path):
        raise InputError("patch_path", "Choose a portable Git patch path without quoting")
    if sha256(source).hexdigest() != site.file.sha256:
        raise InputError("patch_source", "Target blob does not match the reviewed file")
    try:
        encoding = detect_encoding(BytesIO(source).readline)[0]
        if encoding not in ("utf-8", "utf-8-sig") or b"\r" in source.replace(b"\r\n", b""):
            raise _unsupported()
        tree = ast.parse(source)
        write = _cache_write(tree, site)
        before = BytesIO(source).readlines()
        after = before.copy()
        removed = after.pop(site.stamp_line - 1).rstrip(b"\r\n")
        if (
            sha256(removed).hexdigest() != site.line_sha256
            or removed[: write.col_offset].strip()
            or removed[write.end_col_offset :].strip()
        ):
            raise _unsupported()
        candidate = b"".join(after)
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                for method in node.body:
                    if isinstance(method, ast.FunctionDef) and write in method.body:
                        method.body.remove(write)
        if ast.dump(tree) != ast.dump(ast.parse(candidate)):
            raise _unsupported()
    except (ValueError, SyntaxError, IndexError, RecursionError, LookupError) as exc:
        raise _unsupported() from exc
    # Anchor at the checked line even when the file contains identical blocks.
    start = max(1, site.stamp_line - 3)
    stop = min(len(before), site.stamp_line + 3)
    count = stop - start + 1
    parts = [
        f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n",
        f"@@ -{start},{count} +{start},{count - 1} @@\n",
    ]
    for number in range(start, stop + 1):
        line = before[number - 1].decode("utf8")
        if len(line) > 1024 or any(not c.isprintable() and c not in "\n\r\t" for c in line):
            raise InputError("patch_context", "Diff context contains unsafe or oversized lines")
        parts.append(("-" if number == site.stamp_line else " ") + line)
        if not line.endswith("\n"):
            parts.append("\n\\ No newline at end of file\n")
    return candidate, "".join(parts).encode("utf8")
