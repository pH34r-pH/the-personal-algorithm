"""SQLite event and recommendation store."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import shutil
import sqlite3
import tempfile
import threading
import time
import weakref
from contextlib import closing, contextmanager
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from .leased_snapshot import LeasedSnapshot, SnapshotUnavailable
from .models import (
    Candidate,
    Explanation,
    Impression,
    Interaction,
    PersonalEvent,
    Policy,
    RankedCandidate,
    ScoreContribution,
)
from .ranking_runs import RankingInput, RankingMember, RankingRun, replay_ranking_run
from .replay_source_use import ActivationReview, _source_time
from .serialization import candidate_from_dict, policy_from_dict, ranked_to_dict
from .snapshot_validation import validate_snapshot

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS candidates (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    source_id TEXT NOT NULL,
    canonical_url TEXT NOT NULL,
    title TEXT NOT NULL,
    discovered_at TEXT NOT NULL,
    content_type TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    UNIQUE(source, source_id)
);

CREATE TABLE IF NOT EXISTS personal_events (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    event_type TEXT NOT NULL,
    occurred_at TEXT,
    subject TEXT,
    canonical_url TEXT,
    payload_json TEXT NOT NULL,
    provenance_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_personal_events_source_type
ON personal_events(source, event_type);

CREATE INDEX IF NOT EXISTS idx_personal_events_occurred_at
ON personal_events(occurred_at);

CREATE TABLE IF NOT EXISTS rankings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    candidate_id TEXT NOT NULL REFERENCES candidates(id),
    score REAL NOT NULL,
    ranker TEXT NOT NULL,
    policy_version TEXT NOT NULL,
    ranked_at TEXT NOT NULL,
    explanation_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS interactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    candidate_id TEXT NOT NULL REFERENCES candidates(id),
    kind TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    explicit INTEGER NOT NULL,
    metadata_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ranking_inputs (
    sha256 TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('candidate', 'policy')),
    content_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ranking_policy_changes (
    sequence INTEGER PRIMARY KEY,
    approval_sha256 TEXT NOT NULL UNIQUE,
    action TEXT NOT NULL CHECK (action IN ('promote', 'rollback')),
    previous_approval_sha256 TEXT REFERENCES ranking_policy_changes(approval_sha256),
    previous_policy_sha256 TEXT NOT NULL REFERENCES ranking_inputs(sha256),
    policy_sha256 TEXT NOT NULL REFERENCES ranking_inputs(sha256),
    valid_until TEXT,
    approval_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ranking_runs (
    id TEXT PRIMARY KEY,
    evaluated_at TEXT NOT NULL,
    ranker TEXT NOT NULL,
    policy_sha256 TEXT NOT NULL REFERENCES ranking_inputs(sha256),
    context_version TEXT,
    context_sha256 TEXT,
    candidate_count INTEGER NOT NULL CHECK (candidate_count > 0)
);

CREATE TABLE IF NOT EXISTS ranking_run_items (
    run_id TEXT NOT NULL REFERENCES ranking_runs(id),
    position INTEGER NOT NULL CHECK (position > 0),
    ranking_id INTEGER NOT NULL UNIQUE REFERENCES rankings(id),
    candidate_id TEXT NOT NULL REFERENCES candidates(id),
    input_sha256 TEXT NOT NULL REFERENCES ranking_inputs(sha256),
    PRIMARY KEY (run_id, position),
    UNIQUE (run_id, candidate_id)
);

CREATE TABLE IF NOT EXISTS impressions (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES ranking_runs(id),
    presented_at TEXT NOT NULL,
    candidate_count INTEGER NOT NULL CHECK (candidate_count > 0)
);

CREATE TABLE IF NOT EXISTS impression_items (
    impression_id TEXT NOT NULL REFERENCES impressions(id),
    position INTEGER NOT NULL CHECK (position > 0),
    candidate_id TEXT NOT NULL REFERENCES candidates(id),
    PRIMARY KEY (impression_id, position),
    UNIQUE (impression_id, candidate_id)
);

CREATE TABLE IF NOT EXISTS interaction_impressions (
    interaction_id INTEGER PRIMARY KEY REFERENCES interactions(id),
    impression_id TEXT NOT NULL,
    candidate_id TEXT NOT NULL,
    FOREIGN KEY (impression_id, candidate_id) REFERENCES impression_items(impression_id, candidate_id)
);

CREATE TABLE IF NOT EXISTS feed_sources (
    kind TEXT NOT NULL,
    identifier TEXT NOT NULL,
    channel TEXT NOT NULL,
    PRIMARY KEY (kind, identifier)
);

CREATE TABLE IF NOT EXISTS feed_ratings (
    candidate_id TEXT PRIMARY KEY,
    impression_id TEXT NOT NULL,
    rating INTEGER NOT NULL CHECK (rating IN (-1, 0, 1)),
    FOREIGN KEY (impression_id, candidate_id) REFERENCES impression_items(impression_id, candidate_id)
);

CREATE TABLE IF NOT EXISTS feed_settings (
    name TEXT PRIMARY KEY,
    value_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS account_view (
    candidate_id TEXT PRIMARY KEY REFERENCES candidates(id),
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 20),
    viewed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS shares (
    slug TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    title TEXT NOT NULL,
    note TEXT NOT NULL,
    slot INTEGER UNIQUE CHECK (slot BETWEEN 1 AND 8),
    UNIQUE(url, title, note)
);
"""


