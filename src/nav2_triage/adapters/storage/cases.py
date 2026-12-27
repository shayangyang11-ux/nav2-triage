"""Transactional case history. Material and run links are inserted, never replaced."""

import sqlite3

from nav2_triage.adapters.storage.schema import JOB_VERSION, SERVICE_VERSION
from nav2_triage.adapters.storage.sqlite import SQLiteStore, read_run
from nav2_triage.application.ports import InputError
from nav2_triage.application.storage import StoreError
from nav2_triage.domain.cases import (
    Case,
    CaseList,
    CaseSummary,
    Handoff,
    Material,
    Review,
    Revision,
    RunLink,
    workflow,
)


def _check_run(
    db: sqlite3.Connection, run_id: str, material: Material, *, allow_open: bool = False
) -> None:
    saved = read_run(db, run_id)
    if saved.progress and not allow_open:
        raise InputError("run_incomplete", "Finish or cancel the historical run before linking")
    if (saved.incident_id, saved.input_sha256, saved.recording_sha256) != (
        material.incident_id,
        material.input_sha256,
        material.recording_sha256,
    ):
        raise InputError("run_mismatch", "Run input does not match the selected revision")


def ensure_idle(db: sqlite3.Connection, case_id: str) -> None:
    if db.execute(
        """SELECT 1 FROM jobs j LEFT JOIN runs r ON r.run_id=j.reserved_id
        WHERE j.case_id=? AND (j.status IN ('queued','preflight','running') OR r.status='open')""",
        (case_id,),
    ).fetchone():
        raise InputError("case_busy", "Resume or cancel the existing job first")


def completed(db: sqlite3.Connection, case_id: str) -> tuple[str, ...]:
    return tuple(
        row[0]
        for row in db.execute(
            """SELECT cr.run_id FROM case_runs cr JOIN runs r USING(run_id) JOIN revisions v USING(revision_id)
        WHERE v.case_id=? AND r.status='completed' ORDER BY cr.version""",
            (case_id,),
        )
    )


def load_case(db: sqlite3.Connection, case_id: str) -> Case:
    row = db.execute("SELECT title,version FROM cases WHERE case_id=?", (case_id,)).fetchone()
    if not row:
        raise InputError("unknown_case", "Case ID not found")
    revisions: list[Revision] = []
    try:
        reviews: list[Review] = []
        handoffs: dict[str, Handoff] = {}
        if db.execute("PRAGMA user_version").fetchone()[0] >= SERVICE_VERSION:
            for v, rid, run, body in db.execute(
                "SELECT version,revision_id,run_id,body FROM reviews WHERE case_id=? ORDER BY version",
                (case_id,),
            ):
                entry = Review.model_validate_json(body)
                if (v, rid, run) != (entry.version, entry.revision_id, entry.run_id):
                    raise ValueError("Review binding mismatch")
                reviews.append(entry)
            handoffs = {
                rid: Handoff.model_validate_json(body)
                for rid, body in db.execute(
                    "SELECT revision_id,body FROM handoffs JOIN revisions USING(revision_id) WHERE case_id=?",
                    (case_id,),
                )
            }
        for (
            rid,
            ordinal,
            parent,
            source,
            relation,
            reason,
            created,
            version,
            bundle,
            body,
        ) in db.execute(
            """SELECT revision_id,ordinal,parent_revision_id,source_run_id,relation,reason,
                      created_utc,version,bundle_id,material
               FROM revisions WHERE case_id=? ORDER BY ordinal""",
            (case_id,),
        ):
            material = Material.model_validate_json(body)
            if bundle != material.bundle_id:
                raise ValueError("Bundle mismatch")
            links = tuple(
                RunLink(run_id=r, linked_utc=t, version=v)
                for r, t, v in db.execute(
                    "SELECT run_id,linked_utc,version FROM case_runs WHERE revision_id=? ORDER BY version",
                    (rid,),
                )
            )
            revisions.append(
                Revision(
                    revision_id=rid,
                    ordinal=ordinal,
                    parent_revision_id=parent,
                    source_run_id=source,
                    relation=relation,
                    reason=reason,
                    created_utc=created,
                    version=version,
                    material=material,
                    runs=links,
                    handoff=handoffs.get(rid),
                )
            )
        return Case(
            case_id=case_id,
            title=row[0],
            version=row[1],
            revisions=tuple(revisions),
            reviews=tuple(reviews),
        )
    except ValueError as exc:
        raise StoreError("corrupt_case", "Stored case lineage is inconsistent") from exc


