"""A valid archive checksum alone does not prove the P2 exercises succeeded."""

import json
from hashlib import sha256
from io import BytesIO
from zipfile import ZipFile

import pytest

from scripts.accept_p2 import run
from scripts.build_preview import FILES, ROOT
from scripts.p2_receipt import MEMBERS
from scripts.release_report import p2_summary


def test_lightweight_package_inventory():
    assert len(FILES) == len(set(FILES))
    assert all((ROOT / name).is_file() for name in FILES)
    assert not any(
        name.startswith(("runs/", ".env")) or name.endswith((".db3", ".sqlite")) for name in FILES
    )


def test_pre_p2_archives_and_missing_receipt():
    with ZipFile(BytesIO(), "w") as z:
        z.writestr("nav2_triage-0.1.0.dev66-py3-none-any.whl", b"")
        assert "未附" in p2_summary(z, "0.1.0.dev66")
        with pytest.raises(ValueError, match="Missing P2"):
            p2_summary(z, "0.1.0.dev78")


def test_replay_binds_measurements_reports_and_conflict_decision(tmp_path):
    root = tmp_path / "trial"
    receipt = run(root)
    data = {name: (root / name).read_bytes() for name in MEMBERS}

    def render():
        with ZipFile(BytesIO(), "w") as z:
            z.writestr("demo/p2/receipt.json", json.dumps(receipt))
            for name, body in data.items():
                z.writestr("demo/p2/" + name, body)
            return p2_summary(z, receipt["build"])

    assert "43" in render()
    key = "deployment/audit.json"
    audit = json.loads(data[key])
    audit["policies"]["enhanced"]["rows"][3]["claim"] = "enabled"
    data[key] = json.dumps(audit).encode()
    with pytest.raises(ValueError, match="evidence mismatch"):
        render()
    receipt["files"][key] = sha256(data[key]).hexdigest()
    with pytest.raises(ValueError, match="deployment comparison"):
        render()
    (root / key).write_bytes(data[key])
    with pytest.raises(ValueError, match="Evidence mismatch"):
        run(root, verify=True)
    assert (root / key).read_bytes() == data[key]
