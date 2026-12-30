"""Test lab interventions. Not imported by the investigator."""

from copy import deepcopy

BASE = {
    "controller": {"output": "intent", "type": "TwistStamped", "enabled": True},
    "smoother": {"input": "intent", "output": "filtered", "type": "TwistStamped"},
    "driver": {"input": "filtered", "type": "TwistStamped"},
    "supervisor": {"activate": True},
}
# Each arm differs from the healthy deployment in exactly one field.
CHANGES = {
    "a": None,
    "b": ("controller", "output", "request"),
    "c": ("driver", "type", "Twist"),
    "d": ("supervisor", "activate", False),
    "e": ("driver", "input", "velocity"),
    "f": ("controller", "type", "Twist"),
    "g": ("controller", "enabled", False),
}
REPEATS = 2


def deployment(arm):
    cfg = deepcopy(BASE)
    change = CHANGES[arm]
    if change:
        component, name, value = change
        cfg[component][name] = value
    return cfg
