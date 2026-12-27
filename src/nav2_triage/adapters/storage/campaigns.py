"""Append-only checkpoints. One owned workbench, short compare-and-swap transactions."""

import sqlite3
from contextlib import closing
from pathlib import Path

from nav2_triage.application.experiments.campaign import Campaign
from nav2_triage.application.ports import InputError


class CampaignStore:
    def __init__(self, path: Path):
        self.path = path

    def initialize(self) -> None:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS checkpoints(
                experiment TEXT NOT NULL, revision INTEGER NOT NULL, state TEXT NOT NULL,
                body TEXT NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY(experiment,revision))""")

    def read(self, identity: str) -> Campaign | None:
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute(
                "SELECT body FROM checkpoints WHERE experiment=? ORDER BY revision DESC LIMIT 1",
                (identity,),
            ).fetchone()
            if row is None:
                return None
            result = Campaign.model_validate_json(row[0])
            if result.plan.basis.experiment_id != identity:
                raise InputError("invalid_output", "Experiment link mismatch")
            return result

    def active(self) -> list[Campaign]:
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute("""SELECT c.body FROM checkpoints c
                JOIN (SELECT experiment,MAX(revision) AS revision FROM checkpoints GROUP BY experiment)
                USING(experiment,revision)
                WHERE state NOT IN ('cancelled','completed','failed','needs_evidence') ORDER BY c.rowid""")
            return [Campaign.model_validate_json(row[0]) for row in rows]

    def append(self, job: Campaign) -> None:
        identity = job.plan.basis.experiment_id
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute(
                "SELECT COALESCE(MAX(revision),0) FROM checkpoints WHERE experiment=?", (identity,)
            ).fetchone()[0]
            if current + 1 != job.sequence:
                raise InputError("stale_experiment", "Refresh the campaign")
            db.execute(
                "INSERT INTO checkpoints(experiment,revision,state,body) VALUES(?,?,?,?)",
                (identity, job.sequence, job.state, job.model_dump_json()),
            )
