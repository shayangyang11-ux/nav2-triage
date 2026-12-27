"""Durable queue and idempotent local commands, serialized by short write transactions."""

import hashlib
import json
import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from uuid import uuid4

from nav2_triage.adapters.storage.cases import CaseStore, completed, ensure_idle, load_case
from nav2_triage.adapters.storage.job_runs import BoundStore, now
from nav2_triage.adapters.storage.schema import SERVICE_VERSION
from nav2_triage.adapters.storage.service_schema import backup_workspace, prepare, service_lock
from nav2_triage.adapters.storage.sqlite import read_run
from nav2_triage.application.ports import InputError
from nav2_triage.application.storage import StoreError
from nav2_triage.application.workbench.contracts import Limits
from nav2_triage.application.workbench.jobs import (
    Detail,
    Dispatch,
    EventPage,
    Job,
    JobList,
    Operation,
    Snapshot,
)
from nav2_triage.domain.cases import Review

_ACTIVE = ("queued", "preflight", "running")


def _job(db: sqlite3.Connection, job_id: str) -> Job:
    row = db.execute(
        """SELECT case_id,revision_id,operation,status,run_id,limits_json,
                       created_utc,updated_utc,error_code FROM jobs WHERE job_id=?""",
        (job_id,),
    ).fetchone()
    if not row:
        raise InputError("unknown_job", "Job not found")
    return Job(
        job_id=job_id,
        case_id=row[0],
        revision_id=row[1],
        operation=row[2],
        status=row[3],
        run_id=row[4],
        limits=Limits.model_validate_json(row[5]),
        created_utc=row[6],
        updated_utc=row[7],
        error_code=row[8],
    )


def _digest(*fields: object) -> str:
    return hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()


def _replay(db: sqlite3.Connection, key: str, digest: str) -> Job | None:
    row = db.execute("SELECT digest,job_id FROM commands WHERE request_key=?", (key,)).fetchone()
    if not row:
        return None
    if digest != row[0]:
        raise InputError("key_conflict", "Idempotency key was used for a different request")
    return _job(db, row[1])


def _binding(db: sqlite3.Connection, run_id: str) -> tuple[str, str]:
    row = db.execute(
        """SELECT r.case_id,r.revision_id FROM case_runs cr
                   JOIN revisions r USING(revision_id) WHERE cr.run_id=?""",
        (run_id,),
    ).fetchone()
    if not row:
        raise InputError("unknown_run", "Run is not bound to a case")
    return row[0], row[1]