def _initialize_schema(connection: sqlite3.Connection, *, attempts: int = 8) -> None:
    connection.execute("PRAGMA busy_timeout = 30000")
    for attempt in range(attempts):
        try:
            connection.executescript(SCHEMA)
            return
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc).lower() or attempt == attempts - 1:
                raise
            time.sleep(min(0.25 * (attempt + 1), 2.0))


def _logical_database_digest(path: Path) -> bytes:
    """Compare SQLite contents without exposing records or creating a database."""
    digest = hashlib.sha256()
    uri = path.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=30.0)) as connection:
        if connection.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise sqlite3.DatabaseError("database failed SQLite quick_check")
        for line in connection.iterdump():
            digest.update(line.encode("utf-8"))
            digest.update(b"\n")
    return digest.digest()


def _restore_snapshot(database: Path, snapshot: Path | None) -> None:
    if snapshot is None or not snapshot.exists():
        return
    if database.exists():
        if _logical_database_digest(database) != _logical_database_digest(snapshot):
            raise RuntimeError("local database and persistent snapshot differ; recovery required")
        return
    database.parent.mkdir(parents=True, exist_ok=True)
    descriptor, filename = tempfile.mkstemp(
        prefix=f".{database.name}.", suffix=".restore", dir=database.parent,
    )
    staged = Path(filename)
    try:
        with os.fdopen(descriptor, "wb") as destination, snapshot.open("rb") as source:
            shutil.copyfileobj(source, destination)
            destination.flush()
            os.fsync(destination.fileno())
        snapshot_digest = _logical_database_digest(staged)
        try:
            os.link(staged, database)
        except FileExistsError:
            if _logical_database_digest(database) != snapshot_digest:
                raise RuntimeError("local database and persistent snapshot differ; recovery required") from None
    finally:
        staged.unlink(missing_ok=True)


def _restore_leased_snapshot(database: Path, snapshot: LeasedSnapshot) -> None:
    """Restore only into an empty local path, preserving any recovery evidence."""
    database.parent.mkdir(parents=True, exist_ok=True)
    if any(Path(str(database) + suffix).exists() for suffix in ("", "-wal", "-shm", "-journal")):
        raise SnapshotUnavailable("local database or journal already exists; recovery required")
    fd, name = tempfile.mkstemp(prefix=".restore-", suffix=".sqlite3", dir=database.parent)
    staged = Path(name)
    try:
        with os.fdopen(fd, "wb") as output:
            snapshot.download(output)
        validate_snapshot(staged)
        snapshot.verify()
        # Hard-link creation fails if another file appeared at the target.
        os.link(staged, database)
    finally:
        staged.unlink(missing_ok=True)


class _FencedCursor:
    """Do not return buffered SQLite results after observing lease loss."""

    def __init__(self, cursor: sqlite3.Cursor, connection: _DurableConnection) -> None:
        self._cursor = cursor
        self._connection = connection

    def _fetch(self, name: str, *args):
        with self._connection._lock:
            self._connection._check()
            result = getattr(self._cursor, name)(*args)
            self._connection._check()
            return result

    def fetchone(self):
        return self._fetch("fetchone")

    def fetchmany(self, *args):
        return self._fetch("fetchmany", *args)

    def fetchall(self):
        return self._fetch("fetchall")

    def close(self) -> None:
        with self._connection._lock:
            self._cursor.close()

    def __iter__(self):
        while (row := self.fetchone()) is not None:
            yield row

    @property
    def rowcount(self):
        with self._connection._lock:
            self._connection._check()
            return self._cursor.rowcount

    @property
    def lastrowid(self):
        with self._connection._lock:
            self._connection._check()
            return self._cursor.lastrowid


