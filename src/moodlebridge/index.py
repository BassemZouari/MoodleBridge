"""Explicit local full-text snapshots, not proof of current Moodle access."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .client import MoodleClient
from .errors import MoodleBridgeError
from .knowledge import MAX_TEXT, KnowledgeSource, read_activity
from .models import Record
from .siteurl import BaseURL

APPLICATION_ID = 0x4D424958
SCHEMA_VERSION = 1
MAX_SOURCES = 1000
MAX_QUERY = 256
MAX_RESULTS = 20
MAX_ID = 2**63 - 1


@dataclass(frozen=True)
class IndexScope(Record):
    site: str
    user_id: int
    course_id: int

    def __post_init__(self) -> None:
        if BaseURL(self.site).value != self.site or any(
            type(n) is not int or not 1 <= n <= MAX_ID for n in (self.user_id, self.course_id)
        ):
            raise MoodleBridgeError("invalid_index_scope", "Use a canonical site and positive IDs.")


@dataclass(frozen=True)
class IndexReceipt(Record):
    scope: IndexScope
    source_id: str
    title: str
    retrieved_at: str
    text_sha256: str
    text_capped: bool
    source_count: int


@dataclass(frozen=True)
class IndexHit(Record):
    source_id: str
    module_id: int
    kind: str
    selector: str
    title: str
    activity_url: str
    modified: str | None
    retrieved_at: str
    text_sha256: str
    text_capped: bool
    snippet: str


@dataclass(frozen=True)
class IndexSearch(Record):
    scope: IndexScope
    query: str
    hits: tuple[IndexHit, ...]
    current_access_verified: bool = False


def _path(path: Path) -> Path:
    path = path.expanduser().absolute()
    for part in (path, *path.parents):
        if part.is_symlink() or part.is_junction():
            raise MoodleBridgeError("unsafe_index_path", "Linked index paths are not supported.")
    if not path.parent.is_dir() or (path.exists() and not path.is_file()):
        raise MoodleBridgeError(
            "unsafe_index_path", "Choose a file in an existing local directory."
        )
    for suffix in ("-journal", "-wal", "-shm"):
        sidecar = path.with_name(path.name + suffix)
        if sidecar.is_symlink() or sidecar.is_junction():
            raise MoodleBridgeError("unsafe_index_path", "Linked index sidecars are not supported.")
    return path


def _validate(db: sqlite3.Connection, scope: IndexScope) -> None:
    if (
        db.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID
        or db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION
    ):
        raise MoodleBridgeError("invalid_index", "Not a supported MoodleBridge knowledge index.")
    rows = db.execute("SELECT site, user_id, course_id FROM scope LIMIT 2").fetchall()
    if rows != [(scope.site, scope.user_id, scope.course_id)]:
        raise MoodleBridgeError(
            "index_scope_mismatch", "Index belongs to another site, account or course."
        )


def _initialize(db: sqlite3.Connection, scope: IndexScope) -> None:
    # Called only for a newly exclusively created file, inside a transaction.
    db.execute("PRAGMA application_id = 1296189784")
    db.execute("PRAGMA user_version = 1")
    db.execute(
        "CREATE TABLE scope (site TEXT NOT NULL, user_id INTEGER NOT NULL, "
        "course_id INTEGER NOT NULL)"
    )
    db.execute("INSERT INTO scope VALUES (?, ?, ?)", (scope.site, scope.user_id, scope.course_id))
    db.execute("""
        CREATE TABLE sources (
            id INTEGER PRIMARY KEY,
            source_id TEXT NOT NULL UNIQUE,
            module_id INTEGER NOT NULL,
            kind TEXT NOT NULL,
            selector TEXT NOT NULL,
            activity_url TEXT NOT NULL,
            modified TEXT,
            retrieved_at TEXT NOT NULL,
            text_sha256 TEXT NOT NULL,
            text_capped INTEGER NOT NULL CHECK (text_capped IN (0, 1))
        )
    """)
    db.execute("CREATE VIRTUAL TABLE documents USING fts5(title, body)")


@contextmanager
def _connect(
    path: Path, scope: IndexScope, *, write: bool, create: bool = False
) -> Iterator[sqlite3.Connection]:
    path = _path(path)
    new = False
    if create and not path.exists():
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(fd)
            new = True
    if not path.is_file():
        raise MoodleBridgeError("index_not_found", "Knowledge index does not exist.")
    mode = "rw" if write else "ro"
    try:
        db = sqlite3.connect(
            path.as_uri() + "?mode=" + mode, uri=True, timeout=5, isolation_level=None
        )
        try:
            db.execute("PRAGMA trusted_schema = OFF")
            if write:
                db.execute("BEGIN IMMEDIATE")
            else:
                db.execute("BEGIN")
            if new:
                _initialize(db, scope)
            _validate(db, scope)
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()
    except sqlite3.Error:
        # Never emit SQL/FTS text or raw contents in an error.
        raise MoodleBridgeError(
            "index_database_error",
            "Cannot use the index (SQLite/FTS5 unavailable, busy, invalid or corrupt). "
            "Preserve the file; use a different local destination if necessary.",
        ) from None


def index_activity(
    client: MoodleClient,
    course_id: int,
    path: Path,
    module_id: int,
    *,
    chapter_id: int | None = None,
    file: str | None = None,
) -> IndexReceipt:
    """Freshly read an authorized source, then transactionally replace its snapshot."""
    path = _path(path)
    scope = IndexScope(client.base.value, client.info().user_id, course_id)
    if path.exists():
        with _connect(path, scope, write=False):
            pass
    source = read_activity(client, course_id, module_id, chapter_id=chapter_id, file=file)
    return _store(path, scope, source)


def _store(path: Path, scope: IndexScope, source: KnowledgeSource) -> IndexReceipt:
    if (
        source.site != scope.site
        or source.course_id != scope.course_id
        or len(source.text) > MAX_TEXT
        or hashlib.sha256(source.text.encode("utf-8")).hexdigest() != source.text_sha256
    ):
        raise MoodleBridgeError("invalid_index_source", "Source scope or text digest is invalid.")
    retrieved = source.retrieved_at.isoformat()
    modified = source.modified.isoformat() if source.modified else None
    with _connect(path, scope, write=True, create=True) as db:
        row = db.execute(
            "SELECT id, retrieved_at FROM sources WHERE source_id = ?", (source.source_id,)
        ).fetchone()
        count = db.execute("SELECT count(*) FROM sources").fetchone()[0]
        if row is not None and row[1] > retrieved:
            raise MoodleBridgeError("index_stale_write", "A newer snapshot is already indexed.")
        if row is None and count >= MAX_SOURCES:
            raise MoodleBridgeError("index_full", "Index has reached its 1000-source limit.")
        db.execute(
            """
            INSERT INTO sources (source_id, module_id, kind, selector, activity_url,
                modified, retrieved_at, text_sha256, text_capped)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(source_id) DO UPDATE SET module_id=excluded.module_id,
                kind=excluded.kind, selector=excluded.selector, activity_url=excluded.activity_url,
                modified=excluded.modified, retrieved_at=excluded.retrieved_at,
                text_sha256=excluded.text_sha256, text_capped=excluded.text_capped
        """,
            (
                source.source_id,
                source.module_id,
                source.kind,
                source.selector,
                source.activity_url,
                modified,
                retrieved,
                source.text_sha256,
                int(source.text_capped),
            ),
        )
        source_row = db.execute(
            "SELECT id FROM sources WHERE source_id = ?", (source.source_id,)
        ).fetchone()
        assert source_row is not None
        rowid = source_row[0]
        db.execute("DELETE FROM documents WHERE rowid = ?", (rowid,))
        db.execute(
            "INSERT INTO documents (rowid, title, body) VALUES (?, ?, ?)",
            (rowid, source.title[:512], source.text),
        )
        total = count + int(row is None)
    return IndexReceipt(
        scope,
        source.source_id,
        source.title[:512],
        retrieved,
        source.text_sha256,
        source.text_capped,
        total,
    )


def search_index(path: Path, scope: IndexScope, query: str, *, limit: int = 10) -> IndexSearch:
    """Search local historical snapshots using literal ANDed words, not FTS syntax."""
    if not isinstance(query, str) or not 1 <= len(query) <= MAX_QUERY:
        raise MoodleBridgeError("invalid_index_query", "Query must contain 1-256 characters.")
    words = re.findall(r"[^\W_]+", query)
    if not 1 <= len(words) <= 16:
        raise MoodleBridgeError("invalid_index_query", "Query must contain 1-16 words.")
    if type(limit) is not int or not 1 <= limit <= MAX_RESULTS:
        raise MoodleBridgeError("invalid_index_limit", "Result limit must be 1-20.")
    expression = " AND ".join('"' + word + '"' for word in words)
    with _connect(path, scope, write=False) as db:
        rows = db.execute(
            """
            SELECT s.source_id, s.module_id, s.kind, s.selector, documents.title,
                   s.activity_url, s.modified, s.retrieved_at, s.text_sha256,
                   s.text_capped, snippet(documents, 1, '', '', ' ... ', 24)
            FROM documents JOIN sources AS s ON documents.rowid = s.id
            WHERE documents MATCH ?
            ORDER BY bm25(documents), s.source_id LIMIT ?
        """,
            (expression, limit),
        ).fetchall()
        hits = tuple(
            IndexHit(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8], bool(r[9]), r[10][:500])
            for r in rows
        )
    return IndexSearch(scope, query, hits)


@dataclass(frozen=True)
class IndexEntry(Record):
    source_id: str
    module_id: int
    kind: str
    selector: str
    title: str
    activity_url: str
    modified: str | None
    retrieved_at: str
    text_sha256: str
    text_capped: bool
    snapshot_token: str


@dataclass(frozen=True)
class IndexListing(Record):
    scope: IndexScope
    entries: tuple[IndexEntry, ...]
    source_count: int
    next_offset: int | None
    current_access_verified: bool = False


@dataclass(frozen=True)
class IndexRemoval(Record):
    scope: IndexScope
    source_id: str
    retrieved_at: str
    snapshot_token: str
    source_count: int
    removed: bool = True
    secure_erasure: bool = False


def _index_entry(row: tuple[Any, ...]) -> IndexEntry:
    if not isinstance(row[4], str):
        raise MoodleBridgeError("invalid_index", "Index contains missing document records.")
    values = (*row[:9], bool(row[9]))
    token = hashlib.sha256(
        json.dumps(values, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return IndexEntry(
        row[0],
        row[1],
        row[2],
        row[3],
        row[4],
        row[5],
        row[6],
        row[7],
        row[8],
        bool(row[9]),
        token,
    )


def list_index(path: Path, scope: IndexScope, *, offset: int = 0, limit: int = 20) -> IndexListing:
    """List local source metadata, without source body text or a network request."""
    if type(offset) is not int or not 0 <= offset <= MAX_SOURCES:
        raise MoodleBridgeError("invalid_index_offset", "Offset must be 0-1000.")
    if type(limit) is not int or not 1 <= limit <= MAX_RESULTS:
        raise MoodleBridgeError("invalid_index_limit", "Result limit must be 1-20.")
    with _connect(path, scope, write=False) as db:
        count = db.execute("SELECT count(*) FROM sources").fetchone()[0]
        rows = db.execute(
            """
            SELECT s.source_id, s.module_id, s.kind, s.selector, documents.title,
                   s.activity_url, s.modified, s.retrieved_at, s.text_sha256, s.text_capped
            FROM sources AS s LEFT JOIN documents ON documents.rowid = s.id
            ORDER BY s.source_id LIMIT ? OFFSET ?
        """,
            (limit, offset),
        ).fetchall()
        entries = tuple(_index_entry(r) for r in rows)
    next_offset = offset + len(entries) if offset + len(entries) < count else None
    return IndexListing(scope, entries, count, next_offset)


def remove_index_source(
    path: Path, scope: IndexScope, source_id: str, *, snapshot_token: str
) -> IndexRemoval:
    """Remove one exact stored snapshot, atomically; never promise secure erasure."""
    if not isinstance(source_id, str) or not re.fullmatch(r"[0-9a-f]{64}", source_id):
        raise MoodleBridgeError("invalid_index_source", "Use an exact 64-character source ID.")
    if not isinstance(snapshot_token, str) or not re.fullmatch(r"[0-9a-f]{64}", snapshot_token):
        raise MoodleBridgeError(
            "invalid_index_snapshot", "Use the exact snapshot token from listing."
        )
    with _connect(path, scope, write=True) as db:
        row = db.execute(
            """
            SELECT s.source_id, s.module_id, s.kind, s.selector, documents.title,
                   s.activity_url, s.modified, s.retrieved_at, s.text_sha256, s.text_capped, s.id
            FROM sources AS s LEFT JOIN documents ON documents.rowid = s.id
            WHERE s.source_id = ?
        """,
            (source_id,),
        ).fetchone()
        if row is None:
            raise MoodleBridgeError("index_source_not_found", "Source not found in this index.")
        entry = _index_entry(row)
        if entry.snapshot_token != snapshot_token:
            raise MoodleBridgeError(
                "index_snapshot_changed", "Snapshot changed; list the index again."
            )
        db.execute("DELETE FROM documents WHERE rowid = ?", (row[10],))
        db.execute("DELETE FROM sources WHERE id = ?", (row[10],))
        count = db.execute("SELECT count(*) FROM sources").fetchone()[0]
    return IndexRemoval(scope, source_id, entry.retrieved_at, snapshot_token, count)


def read_index_source(
    client: MoodleClient, path: Path, scope: IndexScope, source_id: str, *, snapshot_token: str
) -> KnowledgeSource:
    """Resolve one selected local snapshot to a fresh Moodle read; never return cached text."""
    if not isinstance(source_id, str) or not re.fullmatch(r"[0-9a-f]{64}", source_id):
        raise MoodleBridgeError("invalid_index_source", "Use an exact 64-character source ID.")
    if not isinstance(snapshot_token, str) or not re.fullmatch(r"[0-9a-f]{64}", snapshot_token):
        raise MoodleBridgeError(
            "invalid_index_snapshot", "Use the exact snapshot token from listing."
        )
    if client.base.value != scope.site or client.site.user_id != scope.user_id:
        raise MoodleBridgeError("index_scope_mismatch", "Configured account or site has changed.")
    with _connect(path, scope, write=False) as db:
        row = db.execute(
            """
            SELECT s.source_id, s.module_id, s.kind, s.selector, documents.title,
                   s.activity_url, s.modified, s.retrieved_at, s.text_sha256, s.text_capped
            FROM sources AS s LEFT JOIN documents ON documents.rowid = s.id
            WHERE s.source_id = ?
        """,
            (source_id,),
        ).fetchone()
        if row is None:
            raise MoodleBridgeError("index_source_not_found", "Source not found in this index.")
        entry = _index_entry(row)
        if entry.snapshot_token != snapshot_token:
            raise MoodleBridgeError(
                "index_snapshot_changed", "Snapshot changed; list the index again."
            )
    if client.info().user_id != scope.user_id:
        raise MoodleBridgeError("index_scope_mismatch", "Authenticated account has changed.")
    chapter: int | None = None
    file: str | None = None
    if entry.kind in ("page", "book_chapter"):
        if not isinstance(entry.selector, str) or not re.fullmatch(
            r"[1-9][0-9]{0,18}", entry.selector
        ):
            raise MoodleBridgeError("invalid_index", "Invalid stored activity selector.")
        if entry.kind == "book_chapter":
            chapter = int(entry.selector)
    elif entry.kind == "file":
        if not isinstance(entry.selector, str):
            raise MoodleBridgeError("invalid_index", "Invalid stored file selector.")
        file = entry.selector
    else:
        raise MoodleBridgeError("invalid_index", "Unsupported stored activity kind.")
    source = read_activity(client, scope.course_id, entry.module_id, chapter_id=chapter, file=file)
    if source.source_id != source_id:
        raise MoodleBridgeError(
            "index_source_changed", "Current activity identity differs from selection."
        )
    return source