class JobStore(CaseStore):
    @contextmanager
    def owner(self, upgrade: bool) -> Generator[None]:
        with service_lock(self.path):
            fresh = not self.path.exists()
            with self.writer(create=fresh):
                with self._transaction() as db:
                    version = db.execute("PRAGMA user_version").fetchone()[0]
                    install = version != SERVICE_VERSION
                    if install and not fresh:
                        if not upgrade:
                            raise StoreError(
                                "migration_required",
                                "Run serve --upgrade once to back up and upgrade this workspace",
                            )
                        backup_workspace(db, self.path, version)
                with self._transaction(write=True) as db:
                    prepare(db, install=install)
            yield

    def bound(self, job_id: str | None) -> BoundStore:
        store = BoundStore(self.path)
        store.job_id = job_id
        return store

    def get_job(self, job_id: str) -> Job:
        with self._transaction() as db:
            return _job(db, job_id)

    def recent_jobs(self, case_id: str | None, limit: int) -> JobList:
        with self._transaction() as db:
            rows = db.execute(
                """SELECT job_id FROM jobs WHERE (? IS NULL OR case_id=?)
                       ORDER BY rowid DESC LIMIT ?""",
                (case_id, case_id, limit),
            )
            return JobList(jobs=tuple(_job(db, r[0]) for r in rows))

    def detail(self, case_id: str) -> Detail:
        with self._transaction() as db:
            case = load_case(db, case_id)
            revision = case.revisions[-1].revision_id
            last = db.execute(
                """SELECT job_id FROM jobs WHERE case_id=? ORDER BY rowid DESC LIMIT 1""",
                (case_id,),
            ).fetchone()
            selected = db.execute(
                """SELECT cr.run_id FROM case_runs cr JOIN runs r USING(run_id)
                   WHERE cr.revision_id=? AND r.status='completed' ORDER BY cr.version DESC LIMIT 1""",
                (revision,),
            ).fetchone()
            return Detail(
                case=case,
                current_revision_id=revision,
                completed_runs=completed(db, case_id),
                workflow=case.workflow(selected[0] if selected else None),
                selected_run_id=selected[0] if selected else None,
                latest_job=_job(db, last[0]) if last else None,
            )

    def review(
        self, case_id: str, key: str, digest: str, entry: Review | None = None
    ) -> Review | None:
        with self._transaction(write=entry is not None) as db:
            row = db.execute(
                "SELECT digest,body FROM reviews WHERE request_key=?", (key,)
            ).fetchone()
            if row:
                if digest != row[0]:
                    raise InputError("key_conflict", "Review request changed")
                return Review.model_validate_json(row[1])
            if entry is None:
                return None
            case = load_case(db, case_id)
            if case.version + 1 != entry.version:
                raise InputError("stale_case", "Check the latest decision")
            ensure_idle(db, case_id)
            revision = case.revisions[-1]
            eligible = set(completed(db, case_id))
            selected = next(
                (link.run_id for link in reversed(revision.runs) if link.run_id in eligible), None
            )
            if entry.run_id != selected or entry.revision_id != revision.revision_id:
                raise InputError("historical_revision", "Review the current investigation")
            db.execute(
                "INSERT INTO reviews VALUES(?,?,?,?,?,?,?)",
                (
                    case_id,
                    entry.version,
                    entry.revision_id,
                    entry.run_id,
                    entry.model_dump_json(),
                    key,
                    digest,
                ),
            )
            db.execute(
                "UPDATE cases SET version=?,updated_utc=? WHERE case_id=?",
                (entry.version, entry.created_utc, case_id),
            )
            return load_case(db, case_id).reviews[-1]

    def admit(
        self, operation: Operation, target: str, version: int, key: str, limits: Limits | None
    ) -> Job:
        digest = _digest(operation, target, version, limits.model_dump() if limits else None)
        with self._transaction(write=True) as db:
            if existing := _replay(db, key, digest):
                return existing
            if operation == "start":
                row = db.execute(
                    "SELECT case_id FROM revisions WHERE revision_id=?", (target,)
                ).fetchone()
                if not row:
                    raise InputError("unknown_revision", "Revision not found")
                cid, revision = row[0], target
                rid = uuid4().hex
                budget = limits or Limits()
            else:
                cid, revision = _binding(db, target)
                saved = read_run(db, target)
                if limits is not None or not saved.progress:
                    raise InputError(
                        "not_resumable",
                        "Only interrupted runs with their original limits can resume",
                    )
                rid = target
                budget = saved.journal.limits
            case = load_case(db, cid)
            if case.version != version:
                raise InputError("stale_case", "Refresh the case version")
            if case.reviews and case.reviews[-1].action == "close":
                raise InputError("case_closed", "Reopen this case first")
            if case.revisions[-1].revision_id != revision:
                raise InputError("historical_revision", "Only the current revision can run")
            if db.execute(
                """SELECT 1 FROM jobs WHERE case_id=? AND status IN ('queued','preflight','running')""",
                (cid,),
            ).fetchone():
                raise InputError("case_busy", "A job is already pending for this case")
            opened = db.execute(
                """SELECT j.run_id FROM jobs j JOIN runs r USING(run_id)
                WHERE j.case_id=? AND r.status='open' LIMIT 1""",
                (cid,),
            ).fetchone()
            if operation == "start" and opened:
                raise InputError("case_busy", "Resume or cancel the interrupted job first")
            if operation == "resume" and (not opened or opened[0] != rid):
                raise InputError("not_resumable", "Expected an interrupted managed run")
            job_id = uuid4().hex
            stamp = now()
            db.execute(
                """INSERT INTO jobs(job_id,case_id,revision_id,operation,reserved_id,run_id,
                status,limits_json,created_utc,updated_utc) VALUES(?,?,?,?,?,?,'queued',?,?,?)""",
                (
                    job_id,
                    cid,
                    revision,
                    operation,
                    rid,
                    None if operation == "start" else rid,
                    budget.model_dump_json(),
                    stamp,
                    stamp,
                ),
            )
            db.execute("INSERT INTO commands VALUES(?,?,?)", (key, digest, job_id))
            return _job(db, job_id)

    def claim(self) -> Dispatch | None:
        with self._transaction(write=True) as db:
            row = db.execute(
                "SELECT job_id,reserved_id FROM jobs WHERE status='queued' ORDER BY rowid LIMIT 1"
            ).fetchone()
            if not row:
                return None
            db.execute(
                "UPDATE jobs SET status='preflight',updated_utc=? WHERE job_id=?", (now(), row[0])
            )
            return Dispatch(job=_job(db, row[0]), reserved_id=row[1])

    def stop_job(self, job_id: str, code: str) -> None:
        with self._transaction(write=True) as db:
            db.execute(
                """UPDATE jobs SET status=CASE WHEN run_id IS NULL THEN 'failed' ELSE 'interrupted' END,
                       error_code=?,updated_utc=? WHERE job_id=? AND status IN ('preflight','running')""",
                (code, now(), job_id),
            )

    def cancel_job(self, job_id: str, key: str) -> Job:
        digest = _digest("cancel", job_id)
        with self._transaction(write=True) as db:
            if prior := _replay(db, key, digest):
                return prior
            job = _job(db, job_id)
            if job.status in _ACTIVE or job.status == "interrupted":
                if job.run_id is None:
                    db.execute(
                        "UPDATE jobs SET status='cancelled',updated_utc=? WHERE job_id=?",
                        (now(), job_id),
                    )
                else:
                    latest = db.execute(
                        "SELECT job_id FROM jobs WHERE run_id=? ORDER BY rowid DESC LIMIT 1",
                        (job.run_id,),
                    ).fetchone()
                    if latest[0] != job_id:
                        raise InputError("superseded_job", "Cancel the latest attempt instead")
                    saved = read_run(db, job.run_id)
                    if saved.progress:
                        self.bound(job_id).seal_cancelled(db, saved)
            db.execute("INSERT INTO commands VALUES(?,?,?)", (key, digest, job_id))
            return _job(db, job_id)

    def snapshot(self, run_id: str) -> Snapshot:
        with self._transaction() as db:
            cid, revision = _binding(db, run_id)
            saved = read_run(db, run_id)
            journal = saved.journal
            return Snapshot(
                run_id=run_id,
                case_id=cid,
                revision_id=revision,
                status=saved.result.trace.status if saved.result else "open",
                seq=len(journal.events),
                limits=journal.limits,
                metrics=journal.metrics,
                events=journal.events,
                decision=saved.result.decision if saved.result else None,
            )

    def events(self, run_id: str, after: int) -> EventPage:
        with self._transaction() as db:
            row = db.execute(
                """SELECT seq,status,(SELECT j.status FROM jobs j WHERE j.run_id=runs.run_id
                    ORDER BY j.rowid DESC LIMIT 1) FROM runs JOIN case_runs USING(run_id)
                WHERE run_id=?""",
                (run_id,),
            ).fetchone()
            if not row:
                raise InputError("unknown_run", "Run is not bound to a case")
            if not 0 <= after <= row[0]:
                raise InputError("invalid_cursor", "Read the run snapshot again")
            # Idle heartbeats need only the cursor. Before publishing data, verify the
            # bounded journal and its SQLite projections in this same read transaction.
            end = min(row[0], after + 32)
            items = read_run(db, run_id).journal.events[after:end] if end > after else ()
            if tuple(e.seq for e in items) != tuple(range(after + 1, end + 1)):
                raise StoreError("corrupt_history", "Event sequence gap")
            if end == row[0]:
                if row[1] != "open":
                    return items, "terminal"
                if row[2] == "interrupted":
                    return items, "interrupted"
            return items, "open"
