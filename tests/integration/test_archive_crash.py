"""Kill a separate interpreter, including mid-SQL transaction. Never simulate commit with mocks."""

import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from nav2_triage.adapters.storage.sqlite import SQLiteStore

CASE = Path(__file__).resolve().parents[2] / "examples/incidents/stale.json"

CRASH = """
import os
import sys
from pathlib import Path
from nav2_triage.adapters.models.scripted import ScriptedModel,choose
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.adapters.storage.sqlite import SQLiteStore
from nav2_triage.application.history import Archive
from nav2_triage.application.investigate import Investigator
from nav2_triage.application.tools import Checks
manifest,db,at=sys.argv[1:]
original=Checks.clock
def clock(self):
    if at=="during":
        os._exit(71)
    return original(self)
Checks.clock=clock

class Crash(SQLiteStore):
    def _write(self,db,state,previous_seq,evidence):
        super()._write(db,state,previous_seq,evidence)
        event=state.journal.events[-1]
        if at=="before" and event.kind=="intent" and event.step==2:
            os._exit(71)
    def save(self,state,previous_seq,evidence=()):
        super().save(state,previous_seq,evidence)
        event=state.journal.events[-1]
        if at=="after" and event.kind=="receipt" and event.step==2:
            os._exit(71)
Archive(Investigator(McapReader(),ScriptedModel()),Crash(Path(db)),choose).execute(Path(manifest))
"""


def cli(*args):
    process = subprocess.run(
        ["nav2-triage", *map(str, args), "--json"], capture_output=True, timeout=25
    )
    assert process.returncode == 0, process.stdout + process.stderr
    return json.loads(process.stdout)


@pytest.mark.parametrize(
    ("at", "last_kind", "receipts", "attempts"),
    [("before", "receipt", 1, 1), ("during", "intent", 1, 2), ("after", "receipt", 2, 1)],
)
def test_process_crash_and_resume(tmp_path, at, last_kind, receipts, attempts):
    db = tmp_path / "测试 history.sqlite"
    worker = subprocess.run(
        [sys.executable, "-c", CRASH, str(CASE), str(db), at], capture_output=True, timeout=25
    )
    assert worker.returncode == 71, worker.stderr
    store = SQLiteStore(db)
    (row,) = store.history().runs
    assert row.status == "open"
    durable = store.load(row.run_id).progress
    assert durable.events[-1].kind == last_kind
    assert len(durable.receipts) == receipts
    with closing(sqlite3.connect(db)) as con:
        count = con.execute("SELECT count(*) FROM calls").fetchone()[0]
        assert count == (1 if at == "before" else 2)
    result = cli("resume", CASE, "--db", db, "--run-id", row.run_id)
    assert result["trace"]["status"] == "completed"
    assert result["trace"]["run_id"] == row.run_id
    assert result["decision"]["reason"] == "invalid_source_with_stale_scan"
    trace = store.load(row.run_id).result.trace
    assert trace.events[: len(durable.events)] == durable.events
    assert trace.receipts[:receipts] == durable.receipts
    assert trace.metrics.executions == 4 + attempts
    assert trace.metrics.attempts == 6
    assert trace.metrics.elapsed_ms >= durable.metrics.elapsed_ms
    assert len({r.call_id for r in trace.receipts}) == len(trace.receipts) == 5
    with closing(sqlite3.connect(db)) as con:
        rows = con.execute("SELECT call_id,attempts,receipt FROM calls ORDER BY call_id").fetchall()
        assert [entry[1] for entry in rows] == [1, attempts, 1, 1, 1]
        assert [json.loads(entry[2]) for entry in rows] == result["trace"]["receipts"]
        assert con.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert not con.execute("PRAGMA foreign_key_check").fetchall()
    # Replay uses the exact stored results, including the original receipt durations.
    assert cli("replay", row.run_id, "--db", db, "--policy") == result