class CaseStore(SQLiteStore):
    workbench = True

    def get(self, case_id: str) -> Case:
        with self._transaction() as db:
            return load_case(db, case_id)

    def check_link(self, run_id: str, material: Material) -> None:
        with self._transaction() as db:
            _check_run(db, run_id, material)
            if db.execute("SELECT 1 FROM case_runs WHERE run_id=?", (run_id,)).fetchone():
                raise InputError("already_linked", "Run already belongs to a revision")

    def verify_links(self, case: Case) -> None:
        with self._transaction() as db:
            for revision in case.revisions:
                for link in revision.runs:
                    _check_run(db, link.run_id, revision.material, allow_open=True)

    def recent(self, limit: int) -> CaseList:
        if not 1 <= limit <= 500:
            raise InputError("invalid_limit", "Expected a limit between 1 and 500")
        with self._transaction() as db:
            review_sql = "NULL"
            if db.execute("PRAGMA user_version").fetchone()[0] >= SERVICE_VERSION:
                review_sql = "(SELECT body FROM reviews WHERE case_id=c.case_id ORDER BY version DESC LIMIT 1)"
            rows = db.execute(
                f"""SELECT c.case_id,c.title,c.version,r.ordinal,c.updated_utc,r.material,
                (SELECT cr.run_id FROM case_runs cr JOIN runs l USING(run_id)
                WHERE cr.revision_id=r.revision_id AND l.status='completed' ORDER BY cr.version DESC LIMIT 1),
                {review_sql} FROM cases c JOIN revisions r ON r.case_id=c.case_id
                AND r.ordinal=(SELECT max(ordinal) FROM revisions WHERE case_id=c.case_id)
                ORDER BY c.updated_utc DESC,c.rowid DESC LIMIT ?""",
                (limit,),
            )
            return CaseList(
                cases=tuple(
                    CaseSummary(
                        case_id=i,
                        title=t,
                        version=v,
                        revisions=n,
                        updated_utc=u,
                        device_id=Material.model_validate_json(material).device_id,
                        workflow=workflow(
                            selected, Review.model_validate_json(review) if review else None
                        ),
                    )
                    for i, t, v, n, u, material, selected, review in rows
                )
            )

    def commit(self, case: Case, revision: Revision) -> None:
        creating = revision.version == case.version
        updated = revision.created_utc if creating else revision.runs[-1].linked_utc
        with self._transaction(write=True) as db:
            if db.execute("PRAGMA user_version").fetchone()[0] >= JOB_VERSION:
                ensure_idle(db, case.case_id)
                if case.version > 1:
                    current = load_case(db, case.case_id)
                    if (
                        creating
                        and current.reviews
                        and current.reviews[-1].action == "collect"
                        and not revision.handoff
                    ):
                        eligible = set(completed(db, case.case_id))
                        selected = next(
                            (
                                link.run_id
                                for link in reversed(current.revisions[-1].runs)
                                if link.run_id in eligible
                            ),
                            None,
                        )
                        if current.workflow(selected) == "collect":
                            raise InputError(
                                "handoff_required",
                                "Assess the pending collection request in the workbench",
                            )
                    if current.reviews and current.reviews[-1].action == "close":
                        raise InputError("case_closed", "Reopen this case first")
            if case.version == 1:
                db.execute(
                    "INSERT INTO cases VALUES(?,?,?,?)", (case.case_id, case.title, 1, updated)
                )
            else:
                changed = db.execute(
                    "UPDATE cases SET updated_utc=?,version=? WHERE case_id=? AND version=?",
                    (updated, case.version, case.case_id, case.version - 1),
                )
                if not changed.rowcount:
                    raise InputError("stale_case", "Case changed during import")
            if creating:
                db.execute(
                    """INSERT INTO revisions VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        revision.revision_id,
                        case.case_id,
                        revision.ordinal,
                        revision.parent_revision_id,
                        revision.source_run_id,
                        revision.relation,
                        revision.reason,
                        revision.created_utc,
                        revision.version,
                        revision.material.bundle_id,
                        revision.material.model_dump_json(),
                    ),
                )
                if revision.handoff:
                    db.execute(
                        "INSERT INTO handoffs VALUES(?,?)",
                        (revision.revision_id, revision.handoff.model_dump_json()),
                    )
            for link in revision.runs:
                if link.version != case.version:
                    continue
                _check_run(db, link.run_id, revision.material)
                if db.execute("SELECT 1 FROM case_runs WHERE run_id=?", (link.run_id,)).fetchone():
                    raise InputError("already_linked", "Run already belongs to a revision")
                db.execute(
                    "INSERT INTO case_runs VALUES (?,?,?,?)",
                    (link.run_id, revision.revision_id, link.linked_utc, link.version),
                )
            if load_case(db, case.case_id) != case:
                raise StoreError("corrupt_case", "Case commit failed consistency check")
