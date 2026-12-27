"""Short, durable commits. A separate SQLite lock releases automatically on process exit."""

import hashlib
import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

from nav2_triage.adapters.storage.schema import JOB_VERSION, ensure_schema
from nav2_triage.application.storage import Entry, Evidence, History, Saved, StoreError
from nav2_triage.domain.evidence import observation_id


def _digest(body: str) -> str:
    return hashlib.sha256(body.encode()).hexdigest()


def _invalid() -> StoreError:
    return StoreError(
        "corrupt_history", "Stored run, events, receipts or evidence index do not agree"
    )


def read_run(db: sqlite3.Connection, run_id: str) -> Saved:
    row = db.execute(
        "SELECT body,digest,status,seq,incident_id FROM runs WHERE run_id=?", (run_id,)
    ).fetchone()
    if not row:
        raise StoreError("unknown_run", "Run ID not found")
    body, digest, status, seq, incident = row
    if _digest(body) != digest:
        raise _invalid()
    try:
        state = Saved.model_validate_json(body)
    except ValueError as exc:
        raise _invalid() from exc
    j = state.journal
    if (
        state.status != status
        or j.run_id != run_id
        or len(j.events) != seq
        or state.incident_id != incident
    ):
        raise _invalid()
    logged = db.execute(
        "SELECT seq,kind,body FROM events WHERE run_id=? ORDER BY seq", (run_id,)
    ).fetchall()
    if logged != [(e.seq, e.kind, e.model_dump_json()) for e in j.events]:
        raise _invalid()
    calls = {
        k: (q, n, r)
        for k, q, n, r in db.execute(
            "SELECT call_id,query_hash,attempts,receipt FROM calls WHERE run_id=?", (run_id,)
        )
    }
    receipts = {r.call_id: r for r in j.receipts}
    if len(calls) != sum(e.kind == "intent" for e in j.events):
        raise _invalid()
    for event in j.events:
        if event.kind != "intent" or event.call_id is None:
            continue
        cid = event.call_id
        result = receipts.get(cid)
        attempts = (
            0
            if result and result.cached_from
            else 1 + sum(e.kind == "redispatch" and e.call_id == cid for e in j.events)
        )
        if calls.get(cid) != (
            event.query_sha256,
            attempts,
            result.model_dump_json() if result else None,
        ):
            raise _invalid()
    for ref in {key for r in j.receipts for key in r.result.evidence_ids}:
        locator = db.execute(
            "SELECT role,channel_id,ordinal,payload_sha256 FROM evidence WHERE run_id=? AND evidence_id=?",
            (run_id, ref),
        ).fetchone()
        if not locator or observation_id(run_id, state.input_sha256, *locator) != ref:
            raise _invalid()
    return state