class _DurableConnection:
    def __init__(self, connection: sqlite3.Connection, snapshot: Path | None,
                 leased_snapshot: LeasedSnapshot | None = None) -> None:
        self._connection = connection
        self._snapshot = snapshot
        self._leased_snapshot = leased_snapshot
        self._failed = False
        self._lock = threading.RLock()
        self._cursors: weakref.WeakSet[_FencedCursor] = weakref.WeakSet()

    def __getattr__(self, name: str) -> Any:
        if self._leased_snapshot is not None and name != "in_transaction":
            raise AttributeError(f"{name} is not available on a fenced connection")
        return getattr(self._connection, name)

    def _check(self) -> None:
        if self._failed:
            raise SnapshotUnavailable("local state requires recovery")
        if self._leased_snapshot is not None:
            self._leased_snapshot.verify()
        if self._failed:
            raise SnapshotUnavailable("local state requires recovery")

    def check_available(self) -> None:
        """Check snapshot and local-failure state without waiting on a request."""
        self._check()

    def execute(self, *args, **kwargs):
        with self._lock:
            self._check()
            cursor = self._connection.execute(*args, **kwargs)
            if self._leased_snapshot is not None:
                self._check()
                fenced = _FencedCursor(cursor, self)
                self._cursors.add(fenced)
                return fenced
            return cursor

    def executemany(self, *args, **kwargs):
        with self._lock:
            self._check()
            cursor = self._connection.executemany(*args, **kwargs)
            if self._leased_snapshot is not None:
                self._check()
                fenced = _FencedCursor(cursor, self)
                self._cursors.add(fenced)
                return fenced
            return cursor

    def executescript(self, *args, **kwargs):
        with self._lock:
            if self._leased_snapshot is not None:
                raise SnapshotUnavailable("executescript is unsafe on a fenced connection")
            return self._connection.executescript(*args, **kwargs)

    def commit(self) -> None:
        with self._lock:
            self._check()
            try:
                self._connection.commit()
                if self._snapshot is not None or self._leased_snapshot is not None:
                    self._write_snapshot()
            except Exception:
                if self._leased_snapshot is not None:
                    self._failed = True
                raise

    def rollback(self) -> None:
        with self._lock:
            self._connection.rollback()

    @contextmanager
    def idle_lock(self, operation: str):
        """Hold the connection after any existing transaction has finished."""
        deadline = time.monotonic() + 30
        while True:
            with self._lock:
                self._check()
                if not self._connection.in_transaction:
                    yield
                    return
            if time.monotonic() >= deadline:
                raise TimeoutError(f"database remained busy before {operation}")
            time.sleep(0.01)

    @contextmanager
    def ranking_transaction(self, *, write: bool):
        with self.idle_lock("ranking"):
            row_factory = self._connection.row_factory
            self._connection.row_factory = sqlite3.Row
            try:
                self.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield self
                if write:
                    self.commit()
                else:
                    self._check()
                    self._connection.commit()
            except BaseException:
                self._connection.rollback()
                raise
            finally:
                self._connection.row_factory = row_factory

    def finish_request(self) -> None:
        """Reject an unfinished transaction, retaining committed recovery data."""
        with self._lock:
            if self._connection.in_transaction:
                self._connection.rollback()
                raise SnapshotUnavailable("request ended with an unfinished transaction")

    def close(self) -> None:
        with self._lock:
            for cursor in list(self._cursors):
                cursor.close()
            self._connection.close()
            if self._leased_snapshot is not None:
                self._leased_snapshot.close()

    def _write_snapshot(self) -> None:
        snapshot = self._snapshot
        if snapshot is not None:
            snapshot.parent.mkdir(parents=True, exist_ok=True)

        fd, local_name = tempfile.mkstemp(prefix="personal-algorithm-", suffix=".sqlite3")
        os.close(fd)
        local_copy = Path(local_name)
        remote_tmp = None
        try:
            backup = sqlite3.connect(str(local_copy))
            try:
                self._connection.backup(backup)
                backup.commit()
            finally:
                backup.close()
            if self._leased_snapshot is not None:
                self._leased_snapshot.publish(local_copy)
                return
            assert snapshot is not None
            remote_fd, remote_name = tempfile.mkstemp(
                prefix=f".{snapshot.name}.", suffix=".tmp", dir=snapshot.parent
            )
            remote_tmp = Path(remote_name)
            with os.fdopen(remote_fd, "wb") as destination, local_copy.open("rb") as source:
                shutil.copyfileobj(source, destination)
            os.replace(remote_tmp, snapshot)
        finally:
            try:
                local_copy.unlink(missing_ok=True)
            finally:
                if remote_tmp is not None:
                    remote_tmp.unlink(missing_ok=True)


