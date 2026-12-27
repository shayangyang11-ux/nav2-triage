"""Write job state and case/run binding inside the existing checkpoint transaction."""

import sqlite3
from datetime import UTC, datetime

from nav2_triage.adapters.storage.cases import load_case
from nav2_triage.adapters.storage.sqlite import SQLiteStore
from nav2_triage.application.storage import Evidence, Saved, StoreError


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


class BoundStore(SQLiteStore):
    workbench = True

    def seal_cancelled(self, db: sqlite3.Connection, saved: Saved) -> None:
        self._write(db, saved.cancel(), len(saved.journal.events), ())

    def _write(
        self,
        db: sqlite3.Connection,
        state: Saved,
        previous_seq: int,
        evidence: tuple[Evidence, ...],
    ) -> None:
        row = db.execute(
            """SELECT case_id,revision_id,status,reserved_id,run_id FROM jobs WHERE job_id=?""",
            (self.job_id,),
        ).fetchone()
        if row is None or row[3] != state.journal.run_id:
            raise StoreError("invalid_binding", "Run does not match job reservation")
        cid, revision, status, rid, bound = row
        if status not in ("preflight", "running") and not (
            state.status == "cancelled" and status in ("queued", "interrupted")
        ):
            raise StoreError("job_closed", "Job already closed")
        if (previous_seq == 0) != (bound is None):
            raise StoreError("invalid_binding", "Unexpected first checkpoint")
        super()._write(db, state, previous_seq, evidence)
        stamp = now()
        if bound is None:
            case = load_case(db, cid)
            latest = case.revisions[-1]
            if latest.revision_id != revision or latest.material.input_sha256 != state.input_sha256:
                raise StoreError("snapshot_changed", "Revision changed before binding")
            db.execute(
                "INSERT INTO case_runs VALUES(?,?,?,?)", (rid, revision, stamp, case.version + 1)
            )
            db.execute(
                "UPDATE cases SET version=version+1, updated_utc=? WHERE case_id=?", (stamp, cid)
            )
        if state.result:
            db.execute("UPDATE cases SET updated_utc=? WHERE case_id=?", (stamp, cid))
        db.execute(
            """UPDATE jobs SET status=?,run_id=?,updated_utc=?,error_code=? WHERE job_id=?""",
            (
                state.status if state.result else "running",
                rid,
                stamp,
                state.result.trace.reason if state.result and state.status == "failed" else None,
                self.job_id,
            ),
        )
