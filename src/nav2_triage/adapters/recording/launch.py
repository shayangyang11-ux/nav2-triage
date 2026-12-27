"""A closed, non-executing subset of ROS 2 XML and Python launch descriptions."""

import posixpath
import re
from dataclasses import dataclass
from decimal import Decimal
from typing import NoReturn
from xml.parsers import expat

from nav2_triage.adapters.recording.python_launch import python_nodes
from nav2_triage.application.launch_trace import Layer
from nav2_triage.application.ports import InputError, LocatedParameters


def _reject(line: int) -> NoReturn:
    raise InputError(
        "unsupported_launch", f"Unsupported or dynamic launch expression at line {line}"
    )


def _scalar(text: str, line: int) -> object:
    if text in {"true", "false"}:
        return text == "true"
    if re.fullmatch(r"(?:0|[1-9][0-9]{0,9})(?:\.[0-9]{1,9})?", text):
        return Decimal(text)
    if re.fullmatch(r"/?[A-Za-z_][A-Za-z0-9_./-]*", text) and text.lower() not in {
        "true",
        "false",
        "null",
        "yes",
        "no",
        "on",
        "off",
    }:
        return text
    _reject(line)


def _xml_nodes(text: str) -> list[tuple[int, dict[str, str], list[Layer]]]:
    parser = expat.ParserCreate()
    nodes: list[tuple[int, dict[str, str], list[Layer]]] = []
    depth = 0

    def reject(*_: object) -> NoReturn:
        _reject(parser.CurrentLineNumber)

    def start(tag: str, attrs: dict[str, str]) -> None:
        nonlocal depth
        depth += 1
        line = parser.CurrentLineNumber
        if depth == 1 and tag == "launch" and not attrs:
            return
        if depth == 2 and tag == "node" and len(nodes) < 64:
            if set(attrs) - {"name", "namespace", "pkg", "exec", "output"}:
                reject()
            nodes.append((line, attrs, []))
            return
        if depth != 3 or tag != "param" or len(nodes[-1][2]) >= 32:
            reject()
        if set(attrs) == {"from"}:
            nodes[-1][2].append(Layer(line, attrs["from"]))
        elif set(attrs) == {"name", "value"}:
            params = LocatedParameters()
            params[attrs["name"]] = _scalar(attrs["value"], line)
            params.lines[attrs["name"]] = line
            nodes[-1][2].append(Layer(line, params))
        else:
            reject()

    def end(_: str) -> None:
        nonlocal depth
        depth -= 1

    def characters(data: str) -> None:
        if data.strip():
            reject()

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = characters
    parser.StartDoctypeDeclHandler = reject
    parser.ProcessingInstructionHandler = reject
    parser.Parse(text, True)
    return nodes


@dataclass(frozen=True)
class StaticLaunch:
    def parse(self, path: str, data: bytes, node: str, shares: dict[str, str]) -> tuple[Layer, ...]:
        try:
            text = data.decode("utf-8-sig")
            nodes = _xml_nodes(text) if path.endswith(".xml") else python_nodes(text)
        except (expat.ExpatError, SyntaxError, ValueError, RecursionError, OverflowError) as exc:
            raise InputError("invalid_launch", "Malformed or overly complex launch file") from exc
        matches: list[list[Layer]] = []
        for line, attrs, layers in nodes:
            name = attrs.get("name", "")
            namespace = attrs.get("namespace", "/")
            if (
                not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name)
                or not re.fullmatch(r"/|/?[A-Za-z_]\w*(?:/[A-Za-z_]\w*)*", namespace, re.ASCII)
                or any("$" in v for v in attrs.values())
            ):
                _reject(line)
            if namespace.strip("/") and not namespace.startswith("/"):
                namespace = "/" + namespace
            if namespace.rstrip("/") + "/" + name != node:
                continue
            if (
                attrs.get("pkg") != "nav2_collision_monitor"
                or attrs.get("exec") != "collision_monitor"
            ):
                raise InputError(
                    "wrong_executable", f"Expected a Nav2 Collision Monitor at line {line}"
                )
            if "namespace" not in attrs and any(
                isinstance(s.content, LocatedParameters) for s in layers
            ):
                _reject(line)
            matches.append(layers)
        if len(matches) != 1:
            raise InputError(
                "ambiguous_node", "Expected exactly one launch action for the bound node"
            )
        result: list[Layer] = []
        for layer in matches[0]:
            content = layer.content
            if isinstance(content, LocatedParameters):
                if any(
                    not re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*", k, re.ASCII)
                    for k in content
                ):
                    _reject(layer.line)
                result.append(layer)
                continue
            ref = re.fullmatch(r"\$\((dirname|find-pkg-share ([A-Za-z_]\w*))\)/([^$\\]+)", content)
            if not ref or ref[3].startswith("/"):
                _reject(layer.line)
            root = posixpath.dirname(path) if ref[1] == "dirname" else shares.get(ref[2])
            if root is None:
                raise InputError(
                    "missing_share", f"Specify --share {ref[2]}=PATH for line {layer.line}"
                )
            result.append(Layer(layer.line, posixpath.normpath(posixpath.join(root, ref[3]))))
        return tuple(result)