class Store:
    def __init__(
        self,
        path: str | Path = ":memory:",
        *,
        snapshot_path: str | Path | None = None,
        leased_snapshot: LeasedSnapshot | None = None,
    ) -> None:
        database_path = Path(path) if str(path) != ":memory:" else None
        snapshot = Path(snapshot_path) if snapshot_path else None
        if leased_snapshot is not None:
            if database_path is None or snapshot is not None:
                raise ValueError("fenced snapshots require a local path and no file snapshot")
            leased_snapshot.start()
            try:
                _restore_leased_snapshot(database_path, leased_snapshot)
            except Exception:
                leased_snapshot.close()
                raise
        elif database_path is not None:
            _restore_snapshot(database_path, snapshot)
        try:
            raw_connection = sqlite3.connect(str(path), timeout=30.0, check_same_thread=False)
            try:
                _initialize_schema(raw_connection)
            except Exception:
                raw_connection.close()
                raise
        except Exception:
            if leased_snapshot is not None:
                leased_snapshot.close()
            raise
        self.connection = _DurableConnection(raw_connection, snapshot, leased_snapshot)

    def put_candidate(self, candidate: Candidate) -> None:
        self._upsert_candidate(self.connection, candidate)
        self.connection.commit()

    def add_to_feed(self, candidates, *, subscription: tuple[str, str, str] | None = None,
                    new_only: bool = False) -> int:
        added = 0
        with self.connection.ranking_transaction(write=True) as connection:
            if subscription:
                connection.execute("INSERT OR REPLACE INTO feed_sources VALUES (?, ?, ?)", subscription)
            for candidate in candidates:
                added += self._upsert_candidate(connection, candidate, new_only=new_only, keep_discovery=True)
        return added

    def feed_revision(self) -> int:
        """Candidates are append/upsert only. Re-fetches of known posts keep their rowid."""
        return self.connection.execute("SELECT COALESCE(MAX(rowid), 0) FROM candidates").fetchone()[0]

    def replace_account_view(self, items: list[Candidate]) -> None:
        """Commit one owner-requested selection atomically, retaining earlier votes and saves."""
        if not items:
            raise ValueError("Cannot replace the current view with an empty selection")
        with self.connection.ranking_transaction(write=True) as connection:
            connection.execute("DELETE FROM account_view")
            for item in items:
                # Reordering a known post must not overwrite the owner's notes or
                # a richer provider record with less informative preview text.
                self._upsert_candidate(connection, item, new_only=True)
                connection.execute(
                    "INSERT INTO account_view (candidate_id, position, viewed_at) VALUES (?, ?, ?)",
                    (item.id, item.provenance["position"], item.discovered_at.isoformat()),
                )

    def account_view(self) -> dict:
        rows = self.connection.execute(
            "SELECT candidate_id, position, viewed_at FROM account_view"
        ).fetchall()
        return {"positions": {row[0]:row[1] for row in rows},
                "updated": rows[0][2] if rows else None}

    def rated_examples(self) -> list[Candidate]:
        """Use recent actual votes even if the card has left the active pool."""
        with self.connection.ranking_transaction(write=False) as connection:
            rows = connection.execute(
                """SELECT c.* FROM candidates c JOIN feed_ratings r ON c.id=r.candidate_id
                   JOIN impressions i ON i.id=r.impression_id WHERE r.rating != 0
                   ORDER BY i.presented_at DESC, c.id LIMIT 500"""
            ).fetchall()
        return [candidate_from_dict({**dict(row), **json.loads(row["payload_json"])})
                for row in rows]

    def feed_sources(self) -> list[tuple[str, str, str]]:
        return [tuple(row) for row in self.connection.execute(
            "SELECT kind, identifier, channel FROM feed_sources ORDER BY kind, identifier"
        ).fetchall()]

    def feed_ratings(self) -> dict[str, int]:
        return dict(self.connection.execute("SELECT candidate_id, rating FROM feed_ratings").fetchall())

    def rate_card(self, candidate_id: str, impression_id: str, rating: int):
        with self.connection.ranking_transaction(write=True) as connection:
            impression = _read_impression(connection, impression_id)
            if impression is None or candidate_id not in impression.candidate_ids:
                raise ValueError("rating requires the matching impression")
            connection.execute(
                """INSERT INTO feed_ratings (candidate_id, impression_id, rating) VALUES (?, ?, ?)
                   ON CONFLICT(candidate_id) DO UPDATE SET
                   impression_id=excluded.impression_id, rating=excluded.rating""",
                (candidate_id, impression_id, rating),
            )
            return impression.run_id

    def unfollow(self, kind: str, identifier: str):
        with self.connection.ranking_transaction(write=True) as connection:
            connection.execute("DELETE FROM feed_sources WHERE kind=? AND identifier=?",
                               (kind, identifier))

    def feed_setting(self, name: str) -> dict:
        row = self.connection.execute(
            "SELECT value_json FROM feed_settings WHERE name=?", (name,),
        ).fetchone()
        return json.loads(row[0]) if row else {}

    def set_feed_setting(self, name: str, value: dict):
        with self.connection.ranking_transaction(write=True) as connection:
            connection.execute(
                "INSERT OR REPLACE INTO feed_settings VALUES (?, ?)",
                (name, json.dumps(value, allow_nan=False)),
            )

    def feed_candidates(self, *, saved_only: bool = False) -> list[Candidate]:
        with self.connection.ranking_transaction(write=False) as connection:
            # Reserve a small slice for each source before filling the rest by recency.
            rows = connection.execute(
                """WITH pool AS (
                       SELECT id, julianday(discovered_at) AS recent,
                              row_number() OVER (
                                  PARTITION BY source ORDER BY julianday(discovered_at) DESC, id
                              ) AS position
                       FROM candidates
                       WHERE ? = 0 OR id IN (SELECT candidate_id FROM interactions WHERE kind='saved')
                   )
                   SELECT * FROM candidates WHERE id IN (
                       SELECT id FROM pool ORDER BY id IN (SELECT candidate_id FROM account_view) DESC,
                           position > 20, recent DESC, id LIMIT 500
                   ) ORDER BY julianday(discovered_at) DESC, id""",
                (int(saved_only),),
            ).fetchall()
        return [candidate_from_dict({**dict(row), **json.loads(row["payload_json"])})
                for row in rows]

    def list_shares(self, *, pinned_only: bool = False) -> list[dict]:
        with self.connection.ranking_transaction(write=False) as connection:
            rows = connection.execute(
                """SELECT * FROM shares WHERE ? = 0 OR slot IS NOT NULL
                   ORDER BY slot IS NULL, slot, rowid DESC""", (int(pinned_only),),
            ).fetchall()
            return [dict(row) for row in rows]

    def get_share(self, slug: str) -> dict | None:
        with self.connection.ranking_transaction(write=False) as connection:
            row = connection.execute("SELECT * FROM shares WHERE slug=?", (slug,)).fetchone()
            return dict(row) if row else None

    def create_share(self, url: str, title: str, note: str, slot: int | None) -> str:
        with self.connection.ranking_transaction(write=True) as connection:
            connection.execute(
                """INSERT INTO shares (slug, url, title, note) VALUES (?, ?, ?, ?)
                   ON CONFLICT(url, title, note) DO NOTHING""",
                (secrets.token_urlsafe(9), url, title, note),
            )
            slug = connection.execute(
                "SELECT slug FROM shares WHERE url=? AND title=? AND note=?", (url, title, note),
            ).fetchone()[0]
            if slot is not None:
                self._set_pin(connection, slug, slot)
            return slug

    @staticmethod
    def _set_pin(connection, slug: str, slot: int | None):
        connection.execute("UPDATE shares SET slot=NULL WHERE slot=?", (slot,))
        if not connection.execute("UPDATE shares SET slot=? WHERE slug=?", (slot, slug)).rowcount:
            raise KeyError(slug)

    def pin_share(self, slug: str, slot: int | None):
        with self.connection.ranking_transaction(write=True) as connection:
            self._set_pin(connection, slug, slot)

    def revoke_share(self, slug: str):
        with self.connection.ranking_transaction(write=True) as connection:
            connection.execute("DELETE FROM shares WHERE slug=?", (slug,))

    @staticmethod
    def _upsert_candidate(connection, candidate: Candidate, *, new_only: bool = False,
                          keep_discovery: bool = False) -> int:
        payload = {
            "author": candidate.author,
            "summary": candidate.summary,
            "published_at": candidate.published_at.isoformat() if candidate.published_at else None,
            "topics": candidate.topics,
            "metadata": candidate.metadata,
            "provenance": candidate.provenance,
        }
        cursor = connection.execute(
            """INSERT INTO candidates
               (id, source, source_id, canonical_url, title, discovered_at, content_type, payload_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET
                 canonical_url=excluded.canonical_url,
                 title=excluded.title,
                 discovered_at=CASE WHEN ? THEN candidates.discovered_at ELSE excluded.discovered_at END,
                 content_type=excluded.content_type,
                 payload_json=excluded.payload_json
               WHERE ? = 0""",
            (
                candidate.id,
                candidate.source,
                candidate.source_id,
                candidate.canonical_url,
                candidate.title,
                candidate.discovered_at.isoformat(),
                candidate.content_type,
                json.dumps(payload, sort_keys=True),
                int(keep_discovery),
                int(new_only),
            ),
        )
        return cursor.rowcount

    def put_personal_event(self, event: PersonalEvent) -> None:
        self.put_personal_events((event,))

    def put_personal_events(self, events) -> int:
        rows = [
            (
                event.id,
                event.source,
                event.event_type,
                event.occurred_at.isoformat() if event.occurred_at else None,
                event.subject,
                event.canonical_url,
                json.dumps(event.payload, sort_keys=True),
                json.dumps(event.provenance, sort_keys=True),
            )
            for event in events
        ]
        if not rows:
            return 0
        self.connection.executemany(
            """INSERT INTO personal_events
               (id, source, event_type, occurred_at, subject, canonical_url,
                payload_json, provenance_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET
                 source=excluded.source,
                 event_type=excluded.event_type,
                 occurred_at=excluded.occurred_at,
                 subject=excluded.subject,
                 canonical_url=excluded.canonical_url,
                 payload_json=excluded.payload_json,
                 provenance_json=excluded.provenance_json""",
            rows,
        )
        self.connection.commit()
        return len(rows)

    def merge_staged_personal_events(self, path: Path, count: int) -> int:
        """Commit one fully validated disk-backed batch in one SQL statement."""
        if count == 0:
            return 0
        with self.connection.idle_lock("import"):
            return self._merge_staged_locked(path, count)

    def _merge_staged_locked(self, path: Path, count: int) -> int:
        connection = self.connection
        connection.execute("ATTACH DATABASE ? AS spotify_import_stage", (str(path),))
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """INSERT INTO personal_events
                   (id, source, event_type, occurred_at, subject, canonical_url,
                    payload_json, provenance_json)
                   SELECT id, source, event_type, occurred_at, subject, canonical_url,
                          payload_json, provenance_json
                   FROM spotify_import_stage.events WHERE 1 ORDER BY rowid
                   ON CONFLICT(id) DO UPDATE SET
                     source=excluded.source, event_type=excluded.event_type,
                     occurred_at=excluded.occurred_at, subject=excluded.subject,
                     canonical_url=excluded.canonical_url, payload_json=excluded.payload_json,
                     provenance_json=excluded.provenance_json"""
            )
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.execute("DETACH DATABASE spotify_import_stage")
        return count

    def count_personal_events(self) -> int:
        return int(
            self.connection.execute("SELECT COUNT(*) FROM personal_events").fetchone()[0]
        )

    def put_ranking(self, ranked: RankedCandidate) -> None:
        self._insert_ranking(self.connection, ranked)
        self.connection.commit()

    @staticmethod
    def _insert_ranking(connection, ranked: RankedCandidate) -> int:
        cursor = connection.execute(
            """INSERT INTO rankings
               (candidate_id, score, ranker, policy_version, ranked_at, explanation_json)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                ranked.candidate.id,
                ranked.score,
                ranked.ranker,
                ranked.policy_version,
                ranked.ranked_at.isoformat(),
                json.dumps(ranked_to_dict(ranked)["explanation"], sort_keys=True, allow_nan=False),
            ),
        )
        assert cursor.lastrowid is not None
        return cursor.lastrowid

    @staticmethod
    def _insert_ranking_input(connection, snapshot: RankingInput) -> None:
        connection.execute(
            """INSERT INTO ranking_inputs (sha256, kind, content_json) VALUES (?, ?, ?)
               ON CONFLICT(sha256) DO NOTHING""",
            (snapshot.sha256, snapshot.kind, snapshot.content),
        )
        row = connection.execute(
            "SELECT kind, content_json FROM ranking_inputs WHERE sha256 = ?", (snapshot.sha256,),
        ).fetchone()
        if row is None or tuple(row) != (snapshot.kind, snapshot.content):
            raise ValueError("stored ranking input differs from its content-addressed snapshot")

    @staticmethod
    def _policy_snapshot(connection, sha256: str) -> RankingInput:
        row = connection.execute(
            "SELECT kind, content_json FROM ranking_inputs WHERE sha256 = ?", (sha256,),
        ).fetchone()
        if row is None or row["kind"] != "policy":
            raise ValueError("policy history lacks its exact policy snapshot")
        snapshot = RankingInput("policy", sha256, row["content_json"])
        snapshot.load("policy")
        return snapshot

    @staticmethod
    def _latest_policy_change(connection):
        return connection.execute(
            "SELECT * FROM ranking_policy_changes ORDER BY sequence DESC LIMIT 1",
        ).fetchone()

    @staticmethod
    def _require_current_policy(valid_until: str | None, now: datetime) -> None:
        if valid_until is not None and datetime.fromisoformat(valid_until) <= now:
            raise ValueError("policy approval has expired; review or roll back the active policy")

    def ranking_policy_status(self, default: Policy) -> dict:
        with self.connection.ranking_transaction(write=False) as connection:
            latest = self._latest_policy_change(connection)
            if latest is None:
                return {"policy_sha256": RankingInput.freeze("policy", asdict(default)).sha256,
                        "approval_sha256": None, "valid_until": None}
            return {key: latest[key] for key in ("policy_sha256", "approval_sha256", "valid_until")}

    def active_ranking_policy(self, default: Policy, *, now: datetime | None = None) -> Policy:
        with self.connection.ranking_transaction(write=False) as connection:
            latest = self._latest_policy_change(connection)
            if latest is None:
                return default
            self._require_current_policy(latest["valid_until"], now or datetime.now(UTC))
            snapshot = self._policy_snapshot(connection, latest["policy_sha256"])
            return policy_from_dict(snapshot.load("policy"))

    def _restore_policy(
        self, connection, approval: dict, review: ActivationReview | None,
    ) -> tuple[RankingInput, str | None]:
        approval_sha256 = approval["restore_approval_sha256"]
        if approval_sha256 is None:
            if review is not None:
                raise ValueError("Unexpected source review for the original policy")
            first = connection.execute(
                "SELECT previous_policy_sha256 FROM ranking_policy_changes ORDER BY sequence LIMIT 1",
            ).fetchone()
            if first is None:
                raise ValueError("no policy transition is available to roll back")
            return self._policy_snapshot(connection, first["previous_policy_sha256"]), None
        prior = connection.execute(
            "SELECT policy_sha256, valid_until, approval_json FROM ranking_policy_changes WHERE approval_sha256 = ?",
            (approval_sha256,),
        ).fetchone()
        if prior is None:
            raise ValueError("rollback must name a retained policy transition")
        snapshot = self._policy_snapshot(connection, prior["policy_sha256"])
        retained = json.loads(prior["approval_json"])
        if prior["valid_until"] is None:
            if retained["action"] != "rollback" or review is not None:
                raise ValueError("Unexpected source review for the original policy")
            return snapshot, None
        if (review is None or review.sources_sha256 != retained.get("activation_source_use_sha256")
                or _source_time(approval["decided_at"]) <= _source_time(retained["decided_at"])):
            raise ValueError("Derived rollback requires a new review of the retained sources")
        expiry = min(_source_time(prior["valid_until"]), _source_time(review.valid_until))
        return snapshot, expiry.isoformat()

    @staticmethod
    def _check_policy_decision(latest, approval: dict, review: ActivationReview | None) -> None:
        if review is not None and review.activation_sha256 != approval.get("activation_source_use_sha256"):
            raise ValueError("Activation review differs from the operator approval")
        if latest is None:
            return
        last_decision = _source_time(json.loads(latest["approval_json"])["decided_at"])
        decision = _source_time(approval["decided_at"])
        if decision < last_decision:
            raise ValueError("Operator approval predates the last transition")
        if review is not None and decision == last_decision:
            raise ValueError("Derived activation requires a decision after the last transition")

    def record_ranking_policy_change(
        self, default: Policy, approval_sha: str, approval: dict, *,
        promoted: RankingInput | None = None, review: ActivationReview | None = None, now: datetime | None = None,
    ) -> bool:
        """Append an approved policy transition in the same transaction as its inputs."""
        saved = json.dumps(approval, sort_keys=True, separators=(",", ":"), allow_nan=False)
        with self.connection.ranking_transaction(write=True) as connection:
            existing = connection.execute(
                "SELECT approval_json FROM ranking_policy_changes WHERE approval_sha256 = ?", (approval_sha,),
            ).fetchone()
            if existing is not None:
                if existing["approval_json"] != saved:
                    raise ValueError("policy approval differs from the retained transition")
                return False
            latest = self._latest_policy_change(connection)
            previous = RankingInput.freeze("policy", asdict(default)) if latest is None else (
                self._policy_snapshot(connection, latest["policy_sha256"])
            )
            previous_approval = latest["approval_sha256"] if latest is not None else None
            if (approval["previous_approval_sha256"] != previous_approval
                    or approval["previous_policy_sha256"] != previous.sha256):
                raise ValueError("reviewed starting policy is no longer active")
            self._check_policy_decision(latest, approval, review)
            if approval["action"] == "rollback":
                target, valid_until = self._restore_policy(connection, approval, review)
            elif review is None:
                raise ValueError("promoted policy requires a current source-use deadline")
            else:
                target, valid_until = promoted, review.valid_until
            if target is None or target.sha256 != approval["policy_sha256"] or target.sha256 == previous.sha256:
                raise ValueError("approved target must differ from the current policy and match its exact snapshot")
            self._require_current_policy(valid_until, now or datetime.now(UTC))
            self._insert_ranking_input(connection, previous)
            self._insert_ranking_input(connection, target)
            connection.execute(
                """INSERT INTO ranking_policy_changes
                   (approval_sha256, action, previous_approval_sha256, previous_policy_sha256,
                    policy_sha256, valid_until, approval_json) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (approval_sha, approval["action"], previous_approval, previous.sha256,
                 target.sha256, valid_until, saved),
            )
            return True

    def _check_active_ranking_run(self, connection, run: RankingRun, default: Policy) -> None:
        latest = self._latest_policy_change(connection)
        if latest is None:
            expected = RankingInput.freeze("policy", asdict(default)).sha256
        else:
            self._require_current_policy(latest["valid_until"], datetime.now(UTC))
            expected = latest["policy_sha256"]
        if expected != run.policy.sha256:
            raise ValueError("active ranking policy changed before the run was stored")

    def put_ranking_run(self, run: RankingRun, *, configured_policy: Policy | None = None,
                        existing_candidates: bool = False) -> None:
        observed = replay_ranking_run(run)
        with self.connection.ranking_transaction(write=True) as connection:
            if configured_policy is not None:
                self._check_active_ranking_run(connection, run, configured_policy)
            self._insert_ranking_input(connection, run.policy)
            connection.execute(
                """INSERT INTO ranking_runs
                   (id, evaluated_at, ranker, policy_sha256, context_version, context_sha256, candidate_count)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (run.id, run.evaluated_at.isoformat(), run.ranker, run.policy.sha256,
                 run.context_version, run.context_sha256, len(run.members)),
            )
            for position, (member, ranked) in enumerate(zip(run.members, observed, strict=True), 1):
                self._insert_ranking_input(connection, member.snapshot)
                if not existing_candidates:
                    self._upsert_candidate(connection, ranked.candidate)
                identifier = self._insert_ranking(connection, ranked)
                connection.execute(
                    """INSERT INTO ranking_run_items
                       (run_id, position, ranking_id, candidate_id, input_sha256)
                       VALUES (?, ?, ?, ?, ?)""",
                    (run.id, position, identifier, ranked.candidate.id, member.snapshot.sha256),
                )

    def get_ranking_run(self, identifier: str) -> RankingRun:
        with self.connection.ranking_transaction(write=False) as connection:
            header = connection.execute(
                """SELECT run.*, policy.kind, policy.content_json FROM ranking_runs AS run
                   LEFT JOIN ranking_inputs AS policy ON policy.sha256 = run.policy_sha256
                   WHERE run.id = ?""",
                (identifier,),
            ).fetchone()
            if header is None:
                raise KeyError(identifier)
            records = connection.execute(
                """SELECT item.position, item.input_sha256, item.candidate_id AS member_candidate_id,
                          input.kind, input.content_json, ranking.*
                   FROM ranking_run_items AS item
                   LEFT JOIN ranking_inputs AS input ON input.sha256 = item.input_sha256
                   LEFT JOIN rankings AS ranking ON ranking.id = item.ranking_id
                   WHERE item.run_id = ? ORDER BY item.position""",
                (identifier,),
            ).fetchall()
        _require_contiguous_positions(records, header["candidate_count"], "ranking run")
        run = RankingRun(
            identifier, datetime.fromisoformat(header["evaluated_at"]), header["ranker"],
            RankingInput(header["kind"], header["policy_sha256"], header["content_json"]),
            tuple(_ranking_member(row) for row in records),
            header["context_version"], header["context_sha256"],
        )
        replay_ranking_run(run)
        return run

    def record_impression(self, run_id: str, candidate_ids: tuple[str, ...], *,
                          presented_at: datetime, identifier: str | None = None) -> Impression:
        _validate_impression_inputs(candidate_ids, presented_at, identifier)
        run = self.get_ranking_run(run_id)
        if presented_at < run.evaluated_at:
            raise ValueError("presentation predates the ranking run")
        eligible = {member.ranked.candidate.id for member in run.members}
        if not set(candidate_ids) <= eligible:
            raise ValueError("presented candidates must belong to the ranking run")
        impression = Impression(identifier or uuid4().hex, run_id, presented_at.astimezone(UTC),
                                tuple(candidate_ids))
        with self.connection.ranking_transaction(write=True) as connection:
            previous = _read_impression(connection, impression.id)
            if previous is not None:
                if previous != impression:
                    raise ValueError("impression ID already names different presentation evidence")
                return previous
            connection.execute(
                """INSERT INTO impressions (id, run_id, presented_at, candidate_count)
                   VALUES (?, ?, ?, ?)""",
                (impression.id, run_id, impression.presented_at.isoformat(), len(candidate_ids)),
            )
            connection.executemany(
                "INSERT INTO impression_items (impression_id, position, candidate_id) VALUES (?, ?, ?)",
                [(impression.id, index, candidate) for index, candidate in enumerate(candidate_ids, 1)],
            )
        return impression

    def get_impression(self, identifier: str) -> Impression:
        with self.connection.ranking_transaction(write=False) as connection:
            impression = _read_impression(connection, identifier)
        if impression is None:
            raise KeyError(identifier)
        return impression

    def put_interaction(self, interaction: Interaction) -> None:
        if interaction.impression_id is None:
            self._insert_interaction(self.connection, interaction)
            self.connection.commit()
            return
        with self.connection.ranking_transaction(write=True) as connection:
            impression = _read_impression(connection, interaction.impression_id)
            if impression is None or interaction.candidate_id not in impression.candidate_ids:
                raise ValueError("interaction candidate was not presented in this impression")
            if interaction.occurred_at.utcoffset() is None or interaction.occurred_at < impression.presented_at:
                raise ValueError("interaction must follow the recorded presentation")
            identifier = self._insert_interaction(connection, interaction)
            connection.execute(
                """INSERT INTO interaction_impressions (interaction_id, impression_id, candidate_id)
                   VALUES (?, ?, ?)""",
                (identifier, impression.id, interaction.candidate_id),
            )

    @staticmethod
    def _insert_interaction(connection, interaction: Interaction) -> int:
        cursor = connection.execute(
            """INSERT INTO interactions
               (candidate_id, kind, occurred_at, explicit, metadata_json)
               VALUES (?, ?, ?, ?, ?)""",
            (
                interaction.candidate_id,
                interaction.kind.value,
                interaction.occurred_at.isoformat(),
                int(interaction.explicit),
                json.dumps(interaction.metadata, sort_keys=True),
            ),
        )
        assert cursor.lastrowid is not None
        return cursor.lastrowid


def _validate_impression_inputs(candidate_ids, presented_at, identifier):
    if presented_at.utcoffset() is None:
        raise ValueError("presentation time must include a timezone")
    if not candidate_ids or not all(isinstance(value, str) and value.strip() for value in candidate_ids):
        raise ValueError("a presentation requires an ordered nonempty candidate list")
    if len(set(candidate_ids)) != len(candidate_ids):
        raise ValueError("a presentation cannot repeat a candidate")
    if identifier is not None and (not isinstance(identifier, str) or not identifier.strip()):
        raise ValueError("impression ID must be a nonempty string")


def _require_contiguous_positions(rows, count: int, description: str) -> None:
    if (type(count) is not int or count <= 0 or len(rows) != count
            or any(row["position"] != index for index, row in enumerate(rows, 1))):
        raise ValueError(f"{description} membership is incomplete or out of order")


def _read_impression(connection, identifier: str) -> Impression | None:
    header = connection.execute(
        """SELECT impression.*, run.evaluated_at
           FROM impressions AS impression
           JOIN ranking_runs AS run ON run.id = impression.run_id
           WHERE impression.id = ?""",
        (identifier,),
    ).fetchone()
    if header is None:
        return None
    rows = connection.execute(
        """SELECT item.position, item.candidate_id, member.candidate_id AS ranked_candidate_id
           FROM impression_items AS item
           LEFT JOIN ranking_run_items AS member ON member.run_id = ?
                                                AND member.candidate_id = item.candidate_id
           WHERE item.impression_id = ? ORDER BY item.position""",
        (header["run_id"], identifier),
    ).fetchall()
    _require_contiguous_positions(rows, header["candidate_count"], "impression")
    if any(row["ranked_candidate_id"] is None for row in rows):
        raise ValueError("impression contains a candidate outside the ranking run")
    presented_at = datetime.fromisoformat(header["presented_at"])
    evaluated_at = datetime.fromisoformat(header["evaluated_at"])
    if presented_at.utcoffset() is None or evaluated_at.utcoffset() is None or presented_at < evaluated_at:
        raise ValueError("impression has invalid presentation chronology")
    return Impression(
        identifier, header["run_id"], presented_at,
        tuple(row["candidate_id"] for row in rows),
    )


def _ranking_member(row: sqlite3.Row) -> RankingMember:
    snapshot = RankingInput(row["kind"], row["input_sha256"], row["content_json"])
    candidate = candidate_from_dict(snapshot.load("candidate"))
    if not (candidate.id == row["member_candidate_id"] == row["candidate_id"]):
        raise ValueError("ranking member identity differs from its frozen candidate")
    try:
        value = json.loads(row["explanation_json"])
        explanation = Explanation(
            value["final_score"], tuple(ScoreContribution(**item) for item in value["contributions"]),
        )
        ranked = RankedCandidate(
            candidate, row["score"], row["ranker"], row["policy_version"], explanation,
            datetime.fromisoformat(row["ranked_at"]),
        )
    except (KeyError, ValueError, TypeError) as exc:
        raise ValueError("ranking member has malformed retained evidence") from exc
    return RankingMember(snapshot, ranked)
