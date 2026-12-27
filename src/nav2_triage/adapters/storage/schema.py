"""Run-only v1 and opt-in workbench v2. Never upgrade a database on open."""

import sqlite3

from nav2_triage.application.storage import StoreError

APPLICATION_ID = 0x4E543035
VERSION = 2
JOB_VERSION = 3
SERVICE_VERSION = 4
_DDL = (
    """CREATE TABLE runs (
       run_id TEXT PRIMARY KEY, incident_id TEXT NOT NULL,
       status TEXT NOT NULL CHECK(status IN ('open','completed','failed','cancelled')),
       seq INTEGER NOT NULL, updated_utc TEXT NOT NULL,
       body TEXT NOT NULL, digest TEXT NOT NULL) STRICT""",
    """CREATE TABLE events (
       run_id TEXT NOT NULL REFERENCES runs, seq INTEGER NOT NULL, kind TEXT NOT NULL,
       body TEXT NOT NULL, PRIMARY KEY(run_id,seq)) STRICT""",
    """CREATE TABLE calls (
       run_id TEXT NOT NULL REFERENCES runs, call_id TEXT NOT NULL, query_hash TEXT NOT NULL,
       attempts INTEGER NOT NULL, receipt TEXT, PRIMARY KEY(run_id,call_id)) STRICT""",
    """CREATE TABLE evidence (
       run_id TEXT NOT NULL REFERENCES runs, evidence_id TEXT NOT NULL,
       role TEXT NOT NULL, channel_id INTEGER NOT NULL, ordinal INTEGER NOT NULL, payload_sha256 TEXT NOT NULL,
       PRIMARY KEY(run_id,evidence_id), UNIQUE(run_id,channel_id,ordinal)) STRICT""",
    "CREATE INDEX recent_runs ON runs(updated_utc DESC)",
)


_CASES = (
    """CREATE TABLE cases (
       case_id TEXT PRIMARY KEY, title TEXT NOT NULL, version INTEGER NOT NULL CHECK(version>0),
       updated_utc TEXT NOT NULL) STRICT""",
    """CREATE TABLE revisions (
       revision_id TEXT PRIMARY KEY, case_id TEXT NOT NULL REFERENCES cases,
       ordinal INTEGER NOT NULL CHECK(ordinal>0), parent_revision_id TEXT,
       source_run_id TEXT, relation TEXT NOT NULL, reason TEXT NOT NULL, created_utc TEXT NOT NULL,
       version INTEGER NOT NULL, bundle_id TEXT NOT NULL, material TEXT NOT NULL,
       UNIQUE(case_id, ordinal), UNIQUE(case_id, bundle_id), UNIQUE(case_id, revision_id),
       FOREIGN KEY(case_id,parent_revision_id) REFERENCES revisions(case_id,revision_id),
       FOREIGN KEY(parent_revision_id,source_run_id) REFERENCES case_runs(revision_id,run_id)) STRICT""",
    """CREATE TABLE case_runs (
       run_id TEXT PRIMARY KEY REFERENCES runs, revision_id TEXT NOT NULL REFERENCES revisions,
       linked_utc TEXT NOT NULL, version INTEGER NOT NULL,
       UNIQUE(revision_id,run_id)) STRICT""",
    "CREATE INDEX recent_cases ON cases(updated_utc DESC)",
)


def install_cases(db: sqlite3.Connection) -> None:
    for statement in _CASES:
        db.execute(statement)
    db.execute(f"PRAGMA user_version={VERSION}")


def check_legacy_layout(db: sqlite3.Connection) -> None:
    actual = {row[0] for row in db.execute("SELECT sql FROM sqlite_schema WHERE sql IS NOT NULL")}
    if actual != set(_DDL):
        raise StoreError("unsupported_database", "Expected the original Nav2 Triage v1 layout")


def ensure_schema(db: sqlite3.Connection, *, create: bool = False, workbench: bool = False) -> None:
    app = db.execute("PRAGMA application_id").fetchone()[0]
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if app == APPLICATION_ID and version in (VERSION, JOB_VERSION, SERVICE_VERSION):
        return
    if (app, version) == (APPLICATION_ID, 1):
        if workbench:
            raise StoreError("migration_required", "Use case migrate to create a v2 copy")
        return
    if (
        create
        and app == 0
        and version == 0
        and not db.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone()
    ):
        for statement in _DDL:
            db.execute(statement)
        db.execute(f"PRAGMA application_id={APPLICATION_ID}")
        db.execute("PRAGMA user_version=1")
        if workbench:
            install_cases(db)
        return
    raise StoreError("unsupported_database", "Expected a Nav2 Triage v1, v2, v3 or v4 database")
