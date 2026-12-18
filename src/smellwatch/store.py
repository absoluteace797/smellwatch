"""SQLite time-series store. One row per (commit, file) that changed; state is replayed on read."""
from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS commits (
    sha TEXT PRIMARY KEY, ts INTEGER NOT NULL, author TEXT, subject TEXT);
CREATE TABLE IF NOT EXISTS files (
    sha TEXT NOT NULL, path TEXT NOT NULL, loc INTEGER, comments INTEGER, cx INTEGER,
    churn INTEGER NOT NULL DEFAULT 0, deleted INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (sha, path));
CREATE TABLE IF NOT EXISTS smells (
    sha TEXT NOT NULL, path TEXT NOT NULL, category TEXT NOT NULL, n INTEGER NOT NULL,
    PRIMARY KEY (sha, path, category));
CREATE INDEX IF NOT EXISTS idx_commits_ts ON commits(ts);
"""


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    return conn


def scanned_shas(conn: sqlite3.Connection) -> set[str]:
    return {r[0] for r in conn.execute("SELECT sha FROM commits")}


def last_scanned(conn: sqlite3.Connection) -> str | None:
    row = conn.execute("SELECT sha FROM commits ORDER BY ts DESC, rowid DESC LIMIT 1").fetchone()
    return row[0] if row else None


def save_commit(conn, commit, file_rows, smell_rows) -> None:
    """file_rows: (path, loc, comments, cx, churn, deleted); smell_rows: (path, category, n)."""
    with conn:
        conn.execute("INSERT OR REPLACE INTO commits VALUES (?,?,?,?)",
                     (commit.sha, commit.ts, commit.author, commit.subject))
        conn.executemany("INSERT OR REPLACE INTO files VALUES (?,?,?,?,?,?,?)",
                         [(commit.sha, *r) for r in file_rows])
        conn.executemany("INSERT OR REPLACE INTO smells VALUES (?,?,?,?)",
                         [(commit.sha, *r) for r in smell_rows])


def commits(conn):
    return conn.execute("SELECT sha, ts, author, subject FROM commits ORDER BY ts, rowid").fetchall()


def file_rows(conn, sha: str):
    return conn.execute("SELECT path, loc, comments, cx, churn, deleted FROM files WHERE sha=?", (sha,)).fetchall()


def smell_rows(conn, sha: str) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {}
    for path, cat, n in conn.execute("SELECT path, category, n FROM smells WHERE sha=?", (sha,)):
        out.setdefault(path, {})[cat] = n
    return out
