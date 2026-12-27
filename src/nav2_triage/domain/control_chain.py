"""D01 signal order is declared by the deployment, never inferred from missing data."""

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import AfterValidator, Field


class Role(StrEnum):
    ROSOUT = "rosout"
    TF = "tf"
    TF_STATIC = "tf_static"
    UPSTREAM = "upstream"
    SMOOTHED = "smoothed"
    ARBITER = "arbiter"
    OUTPUT = "output"
    ODOMETRY = "odometry"
    OBSERVATION = "observation"
    NAVIGATION = "navigation"
    MONITOR = "monitor"


DEFAULT_CHAIN = (Role.UPSTREAM, Role.SMOOTHED, Role.OUTPUT, Role.ODOMETRY)
CONTEXT_ROLES = (Role.OBSERVATION, Role.NAVIGATION, Role.MONITOR)
COMMAND_ROLES = frozenset({Role.UPSTREAM, Role.SMOOTHED, Role.ARBITER, Role.OUTPUT})
CHAINS = tuple(
    (Role.UPSTREAM, *middle, Role.OUTPUT, Role.ODOMETRY)
    for middle in (
        (),
        (Role.SMOOTHED,),
        (Role.ARBITER,),
        (Role.SMOOTHED, Role.ARBITER),
        (Role.ARBITER, Role.SMOOTHED),
    )
)


def _validate(stages: tuple[Role, ...]) -> tuple[Role, ...]:
    if stages not in CHAINS:
        raise ValueError(
            "Expected upstream, optional smoothed and/or arbiter once, output, odometry"
        )
    return stages


ControlChain = Annotated[
    tuple[Role, ...],
    Field(
        min_length=3,
        max_length=5,
        json_schema_extra={"enum": [[stage.value for stage in path] for path in CHAINS]},
    ),
    AfterValidator(_validate),
]

Boundary = Literal[
    "upstream_to_smoothed",
    "upstream_to_arbiter",
    "upstream_to_output",
    "smoothed_to_arbiter",
    "arbiter_to_smoothed",
    "smoothed_to_output",
    "arbiter_to_output",
    "output_to_odometry",
]

EDGES: dict[tuple[Role, Role], Boundary] = {
    (Role.UPSTREAM, Role.SMOOTHED): "upstream_to_smoothed",
    (Role.UPSTREAM, Role.ARBITER): "upstream_to_arbiter",
    (Role.UPSTREAM, Role.OUTPUT): "upstream_to_output",
    (Role.SMOOTHED, Role.ARBITER): "smoothed_to_arbiter",
    (Role.ARBITER, Role.SMOOTHED): "arbiter_to_smoothed",
    (Role.SMOOTHED, Role.OUTPUT): "smoothed_to_output",
    (Role.ARBITER, Role.OUTPUT): "arbiter_to_output",
    (Role.OUTPUT, Role.ODOMETRY): "output_to_odometry",
}
