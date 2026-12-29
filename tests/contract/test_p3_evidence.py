"""Keep reference answers out of ticket text and check the offline recount."""

import json
import re

import pytest

from scripts.verify_p3_evidence import REFERENCES, recount, verify


def test_ticket_inputs_exclude_upstream_locators():
    cases = json.loads(REFERENCES.read_text("utf-8"))["cases"]
    cards = {p.stem: p.read_text("utf-8") for p in (REFERENCES.parent / "tickets").glob("*.txt")}
    assert cards.keys() == cases.keys()
    for key, case in cases.items():
        assert cards[key].strip()
        assert case["before"] != case["after"]
        for revision in (case["before"], case["after"]):
            assert re.fullmatch("[a-f0-9]{40}", revision)
            assert revision[:7] not in cards[key]
        for locator in (case["issue"], case["pull"], *case["changed"], "https://"):
            assert str(locator) not in cards[key]


def test_recount_uses_outputs_and_requires_discriminating_controls():
    off = {"initial_scale": False, "parameter_readback": False, "first_output": [1, 0, 2]}
    on = {"initial_scale": True, "parameter_readback": True, "first_output": [1, 0, 1]}
    live = dict(off, dynamic_scale=True, parameter_update_success=True, parameter_readback=True)
    arms = dict(configured_false=off, configured_true=on, dynamic_false_to_true=live)
    row = {"repeat": 0, "status": "observed", "velocity": {"arms": arms, "violation": False}}
    assert recount([row], 1)["matches_off"] == 1
    live["first_output"] = on["first_output"]
    assert recount([row], 1)["matches_on"] == 1
    with pytest.raises(ValueError, match="duplicated"):
        recount([row, row], 2)
    on["first_output"] = off["first_output"]
    with pytest.raises(ValueError, match="controls"):
        recount([row], 1)


def test_same_length_substitute_rejected_before_decode(tmp_path):
    archive = json.loads(REFERENCES.read_text("utf-8"))["cases"]["m4"]["archive"]
    path = tmp_path / "summary.json"
    path.write_bytes(b" " * archive["bytes"])
    with pytest.raises(ValueError, match="pinned"):
        verify(path)
