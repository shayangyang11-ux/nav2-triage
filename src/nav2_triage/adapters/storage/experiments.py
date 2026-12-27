"""A standalone, versioned ledger. Never install experiment tables into a case DB."""

import re
import sqlite3
from collections.abc import Callable, Generator
from contextlib import AbstractContextManager, closing, contextmanager
from hashlib import sha256
from pathlib import Path

from nav2_triage.adapters.storage.service_schema import service_lock
from nav2_triage.application.experiments.contracts import Experiment, Frozen
from nav2_triage.application.ports import InputError
from nav2_triage.application.storage import StoreError

_APP_ID = 0x4E544558
_SCHEMA = """CREATE TABLE experiments(
 id TEXT PRIMARY KEY, request_key TEXT NOT NULL UNIQUE,
 frozen TEXT NOT NULL, body TEXT NOT NULL, digest TEXT NOT NULL, state TEXT NOT NULL)"""
_MAX_PENDING = 64


def _digest(identity: str, key: str, body: str, frozen: str) -> str:
    return sha256("\n".join((identity, key, body, frozen)).encode()).hexdigest()


def _load(db: sqlite3.Connection, identity: str) -> tuple[Experiment, Frozen, str]:
    row = db.execute(
        "SELECT request_key,body,frozen,digest,state FROM experiments WHERE id=?", (identity,)
    ).fetchone()
    if not row:
        raise InputError("unknown_experiment", "Experiment not found")
    try:
        key, body, data, digest, state = row
        if digest != _digest(identity, key, body, data):
            raise ValueError
        job = Experiment.model_validate_json(body)
        frozen = Frozen.model_validate_json(data)
        if (
            job.experiment_id != identity
            or job.plan != frozen.plan
            or state != job.status
            or (job.result and not job.result.matches(frozen.timing))
        ):
            raise ValueError
        return job, frozen, key
    except (TypeError, ValueError) as exc:
        raise StoreError(
            "corrupt_experiment", "Experiment input or history is inconsistent"
        ) from exc


_PENDING = "state IN ('queued','interrupted','running','cancelling')"


class ExperimentStore:
    def __init__(self, path: Path):
        if str(path).startswith(("//", "\\\\")) or path.is_symlink() or path.is_junction():
            raise StoreError("invalid_database", "Choose a local experiment ledger")
        self.path = path.resolve()

    @contextmanager
    def _transaction(
        self, *, write: bool = False, create: bool = False
    ) -> Generator[sqlite3.Connection]:
        if not create and not self.path.is_file():
            raise StoreError("missing_database", "Experiment ledger not found")
        mode = "rwc" if create else "rw" if write else "ro"
        try:
            with closing(
                sqlite3.connect(
                    self.path.as_uri() + "?mode=" + mode, uri=True, timeout=1, isolation_level=None
                )
            ) as db:
                db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1024 * 1024)
                db.execute("PRAGMA trusted_schema=OFF")
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                app = db.execute("PRAGMA application_id").fetchone()[0]
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if (
                    create
                    and not app
                    and not version
                    and not db.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone()
                ):
                    db.execute(_SCHEMA)
                    db.execute("CREATE INDEX by_state ON experiments(state)")
                    db.execute(
                        "CREATE UNIQUE INDEX one_worker ON experiments((1)) WHERE state IN ('running','cancelling')"
                    )
                    db.execute(f"PRAGMA application_id={_APP_ID}")
                    db.execute("PRAGMA user_version=1")
                elif (app, version) != (_APP_ID, 1):
                    raise StoreError("invalid_database", "Use a dedicated v1 experiment ledger")
                yield db
                db.commit()
        except sqlite3.Error as exc:
            if getattr(exc, "sqlite_errorcode", None) in (
                sqlite3.SQLITE_BUSY,
                sqlite3.SQLITE_LOCKED,
            ):
                raise StoreError("busy", "Experiment ledger is busy") from exc
            raise StoreError("storage_error", "Could not access experiment ledger") from exc

    def owner(self) -> AbstractContextManager[None]:
        if not self.path.is_file():
            raise StoreError("missing_database", "Experiment ledger not found")
        return service_lock(self.path)

    def admit(self, key: str, data: Frozen, job: Experiment) -> Experiment:
        if not re.fullmatch("[A-Za-z0-9][A-Za-z0-9._-]{0,95}", key):
            raise InputError("invalid_key", "Use a short alphanumeric request key")
        with self._transaction(write=True, create=True) as db:
            row = db.execute("SELECT id FROM experiments WHERE request_key=?", (key,)).fetchone()
            if row:
                prior = _load(db, row[0])[0]
                if prior.plan != data.plan:
                    raise InputError("key_conflict", "Request key is bound to another plan")
                return prior
            if (
                db.execute("SELECT count(*) FROM experiments WHERE " + _PENDING).fetchone()[0]
                >= _MAX_PENDING
            ):
                raise StoreError("queue_full", "Complete or cancel pending experiments")
            body, frozen = job.model_dump_json(), data.model_dump_json()
            db.execute(
                "INSERT INTO experiments VALUES (?,?,?,?,?,'queued')",
                (
                    job.experiment_id,
                    key,
                    frozen,
                    body,
                    _digest(job.experiment_id, key, body, frozen),
                ),
            )
            return job

    def read(self, identity: str) -> tuple[Experiment, Frozen]:
        with self._transaction() as db:
            job, frozen, _ = _load(db, identity)
            return job, frozen

    def pending(self) -> tuple[Experiment, ...]:
        with self._transaction() as db:
            rows = db.execute(
                "SELECT id FROM experiments WHERE " + _PENDING + " ORDER BY rowid LIMIT 64"
            )
            return tuple(_load(db, r[0])[0] for r in rows)

    def recent(self, case_id: str, run_id: str) -> tuple[Experiment, ...]:
        """Keep all open entries discoverable even after many later completions."""
        if not self.path.exists():
            return ()
        with self._transaction() as db:
            rows = db.execute(
                """WITH scoped AS (
                       SELECT id, rowid AS n, state IN ('queued','interrupted','running','cancelling') AS pending
                       FROM experiments WHERE json_extract(body,'$.plan.request.case_id')=?
                       AND json_extract(body,'$.plan.request.run_id')=?
                   )
                   SELECT id FROM scoped WHERE pending OR n IN (SELECT n FROM scoped ORDER BY n DESC LIMIT 20)
                   ORDER BY n DESC""",
                (case_id, run_id),
            )
            return tuple(_load(db, r[0])[0] for r in rows)

    def change(self, identity: str, update: Callable[[Experiment], Experiment]) -> Experiment:
        with self._transaction(write=True) as db:
            job, frozen, key = _load(db, identity)
            new = update(job)
            if job == new:
                return job
            if (
                new.status in ("running", "cancelling")
                and db.execute(
                    "SELECT id FROM experiments WHERE state IN ('running','cancelling') AND id!=?",
                    (identity,),
                ).fetchone()
            ):
                raise StoreError("busy", "Recover the previous experiment before dispatch")
            body = new.model_dump_json()
            db.execute(
                "UPDATE experiments SET body=?,digest=?,state=? WHERE id=?",
                (
                    body,
                    _digest(identity, key, body, frozen.model_dump_json()),
                    new.status,
                    identity,
                ),
            )
            return new
