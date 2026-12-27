"""Bounded YAML decoder for a ROS 2 node. No file or object construction access."""

import re
from decimal import Decimal
from typing import cast

import yaml
from yaml.events import CollectionEndEvent, CollectionStartEvent, NodeEvent, ScalarEvent
from yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode

from nav2_triage.application.ports import LocatedParameters


def _document(data: bytes) -> MappingNode:
    text = data.decode("utf-8-sig")
    depth = 0
    for i, event in enumerate(yaml.parse(text, Loader=yaml.SafeLoader)):
        if i > 16384 or (isinstance(event, NodeEvent) and event.anchor is not None):
            raise ValueError("Aliases, anchors or too many events")
        if isinstance(event, (ScalarEvent, CollectionStartEvent)) and event.tag is not None:
            raise ValueError("Explicit tags are unsupported")
        if isinstance(event, CollectionStartEvent):
            depth += 1
            if depth > 16:
                raise ValueError("Too deep")
        elif isinstance(event, CollectionEndEvent):
            depth -= 1
    root = yaml.compose(text, Loader=yaml.SafeLoader)
    if not isinstance(root, MappingNode):
        raise ValueError("Expected one mapping")
    return root


def _mapping(node: Node) -> dict[str, Node]:
    if not isinstance(node, MappingNode):
        raise ValueError("Expected a mapping")
    entries: dict[str, Node] = {}
    for key, value in cast(list[tuple[Node, Node]], node.value):
        if not isinstance(key, ScalarNode) or key.tag != "tag:yaml.org,2002:str":
            raise ValueError("Expected a string key")
        name = str(key.value)
        if name in entries or not name or len(name) > 256 or "*" in name or name == "<<":
            raise ValueError("Ambiguous key")
        entries[name] = value
    return entries


def _select(root: MappingNode, target: str) -> Node | None:
    nodes: dict[str, Node] = {}

    def walk(node: Node, prefix: str) -> None:
        for name, value in _mapping(node).items():
            if name == "ros__parameters":
                if not prefix or prefix in nodes:
                    raise ValueError("Ambiguous node binding")
                nodes[prefix] = value
                continue
            if not re.fullmatch(r"/?[A-Za-z_][A-Za-z0-9_]*(?:/[A-Za-z_][A-Za-z0-9_]*)*", name):
                raise ValueError("Unsupported node selector")
            walk(value, prefix + "/" + name.removeprefix("/"))

    walk(root, "")
    return nodes.get(target)


def _leaf(node: Node) -> object:
    if isinstance(node, SequenceNode):
        return tuple(_leaf(item) for item in cast(list[Node], node.value))
    if not isinstance(node, ScalarNode):
        raise ValueError("Expected scalar parameter")
    value = str(node.value)
    if node.tag.endswith(":bool") and value.lower() in ("true", "false"):
        return value.lower() == "true"
    if node.style is None and re.fullmatch(r"(?:0|[1-9][0-9]{0,9})(?:\.[0-9]{1,9})?", value):
        return Decimal(value)
    return value if node.tag.endswith(":str") else None


def _flatten(root: Node) -> dict[str, object]:
    params = LocatedParameters()

    def walk(node: Node, prefix: str) -> None:
        for key, value in _mapping(node).items():
            name = prefix + key
            if isinstance(value, MappingNode):
                if not value.value:
                    raise ValueError("Empty nested parameter namespace")
                walk(value, name + ".")
            elif name in params:
                raise ValueError("Duplicate parameter path")
            else:
                params[name] = _leaf(value)
                params.lines[name] = value.start_mark.line + 1

    walk(root, "")
    return params


def decode_parameters(data: bytes, node: str) -> dict[str, object] | None:
    try:
        selected = _select(_document(data), node)
        return _flatten(selected) if selected is not None else None
    except yaml.YAMLError as exc:
        raise ValueError("Invalid YAML") from exc
