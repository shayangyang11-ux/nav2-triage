from pathlib import Path
from unittest.mock import Mock

import pytest

from nav2_triage.application.inspect import inspect_incident, load_manifest
from nav2_triage.application.ports import InputError


@pytest.mark.parametrize(
    "change",
    [
        {"schema_version": 1},
        {"schema_version": "2"},
        {"extra": "surprise"},
        {"incident_id": ""},
        {"clock_domain": "gps"},
        {"history_ns": -1},
        {"history_ns": str(2**64)},
        {"role_clocks": {"observation": {"domain": "system", "source": "sensor"}}},
        {"role_clocks": {"output": {"domain": "system", "source": ""}}},
        {
            "role_clocks": {
                "output": {"domain": "system", "source": "host", "publish_on_log_clock": 1}
            }
        },
        {"window": {"start_ns": "2", "end_ns": "1"}},
        {"window": {"start_ns": "1", "end_ns": "1"}},
        {"window": {"start_ns": "0", "end_ns": str(2**64 + 1)}},
        {"window": {"start_ns": 0, "end_ns": "10"}},
        {"window": {"start_ns": "01", "end_ns": "10"}},
        {"topics": {"unknown": "/test"}},
        {"topics": {"output": "no_leading_slash"}},
    ],
)
def test_manifest_strict(update, change):
    with pytest.raises(InputError) as caught:
        load_manifest(update(**change))
    assert caught.value.code == "invalid_manifest"


@pytest.mark.parametrize(
    "raw", [b'{"a":0,"a":1}', b'{"window":{"a":0,"a":1}}', b"{} " * 30000, b"\xff", b'{"x":NaN}']
)
def test_invalid_document(case, raw):
    case.write_bytes(raw)
    with pytest.raises(InputError) as caught:
        load_manifest(case)
    assert caught.value.code == "invalid_manifest"


@pytest.mark.parametrize(
    "ref",
    [
        "/etc/passwd",
        "../other.mcap",
        r"..\other.mcap",
        r"C:\data.mcap",
        "C:relative",
        r"\\server\share\file",
        "record:stream",
        "nul",
        "CON.txt/data.mcap",
        ".. /data.mcap",
        "x\x00.mcap",
    ],
)
@pytest.mark.parametrize("field", ["recording", "parameters"])
def test_path_rejected_before_adapter(update, ref, field):
    reader = Mock()
    with pytest.raises(InputError) as caught:
        inspect_incident(update(**{field: ref}), reader)
    assert caught.value.code == "invalid_path"
    reader.inspect.assert_not_called()


def test_missing_reference(update):
    with pytest.raises(InputError) as caught:
        inspect_incident(update(parameters="absent.yaml"), Mock())
    assert caught.value.code == "missing_file"


def test_directory_link_rejected(case: Path, update):
    target = case.parent / "data"
    target.mkdir()
    (target / "stop.mcap").touch()
    link = case.parent / "alias"
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError as exc:
        if getattr(exc, "winerror", None) != 1314:
            raise
        # Windows without Developer Mode still allows directory junctions.
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
        assert link.is_junction()
    with pytest.raises(InputError) as caught:
        inspect_incident(update(recording="alias/stop.mcap"), Mock())
    assert caught.value.code == "invalid_path"
