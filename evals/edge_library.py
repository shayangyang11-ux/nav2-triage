"""Immutable timing samples and append-only review revisions for the local workstation."""

import json
import sqlite3
from contextlib import closing, contextmanager
from hashlib import sha256
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.evidence import Digest, RunId

Alias = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}$")]
Kind = Literal["arrival_gap", "header_repeated"]


class Sample(Contract):
    recording: Digest
    archive: Digest
    device: Alias
    origin: Literal["lab", "field", "simulation"]
    case: RunId | None
    revision: RunId | None
    length_ms: int = Field(ge=1, le=3_600_000)
    frames: tuple[tuple[int, int], ...] = Field(min_length=1, max_length=150_000)
    odometry: tuple[int, ...] = Field(min_length=1, max_length=300_000)
    limitations: tuple[Alias, ...] = ()

    @model_validator(mode="after")
    def clocks(self) -> Self:
        for track in ((t for t, _ in self.frames), self.odometry):
            last = 0
            for t in track:
                if not last <= t < self.length_ms:
                    raise ValueError("Time outside recording or out of order")
                last = t
        if self.origin != "simulation" and not (self.case and self.revision):
            raise ValueError("Missing station reference")
        return self

    @property
    def trace(self):
        # Remove absolute clock offsets before checking for copies of the same sensor history.
        initial = next((stamp for _, stamp in self.frames if stamp), 0)
        start = min(self.frames[0][0], self.odometry[0])
        return sha256(
            json.dumps(
                [
                    [(t - start, stamp - initial if stamp else None) for t, stamp in self.frames],
                    [t - start for t in self.odometry],
                ]
            ).encode()
        ).hexdigest()


class Event(Contract):
    kind: Kind
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)


class Review(Contract):
    schema_version: Literal["edge-review/v1"] = "edge-review/v1"
    sample: Digest
    previous: Digest | None
    reviewer: Alias
    reference: Alias
    verdict: Literal["events", "clean", "uncertain"]
    events: tuple[Event, ...] = Field(max_length=128)

    def check(self, sample, head):
        if self.sample != fingerprint(sample) or self.previous != head:
            raise ValueError("Wrong recording or stale review. Reopen the annotation page.")
        if (self.verdict == "events") != bool(self.events):
            raise ValueError("Verdict conflicts with labels")
        last = 0
        for e in self.events:
            if not last <= e.start_ms < e.end_ms <= sample.length_ms:
                raise ValueError("Overlapping or invalid interval")
            last = e.end_ms


def fingerprint(doc):
    return sha256(doc.model_dump_json().encode()).hexdigest()


@contextmanager
def transaction(path, *, create=False, write=False):
    if not create and not path.is_file():
        raise ValueError("Library not found")
    with closing(sqlite3.connect(path, timeout=5)) as db, db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        if create:
            db.execute("""CREATE TABLE IF NOT EXISTS samples(
                id TEXT PRIMARY KEY, recording TEXT UNIQUE, trace TEXT UNIQUE, payload TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS reviews(
                sample TEXT REFERENCES samples(id), ordinal INTEGER, digest TEXT UNIQUE,
                payload TEXT NOT NULL, PRIMARY KEY(sample,ordinal))""")
        yield db


def add(path, sample):
    key = fingerprint(sample)
    with transaction(path, create=True, write=True) as db:
        if db.execute(
            "SELECT 1 FROM samples WHERE recording=? OR trace=?", (sample.recording, sample.trace)
        ).fetchone():
            raise ValueError("Duplicate recording or timing trace")
        db.execute(
            "INSERT INTO samples VALUES (?,?,?,?)",
            (key, sample.recording, sample.trace, sample.model_dump_json()),
        )
    return key


def load(db, key):
    row = db.execute("SELECT payload,recording,trace FROM samples WHERE id=?", (key,)).fetchone()
    if not row:
        raise ValueError("Unknown sample")
    sample = Sample.model_validate_json(row[0])
    if fingerprint(sample) != key or sample.recording != row[1] or sample.trace != row[2]:
        raise ValueError("Sample changed")
    history = []
    head = None
    for ordinal, digest, data in db.execute(
        "SELECT ordinal,digest,payload FROM reviews WHERE sample=? ORDER BY ordinal", (key,)
    ):
        review = Review.model_validate_json(data)
        review.check(sample, head)
        if ordinal != len(history) + 1 or fingerprint(review) != digest:
            raise ValueError("Review history changed")
        history.append(review)
        head = digest
    return sample, history


def append(path, review):
    with transaction(path, write=True) as db:
        sample, history = load(db, review.sample)
        if sample.origin == "simulation":
            raise ValueError("Simulation labels are fixed by the injection schedule")
        review.check(sample, fingerprint(history[-1]) if history else None)
        db.execute(
            "INSERT INTO reviews VALUES (?,?,?,?)",
            (review.sample, len(history) + 1, fingerprint(review), review.model_dump_json()),
        )
    return fingerprint(review)


def snapshot(path):
    with transaction(path) as db:
        for (key,) in db.execute("SELECT id FROM samples ORDER BY id"):
            sample, history = load(db, key)
            yield sample, history[-1] if history else None
