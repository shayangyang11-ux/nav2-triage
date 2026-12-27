"""Exclusive local service ownership and explicit v2/v3 -> v4 migration."""

import os
import sqlite3
from collections.abc import Generator
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from nav2_triage.adapters.storage.schema import JOB_VERSION, SERVICE_VERSION, VERSION
from nav2_triage.application.storage import StoreError

DDL = (
    """CREATE TABLE jobs (
        job_id TEXT PRIMARY KEY, case_id TEXT NOT NULL, revision_id TEXT NOT NULL,
        operation TEXT NOT NULL CHECK(operation IN ('start','resume')),
        reserved_id TEXT NOT NULL, run_id TEXT REFERENCES runs,
        status TEXT NOT NULL CHECK(status IN ('queued','preflight','running','interrupted','completed','failed','cancelled')),
        limits_json TEXT NOT NULL, created_utc TEXT NOT NULL, updated_utc TEXT NOT NULL,
        error_code TEXT, CHECK(run_id IS NULL OR run_id=reserved_id),
        FOREIGN KEY(case_id,revision_id) REFERENCES revisions(case_id,revision_id)) STRICT""",
    """CREATE UNIQUE INDEX active_case ON jobs(case_id)
        WHERE status IN ('queued','preflight','running')""",
    "CREATE UNIQUE INDEX reserved_run ON jobs(reserved_id) WHERE operation='start'",
    "CREATE INDEX job_history ON jobs(case_id)",
    "CREATE INDEX job_run ON jobs(run_id)",
    "CREATE INDEX pending_jobs ON jobs(status)",
    """CREATE TABLE commands (
        request_key TEXT PRIMARY KEY, digest TEXT NOT NULL, job_id TEXT NOT NULL REFERENCES jobs
    ) STRICT""",
)


REVIEW_DDL = (
    """CREATE TABLE reviews (
        case_id TEXT NOT NULL, version INTEGER NOT NULL,
        revision_id TEXT NOT NULL, run_id TEXT NOT NULL, body TEXT NOT NULL,
        request_key TEXT NOT NULL UNIQUE, digest TEXT NOT NULL,
        PRIMARY KEY(case_id,version),
        FOREIGN KEY(case_id,revision_id) REFERENCES revisions(case_id,revision_id),
        FOREIGN KEY(revision_id,run_id) REFERENCES case_runs(revision_id,run_id)
    ) STRICT""",
    """CREATE TABLE handoffs (
        revision_id TEXT PRIMARY KEY REFERENCES revisions, body TEXT NOT NULL
    ) STRICT""",
)


def backup_workspace(db: sqlite3.Connection, path: Path, version: int) -> None:
    backup = path.with_name(path.name + f".v{version}.bak")
    if backup.exists() or backup.is_symlink():
        raise StoreError("backup_exists", "Preserve the existing backup under another name first")
    with TemporaryDirectory(dir=path.parent) as scratch:
        temp = Path(scratch) / "backup.sqlite"
        with closing(sqlite3.connect(temp)) as target:
            db.backup(target)
            if (
                target.execute("PRAGMA integrity_check").fetchall() != [("ok",)]
                or target.execute("PRAGMA foreign_key_check").fetchone()
                or target.execute("PRAGMA user_version").fetchone()[0] != version
            ):
                raise StoreError("corrupt_history", "Cannot verify workspace backup")
        if os.name == "nt":
            temp.rename(backup)
        else:
            os.link(temp, backup)


def prepare(db: sqlite3.Connection, *, install: bool) -> None:
    if install:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version not in (VERSION, JOB_VERSION):
            raise StoreError("unsupported_database", "Expected a v2 or v3 workspace")
        for sql in (DDL if version == VERSION else ()) + REVIEW_DDL:
            db.execute(sql)
        db.execute(f"PRAGMA user_version={SERVICE_VERSION}")
    # Binding and sealing happen in the run transaction. Only unbound preflight is replayable.
    db.execute("""UPDATE jobs SET status='queued',updated_utc=strftime('%Y-%m-%dT%H:%M:%fZ','now')
                  WHERE status='preflight' AND run_id IS NULL""")
    db.execute("""UPDATE jobs SET status='interrupted',error_code='worker_lost',
                  updated_utc=strftime('%Y-%m-%dT%H:%M:%fZ','now')
                  WHERE status IN ('preflight','running') AND run_id IS NOT NULL""")


@contextmanager
def service_lock(path: Path) -> Generator[None]:
    try:
        lock = sqlite3.connect(str(path) + ".service", timeout=0, isolation_level=None)
    except sqlite3.Error as exc:
        raise StoreError("storage_error", "Cannot open local service lock") from exc
    with closing(lock):
        try:
            lock.execute("BEGIN EXCLUSIVE")
        except sqlite3.Error as exc:
            raise StoreError("busy", "Another service owns this workspace") from exc
        yield
