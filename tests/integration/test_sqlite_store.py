"""Transactional invariants, cancellation races, input pinning and pure replay."""

import json
import shutil
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Event

import pytest

from nav2_triage.adapters.models.scripted import ScriptedModel, choose
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.adapters.storage.sqlite import SQLiteStore
from nav2_triage.application.history import Archive, check_policy
from nav2_triage.application.investigate import Investigator, Limits
from nav2_triage.application.ports import InputError
from nav2_triage.application.storage import StoreError
from nav2_triage.application.tools import Checks
from nav2_triage.harness.protocol import Inspect

FOLDER = Path(__file__).resolve().parents[2] / "examples/incidents"
CASE = FOLDER / "stale.json"


def service(store):
    return Archive(Investigator(McapReader(), ScriptedModel()), store, choose)


@pytest.fixture
def db(tmp_path):
    return tmp_path / "run.sqlite"


class Interrupt(SQLiteStore):
    def save(self, state, previous_seq, evidence=()):
        super().save(state, previous_seq, evidence)
        if state.journal.events[-1].kind == "intent" and state.journal.metrics.steps == 2:
            raise StoreError("interrupted", "Test interruption")


def interrupted(db, case=CASE, limits=None):
    store = Interrupt(db)
    with pytest.raises(StoreError, match="Test interruption"):
        service(store).execute(case, limits=limits)
    (entry,) = store.history().runs
    assert entry.status == "open"
    return entry.run_id


def test_running_cancel_and_second_writer(db, monkeypatch):
    entered, release, late = Event(), Event(), Event()
    original = Checks.clock

    def blocked(self):
        entered.set()
        release.wait(10)
        late.set()
        return original(self)

    monkeypatch.setattr(Checks, "clock", blocked)
    other = SQLiteStore(db)
    with ThreadPoolExecutor(max_workers=1) as executor:
        worker = executor.submit(service(SQLiteStore(db)).execute, CASE)
        try:
            assert entered.wait(5)
            rid = other.history().runs[0].run_id
            with pytest.raises(StoreError) as busy:
                service(other).execute(CASE)
            assert busy.value.code == "busy"
            final = other.cancel(rid)
            assert final.status == "cancelled"
            assert final.result.decision is None
            assert len(final.journal.receipts) == 1
            assert worker.result(timeout=4) == final.result
        finally:
            release.set()
    assert late.wait(2)
    assert other.load(rid) == other.cancel(rid) == final
    assert service(other).execute(CASE, resume=rid) == final.result


def test_terminal_wins_race_before_final_commit(db):
    class CancelAtFinish(SQLiteStore):
        def save(self, state, previous_seq, evidence=()):
            if state.result:
                SQLiteStore(db).cancel(state.journal.run_id)
            super().save(state, previous_seq, evidence)

    run = service(CancelAtFinish(db)).execute(CASE)
    assert run.trace.status == "cancelled" and run.decision is None
    assert len(run.trace.receipts) == 5
    assert service(SQLiteStore(db)).replay(run.trace.run_id) == run


def test_read_only_replay_has_no_reader_or_model_calls(db, monkeypatch):
    archive = service(SQLiteStore(db))
    result = archive.execute(CASE)
    rid = result.trace.run_id

    def forbidden(*args, **kwargs):
        pytest.fail("Replay attempted live work")

    for cls, name in [(McapReader, "read_window"), (ScriptedModel, "respond"), (Checks, "motion")]:
        monkeypatch.setattr(cls, name, forbidden)
    before = db.read_bytes()
    assert archive.replay(rid) == archive.replay(rid, policy=True) == result
    assert db.read_bytes() == before
    with pytest.raises(InputError) as failure:
        check_policy(
            result.trace, lambda c: Inspect(kind="inspect", tool="inspect_clock", arguments=c.scope)
        )
    assert failure.value.code == "replay_mismatch"
    assert archive.store.cancel(rid).result == result


