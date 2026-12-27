"""Case history survives relocation, old archives stay recoverable and links fail closed."""

import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from nav2_triage.adapters.models.scripted import ScriptedModel, choose
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.adapters.storage.cases import CaseStore
from nav2_triage.adapters.storage.migration import LegacyStore
from nav2_triage.adapters.storage.packages import LocalPackages
from nav2_triage.adapters.storage.sqlite import SQLiteStore
from nav2_triage.application.history import Archive
from nav2_triage.application.investigate import Investigator
from nav2_triage.application.ports import InputError
from nav2_triage.application.storage import StoreError
from nav2_triage.application.workbench.cases import Workbench

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
FIRST = EXAMPLES / "investigation/tf.json"
SECOND = EXAMPLES / "transforms/covered.json"


def workspace(path):
    return Workbench(CaseStore(path), LocalPackages(path), McapReader())


def archive(path):
    return Archive(Investigator(McapReader(), ScriptedModel()), SQLiteStore(path), choose)


def test_two_versions_can_be_verified_exported_and_replayed_without_sources(tmp_path):
    db = tmp_path / "cases.sqlite"
    src = tmp_path / "inputs"
    shutil.copytree(SECOND.parent, src)
    first = workspace(db).create(FIRST, "Stop")
    cid = first.case_id
    run = archive(db).execute(FIRST).trace.run_id
    linked = workspace(db).link(cid, 1, 1, run)
    assert linked.version == 2 and len(linked.revisions) == 1
    second = workspace(db).append(
        cid,
        2,
        src / SECOND.name,
        relation="supplement",
        reason="Updated TF evidence",
        source_run_id=run,
    )
    src.rename(tmp_path / "moved")
    assert workspace(db).verify(cid) == second
    assert workspace(db).report(cid, run, archive(db)).snapshot.incident_id == "followup-A05"
    assert [r.material.incident_id for r in second.revisions] == ["followup-A05", "TF-covered"]
    assert second.revisions[0] == linked.revisions[0]
    assert second.revisions[1].parent_revision_id == linked.revisions[0].revision_id
    out = tmp_path / "copied"
    workspace(db).export(cid, 2, out)
    assert (out / "manifest.json").read_bytes() == SECOND.read_bytes()
    assert (out / "shift.yaml").read_bytes() == (SECOND.parent / "shift.yaml").read_bytes()
    with pytest.raises(InputError, match="new export"):
        workspace(db).export(cid, 1, out)


def test_conflict_duplicate_wrong_parent_and_invalid_correction(tmp_path):
    db = tmp_path / "cases.sqlite"
    bench = workspace(db)
    original = bench.create(FIRST, "stop")
    for path, version, relation, parent, code in [
        (SECOND, 2, "supplement", None, "stale_case"),
        (FIRST, 1, "supplement", None, "duplicate_material"),
        (SECOND, 1, "supplement", "f" * 32, "invalid_revision"),
        (SECOND, 1, "correction", None, "invalid_revision"),
    ]:
        with pytest.raises(InputError) as rejected:
            bench.append(
                original.case_id,
                version,
                path,
                relation=relation,
                reason="Review",
                source_run_id=parent,
            )
        assert rejected.value.code == code
    assert bench.verify(original.case_id) == original
    assert len(list((tmp_path / "cases.sqlite.assets").iterdir())) == 1


def test_raw_parameter_changes_are_detected_before_export(tmp_path):
    db = tmp_path / "cases.sqlite"
    bench = workspace(db)
    result = bench.create(SECOND, "stop")
    folder = tmp_path / "cases.sqlite.assets" / result.revisions[0].material.bundle_id
    with (folder / "shift.yaml").open("ab") as stream:
        stream.write(b"\n")
    with pytest.raises(StoreError) as rejected:
        bench.verify(result.case_id)
    assert rejected.value.code == "corrupt_material"
    with pytest.raises(StoreError):
        bench.export(result.case_id, 1, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_migration_checks_input_even_with_same_incident_id(tmp_path):
    old, new = tmp_path / "v1.sqlite", tmp_path / "v2.sqlite"
    result = archive(old).execute(FIRST)
    original = old.read_bytes()
    with pytest.raises(StoreError) as rejected:
        workspace(old).create(FIRST, "stop")
    assert rejected.value.code == "migration_required"
    assert LegacyStore(old).migrate(new).runs == 1
    with pytest.raises(InputError):
        LegacyStore(old).migrate(new)
    assert old.read_bytes() == original
    run_id = result.trace.run_id
    assert archive(new).replay(run_id) == result
    bench = workspace(new)
    assert not bench.repository.recent(5).cases
    data = json.loads(FIRST.read_bytes())
    data["history_ns"] = "0"
    other = tmp_path / "other.json"
    other.write_text(json.dumps(data))
    shutil.copy(FIRST.parent / data["recording"], tmp_path / data["recording"])
    with pytest.raises(InputError) as error:
        bench.create(other, "Mismatch", run_id=run_id)
    assert error.value.code == "run_mismatch"
    assert not bench.repository.recent(5).cases
    case = bench.create(FIRST, "stop", run_id=run_id)
    assert bench.verify(case.case_id) == case
    with pytest.raises(InputError) as error:
        bench.create(FIRST, "second case", run_id=run_id)
    assert error.value.code == "already_linked"


def test_invalid_archive_is_never_published(tmp_path):
    source, target = tmp_path / "v1.sqlite", tmp_path / "v2.sqlite"
    archive(source).execute(FIRST)
    with closing(sqlite3.connect(source)) as db:
        db.execute("DELETE FROM events WHERE seq=2")
        db.commit()
    raw = source.read_bytes()
    with pytest.raises(StoreError) as exc:
        LegacyStore(source).migrate(target)
    assert exc.value.code == "corrupt_history"
    assert not target.exists() and source.read_bytes() == raw