class SQLiteStore:
    workbench = False
    job_id: str | None = None

    def __init__(self, path: Path) -> None:
        if str(path).startswith(("//", "\\\\")):
            raise StoreError("invalid_database", "Use a local SQLite file")
        self.path = path.resolve()

    @contextmanager
    def _transaction(
        self, *, write: bool = False, create: bool = False
    ) -> Generator[sqlite3.Connection]:
        mode = "rwc" if create else "rw" if write else "ro"
        if not create and not self.path.is_file():
            raise StoreError("missing_database", "Database does not exist")
        try:
            db = sqlite3.connect(
                self.path.as_uri() + "?mode=" + mode, uri=True, timeout=2, isolation_level=None
            )
            try:
                db.execute("PRAGMA foreign_keys=ON")
                db.execute("PRAGMA trusted_schema=OFF")
                if write:
                    db.execute("PRAGMA synchronous=FULL")
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                ensure_schema(db, create=create, workbench=self.workbench)
                yield db
                db.commit()
            finally:
                db.close()  # Uncommitted transactions roll back, including on cancellation.
        except sqlite3.Error as exc:
            if getattr(exc, "sqlite_errorcode", None) in (
                sqlite3.SQLITE_BUSY,
                sqlite3.SQLITE_LOCKED,
            ):
                raise StoreError("busy", "Database is busy") from exc
            raise StoreError(
                "storage_error", "SQLite operation failed. Check database integrity and access"
            ) from exc

    @contextmanager
    def writer(self, *, create: bool) -> Generator[None]:
        if not create and not self.path.is_file():
            raise StoreError("missing_database", "Database does not exist")
        try:
            lock = sqlite3.connect(str(self.path) + ".writer", timeout=0, isolation_level=None)
        except sqlite3.Error as exc:
            raise StoreError("storage_error", "Cannot open workspace lock") from exc
        try:
            try:
                lock.execute("BEGIN EXCLUSIVE")
            except sqlite3.Error as exc:
                raise StoreError("busy", "Another investigation owns this database") from exc
            with self._transaction(write=True, create=create):
                pass
            yield
        finally:
            lock.close()

    def load(self, run_id: str) -> Saved:
        with self._transaction() as db:
            return read_run(db, run_id)

    def history(self, limit: int = 50) -> History:
        if not 1 <= limit <= 500:
            raise StoreError("invalid_limit", "Expected a limit between 1 and 500")
        with self._transaction() as db:
            rows = db.execute(
                """SELECT run_id,incident_id,status,seq,updated_utc
                FROM runs ORDER BY updated_utc DESC,rowid DESC LIMIT ?""",
                (limit,),
            )
            return History(
                runs=tuple(
                    Entry(run_id=r, incident_id=i, status=s, seq=n, updated_utc=t)
                    for r, i, s, n, t in rows
                )
            )

    def cancelled(self, run_id: str) -> bool:
        with self._transaction() as db:
            row = db.execute("SELECT status FROM runs WHERE run_id=?", (run_id,)).fetchone()
            if not row:
                raise StoreError("unknown_run", "Run ID not found")
            return row[0] == "cancelled"

    def cancel(self, run_id: str) -> Saved:
        with self._transaction(write=True) as db:
            current = read_run(db, run_id)
            if current.result:
                return current
            final = current.cancel()
            self._write(db, final, len(current.journal.events), ())
            return final

    def save(self, state: Saved, previous_seq: int, evidence: tuple[Evidence, ...] = ()) -> None:
        with self._transaction(write=True) as db:
            self._write(db, state, previous_seq, evidence)

    def _write(
        self,
        db: sqlite3.Connection,
        state: Saved,
        previous_seq: int,
        evidence: tuple[Evidence, ...],
    ) -> None:
        j = state.journal
        rid = j.run_id
        if self.job_id is None and db.execute("PRAGMA user_version").fetchone()[0] >= JOB_VERSION:
            if db.execute("SELECT 1 FROM jobs WHERE reserved_id=?", (rid,)).fetchone():
                raise StoreError("managed_run", "Use the service to control a managed run")
        seq = len(j.events)
        if seq <= previous_seq:
            raise StoreError("stale_writer", "Checkpoint must advance the event sequence")
        body = state.model_dump_json()
        updated = db.execute("SELECT strftime('%Y-%m-%dT%H:%M:%fZ','now')").fetchone()[0]
        if previous_seq == 0:
            if db.execute("SELECT 1 FROM runs WHERE run_id=?", (rid,)).fetchone():
                raise StoreError("duplicate_run", "Run ID already exists")
            db.execute(
                "INSERT INTO runs VALUES(?,?,?,?,?,?,?)",
                (rid, state.incident_id, state.status, seq, updated, body, _digest(body)),
            )
            db.executemany(
                "INSERT INTO evidence VALUES (?,?,?,?,?,?)",
                (
                    (
                        rid,
                        e.evidence_id,
                        e.role.value,
                        e.sample.channel_id,
                        e.sample.ordinal,
                        e.sample.payload_sha256,
                    )
                    for e in evidence
                ),
            )
        else:
            prior = read_run(db, rid)
            if prior.result:
                raise StoreError("terminal", "Closed runs cannot be modified")
            if (
                prior.input_sha256 != state.input_sha256
                or prior.recording_sha256 != state.recording_sha256
                or prior.incident_id != state.incident_id
                or prior.rules != state.rules
                or prior.journal.limits != j.limits
                or prior.journal.scope != j.scope
                or prior.journal.tools != j.tools
                or prior.journal.model_id != j.model_id
                or prior.journal.accounting != j.accounting
                or prior.journal.events != j.events[:previous_seq]
                or prior.journal.receipts != j.receipts[: len(prior.journal.receipts)]
            ):
                raise StoreError("stale_writer", "Durable checkpoint changed")
            changed = db.execute(
                """UPDATE runs SET status=?,seq=?,updated_utc=?,body=?,digest=?
                    WHERE run_id=? AND seq=? AND status='open'""",
                (state.status, seq, updated, body, _digest(body), rid, previous_seq),
            )
            if changed.rowcount != 1:
                raise StoreError("stale_writer", "Another writer advanced the run")
        receipts = {r.call_id: r for r in j.receipts}
        for e in j.events[previous_seq:]:
            db.execute(
                "INSERT INTO events VALUES(?,?,?,?)", (rid, e.seq, e.kind, e.model_dump_json())
            )
            if e.kind == "intent":
                db.execute(
                    "INSERT INTO calls VALUES(?,?,?,?,NULL)", (rid, e.call_id, e.query_sha256, 1)
                )
            elif e.kind == "redispatch":
                changed = db.execute(
                    """UPDATE calls SET attempts=attempts+1
                    WHERE run_id=? AND call_id=? AND query_hash=? AND receipt IS NULL""",
                    (rid, e.call_id, e.query_sha256),
                )
                if changed.rowcount != 1:
                    raise _invalid()
            elif e.kind in ("receipt", "cache_hit") and e.call_id:
                changed = db.execute(
                    """UPDATE calls SET receipt=?,attempts=CASE WHEN ? THEN 0 ELSE attempts END
                    WHERE run_id=? AND call_id=? AND query_hash=? AND receipt IS NULL""",
                    (
                        receipts[e.call_id].model_dump_json(),
                        e.kind == "cache_hit",
                        rid,
                        e.call_id,
                        e.query_sha256,
                    ),
                )
                if changed.rowcount != 1:
                    raise _invalid()
        read_run(db, rid)
