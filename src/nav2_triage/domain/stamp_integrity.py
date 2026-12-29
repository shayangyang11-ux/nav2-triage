"""Bounded evidence for one recorded signal. Locators and nanoseconds stay lossless."""

from typing import Annotated, Literal

from pydantic import Field

from nav2_triage.domain.contracts import Contract

Axis = Literal["log", "publish", "header"]
Anomaly = Literal["repeated", "changed", "unknown", "regression", "invalid"]
Number = Annotated[str, Field(pattern=r"^-?(0|[1-9][0-9]{0,19})$")]
Component = Annotated[float, Field(allow_inf_nan=False)]
Components = tuple[Component, Component, Component] | tuple[Component, Component]


class StampWitness(Contract):
    index: Number
    ns: Number | None
    values: Components | None


class StampFinding(Contract):
    signal: str
    axis: Axis
    kind: Anomaly
    count: int = Field(gt=0)
    before: StampWitness | None
    after: StampWitness