@pytest.mark.parametrize("field", ["incident_id", "recording", "clock_domain"])
def test_changed_snapshot_cannot_resume(db, tmp_path, field):
    body = json.loads(CASE.read_text("utf-8"))
    path = tmp_path / "local.json"
    path.write_text(json.dumps(body), encoding="utf-8")
    source = tmp_path / body["recording"]
    shutil.copy(FOLDER / body["recording"], source)
    rid = interrupted(db, path)
    if field == "recording":
        shutil.copy(FOLDER / "protection.mcap", source)
    else:
        body[field] = "changed" if field == "incident_id" else "unknown"
        path.write_text(json.dumps(body), encoding="utf-8")
    store = SQLiteStore(db)
    before = store.load(rid)
    with pytest.raises(InputError) as error:
        service(store).execute(path, resume=rid)
    assert error.value.code == "snapshot_changed" and store.load(rid) == before


def test_recovery_rechecks_live_grants(db):
    rid = interrupted(db)
    result = service(SQLiteStore(db)).execute(
        CASE, resume=rid, allow=lambda name, scope: name != "inspect_clock"
    )
    assert result.trace.reason == "tool_denied"
    assert len(result.trace.receipts) == 1 and result.decision is None


def test_budget_survives_restart_and_cannot_be_raised(db):
    rid = interrupted(db, limits=Limits(tools=2))
    app = service(SQLiteStore(db))
    with pytest.raises(InputError) as error:
        app.execute(CASE, resume=rid, limits=Limits(tools=6))
    assert error.value.code == "limits_changed"
    result = app.execute(CASE, resume=rid)
    assert result.trace.reason == "tool_limit"
    assert result.trace.metrics.executions == 2 and len(result.trace.receipts) == 1
    assert app.replay(rid) == result
    with pytest.raises(InputError) as gap:
        app.replay(rid, policy=True)
    assert gap.value.code == "replay_gap"


def test_orphan_cancel_and_resume_are_idempotent(db):
    rid = interrupted(db)
    store = SQLiteStore(db)
    with pytest.raises(InputError) as error:
        service(store).replay(rid)
    assert error.value.code == "run_incomplete"
    snapshot = store.load(rid)
    closed = store.cancel(rid)
    assert closed.status == "cancelled" and store.cancel(rid) == closed
    with pytest.raises(StoreError) as late:
        store.save(snapshot.cancel(), len(snapshot.journal.events))
    assert late.value.code == "terminal" and store.load(rid) == closed


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE runs SET digest='broken'",
        "DELETE FROM events WHERE seq=3",
        "UPDATE calls SET attempts=99",
        "UPDATE calls SET receipt='{}'",
        "DELETE FROM evidence",
        "UPDATE evidence SET ordinal=ordinal+100000",
    ],
)
def test_incomplete_storage_rejected(db, statement):
    archive = service(SQLiteStore(db))
    rid = archive.execute(CASE).trace.run_id
    with closing(sqlite3.connect(db)) as con:
        con.execute(statement)
        con.commit()
    with pytest.raises(StoreError) as caught:
        archive.replay(rid)
    assert caught.value.code == "corrupt_history"


@pytest.mark.parametrize(
    "statement", ["CREATE TABLE original(data TEXT)", "PRAGMA user_version=99"]
)
def test_foreign_or_future_database_left_untouched(db, statement):
    with closing(sqlite3.connect(db)) as con:
        con.execute(statement)
        con.commit()
    before = db.read_bytes()
    with pytest.raises(StoreError) as error:
        service(SQLiteStore(db)).execute(CASE)
    assert error.value.code == "unsupported_database" and db.read_bytes() == before


def test_missing_database_not_created_by_reads_or_cancel(db):
    store = SQLiteStore(db)
    for action in [store.history, lambda: store.cancel("f" * 32), lambda: store.load("f" * 32)]:
        with pytest.raises(StoreError) as error:
            action()
        assert error.value.code == "missing_database"
    assert not db.exists()
