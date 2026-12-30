"""Bounded JSON inputs for an offline deployment handoff. No launch-file execution."""

import json
from typing import Annotated, Literal

from pydantic import Field

from nav2_triage.adapters.models.disclosure import unique
from nav2_triage.harness.protocol import Wire

Topic = Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")]
Format = Literal["Twist", "TwistStamped"]
Count = Annotated[int, Field(ge=0, le=10000000)]


class Controller(Wire):
    output: Topic
    type: Format
    enabled: bool


class Smoother(Wire):
    input: Topic
    output: Topic
    type: Format


class Driver(Wire):
    input: Topic
    type: Format


class Supervisor(Wire):
    activate: bool


class Traffic(Wire):
    sent: Count
    filtered: Count
    received: Count


class Runtime(Wire):
    traffic: Traffic
    graph: dict[Literal["controller", "input", "output", "driver"], tuple[Topic, Format]]
    matched: tuple[Count, Count]
    state: Literal["active", "inactive"] | None = None


FILES = {"controller": Controller, "smoother": Smoother, "driver": Driver, "supervisor": Supervisor}


def read(path, schema):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 16384:
        raise ValueError("Expected small regular JSON file")
    data = path.read_bytes()
    json.loads(data, object_pairs_hook=unique)
    return schema.model_validate_json(data, strict=True).model_dump(mode="json", exclude_none=True)


def load_snapshot(folder):
    snapshot = read(folder / "runtime.json", Runtime)
    files = {}
    for name, schema in FILES.items():
        file = folder / f"{name}.json"
        if file.exists() or file.is_symlink():
            files[name] = read(file, schema)
    return dict(snapshot, files=files)
