"""Project persistence.

* Project documents (regions, designs, rates, settings) are JSON stored in a
  SQLite table - simple, transactional, and safe for concurrent requests
  (WAL mode + a short busy timeout).
* Media (normalised view images, cached renders) live on disk under
  ``DATA_DIR/projects/<project_id>/``.
* Every save bumps ``version``. Saves carrying a stale version are rejected
  (optimistic concurrency), so two tabs/users cannot silently overwrite each
  other's edits.
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

DATA_DIR = Path(os.environ.get("DATA_DIR", Path(__file__).resolve().parents[2] / "data"))
DB_PATH = DATA_DIR / "projects.db"

# Re-entrant: request handlers hold the lock across read-modify-save, and
# save() takes it again.
_locks: dict[str, threading.RLock] = {}
_locks_guard = threading.Lock()


class VersionConflict(Exception):
    pass


def project_lock(pid: str) -> threading.RLock:
    with _locks_guard:
        return _locks.setdefault(pid, threading.RLock())


@contextmanager
def _db():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init():
    with _db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS projects (
            id TEXT PRIMARY KEY, name TEXT, created_at REAL, updated_at REAL, doc TEXT)""")


def project_dir(pid: str) -> Path:
    if not pid.replace("_", "").isalnum():
        raise ValueError("bad id")
    d = DATA_DIR / "projects" / pid
    d.mkdir(parents=True, exist_ok=True)
    return d


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def create(name: str) -> dict:
    now = time.time()
    doc = {
        "id": new_id("p"), "name": name or "My house", "created_at": now, "updated_at": now, "version": 1,
        "views": [],
        "designs": [{"id": new_id("d"), "name": "Design A", "assignments": {}}],
        "rates": {}, "settings": {"contingency_pct": 5.0, "tax_pct": 18.0},
    }
    with _db() as c:
        c.execute("INSERT INTO projects VALUES (?,?,?,?,?)", (doc["id"], doc["name"], now, now, json.dumps(doc)))
    project_dir(doc["id"])
    return doc


def get(pid: str) -> dict | None:
    with _db() as c:
        row = c.execute("SELECT doc FROM projects WHERE id=?", (pid,)).fetchone()
    return json.loads(row[0]) if row else None


def save(doc: dict, expected_version: int | None = None) -> dict:
    """Persist a project. Bumps version; rejects stale writes."""
    with project_lock(doc["id"]):
        current = get(doc["id"])
        if current is None:
            raise KeyError(doc["id"])
        if expected_version is not None and int(expected_version) != int(current.get("version", 1)):
            raise VersionConflict(current.get("version"))
        doc["version"] = int(current.get("version", 1)) + 1
        doc["updated_at"] = time.time()
        doc["created_at"] = current.get("created_at", doc["updated_at"])
        with _db() as c:
            c.execute("UPDATE projects SET name=?, updated_at=?, doc=? WHERE id=?",
                      (doc.get("name"), doc["updated_at"], json.dumps(doc), doc["id"]))
    return doc


def list_projects(ids: list[str] | None = None) -> list[dict]:
    with _db() as c:
        if ids:
            q = "SELECT doc FROM projects WHERE id IN (%s) ORDER BY updated_at DESC" % ",".join("?" * len(ids))
            rows = c.execute(q, ids).fetchall()
        else:
            rows = c.execute("SELECT doc FROM projects ORDER BY updated_at DESC LIMIT 100").fetchall()
    out = []
    for (raw,) in rows:
        d = json.loads(raw)
        out.append({"id": d["id"], "name": d["name"], "updated_at": d["updated_at"],
                    "views": len(d.get("views", [])), "designs": len(d.get("designs", [])),
                    "thumb_view": d["views"][0]["id"] if d.get("views") else None})
    return out


def delete(pid: str) -> bool:
    with _db() as c:
        n = c.execute("DELETE FROM projects WHERE id=?", (pid,)).rowcount
    shutil.rmtree(DATA_DIR / "projects" / pid, ignore_errors=True)
    return n > 0
