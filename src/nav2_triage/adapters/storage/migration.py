"""Take a consistent read-only backup and publish a verified v2 copy without replacement."""

import os
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from nav2_triage.adapters.storage.schema import check_legacy_layout, install_cases
from nav2_triage.adapters.storage.sqlite import SQLiteStore, read_run
from nav2_triage.application.ports import InputError
from nav2_triage.application.storage import StoreError
from nav2_triage.domain.cases import Migration


def _check(db: sqlite3.Connection) -> Migration:
    if (
        db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]
        or db.execute("PRAGMA foreign_key_check").fetchone()
    ):
        raise StoreError("corrupt_history", "Database integrity checks failed")
    return Migration(
        runs=db.execute("SELECT count(*) FROM runs").fetchone()[0],
        events=db.execute("SELECT count(*) FROM events").fetchone()[0],
        calls=db.execute("SELECT count(*) FROM calls").fetchone()[0],
        evidence=db.execute("SELECT count(*) FROM evidence").fetchone()[0],
    )


class LegacyStore(SQLiteStore):
    def migrate(self, destination: Path) -> Migration:
        target = SQLiteStore(destination).path
        if destination.is_symlink() or any(
            Path(str(target) + suffix).exists()
            for suffix in ("", "-wal", "-shm", "-journal", ".writer", ".assets")
        ):
            raise InputError("destination_exists", "Use a new workspace path")
        with TemporaryDirectory(dir=target.parent) as scratch:
            temp = Path(scratch) / "workbench.sqlite"
            with closing(sqlite3.connect(temp)) as copy:
                with self._transaction() as source:
                    if source.execute("PRAGMA user_version").fetchone()[0] != 1:
                        raise StoreError("unsupported_database", "Migration requires a v1 source")
                    check_legacy_layout(source)
                    counts = _check(source)
                    source.backup(copy)
                try:
                    copy.execute("PRAGMA trusted_schema=OFF")
                    copy.execute("PRAGMA foreign_keys=ON")
                    copy.execute("PRAGMA journal_mode=DELETE")
                    copy.execute("BEGIN IMMEDIATE")
                    install_cases(copy)
                    if _check(copy) != counts:
                        raise StoreError("corrupt_history", "Row counts changed during migration")
                    for (run_id,) in copy.execute("SELECT run_id FROM runs"):
                        read_run(copy, run_id)
                    copy.commit()
                except sqlite3.Error as exc:
                    raise StoreError(
                        "migration_failed", "Failed to verify the migrated copy"
                    ) from exc
            # Both paths are on the same volume. A competing creator cannot be overwritten.
            try:
                if os.name == "nt":
                    # Windows rename is no-replace and also works without hard-link privileges.
                    temp.rename(target)
                else:
                    os.link(temp, target)
            except FileExistsError as exc:
                raise InputError("destination_exists", "Destination already exists") from exc
            return counts
