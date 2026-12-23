"""One local database (knowledge.db in the data folder) with everything search by meaning needs: for each chunk of
a file its place and its vector, never its text. find_code looks in one project, find_anything in all of them plus
handoffs, Claude's memory notes and rules.
"""
from __future__ import annotations

import contextlib
import math
import operator
import sqlite3
from array import array
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

DB_NAME = "knowledge.db"


@dataclass
class Source:
    """A folder to search. key: its name in the database. only: just these files, not the whole folder."""
    key: str
    kind: str
    root: Path
    only: list[Path] | None = None


def pack(vector: list[float]) -> bytes:
    """Scaled to length 1, so comparing two is one multiplication per number."""
    size = math.sqrt(sum(x * x for x in vector)) or 1.0
    return array("f", (x / size for x in vector)).tobytes()


def unpack(blob: bytes) -> array:
    out = array("f")
    out.frombytes(blob)
    return out


class KnowledgeDB:
    def __init__(self, path: Path, stamp: str) -> None:
        """stamp: embedding model and index version. Vectors made with another one are thrown away."""
        self.path = path
        self.stamp = stamp

    @contextlib.contextmanager
    def open(self) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=60)
        try:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS meta (name TEXT PRIMARY KEY, value TEXT);
                CREATE TABLE IF NOT EXISTS files (source TEXT, rel TEXT, mtime REAL, PRIMARY KEY (source, rel));
                CREATE TABLE IF NOT EXISTS chunks (source TEXT, rel TEXT, first INTEGER, last INTEGER, vector BLOB);
                CREATE INDEX IF NOT EXISTS chunk_place ON chunks (source, rel);
            """)
            row = db.execute("SELECT value FROM meta WHERE name = 'stamp'").fetchone()
            if not row or row[0] != self.stamp:
                with db:
                    db.execute("DELETE FROM chunks")
                    db.execute("DELETE FROM files")
                    db.execute("INSERT OR REPLACE INTO meta VALUES ('stamp', ?)", (self.stamp,))
            yield db
        finally:
            db.close()

    @staticmethod
    def known(db: sqlite3.Connection, source: str) -> dict[str, tuple[float, int]]:
        """rel -> (mtime, number of chunks)"""
        return {rel: (mtime, n) for rel, mtime, n in db.execute(
            "SELECT f.rel, f.mtime, (SELECT COUNT(*) FROM chunks c WHERE c.source = f.source AND c.rel = f.rel) "
            "FROM files f WHERE f.source = ?", (source,))}

    @staticmethod
    def forget(db: sqlite3.Connection, source: str, rels: list[str]) -> None:
        with db:
            db.executemany("DELETE FROM chunks WHERE source = ? AND rel = ?", [(source, r) for r in rels])
            db.executemany("DELETE FROM files WHERE source = ? AND rel = ?", [(source, r) for r in rels])

    @staticmethod
    def drop_gone(db: sqlite3.Connection) -> list[str]:
        """Throw away what is kept of folders that are deleted or renamed. When the folder above it is missing too, the
        drive may only be unplugged: then it stays."""
        keys = [k for (k,) in db.execute("SELECT source FROM files UNION SELECT source FROM chunks")]
        gone = []
        for key in keys:
            folder = Path(key.split("|")[0])
            if not folder.exists() and folder.parent.is_dir():
                gone.append(key)
        with db:
            db.executemany("DELETE FROM chunks WHERE source = ?", [(k,) for k in gone])
            db.executemany("DELETE FROM files WHERE source = ?", [(k,) for k in gone])
        return gone

    @staticmethod
    def put(db: sqlite3.Connection, source: str, rel: str, mtime: float,
            chunks: list[tuple[int, int, list[float]]]) -> None:
        with db:    # one file at a time: a first index that is stopped halfway carries on where it was
            db.execute("DELETE FROM chunks WHERE source = ? AND rel = ?", (source, rel))
            db.executemany("INSERT INTO chunks VALUES (?, ?, ?, ?, ?)",
                           [(source, rel, a, b, pack(v)) for a, b, v in chunks])
            db.execute("INSERT OR REPLACE INTO files VALUES (?, ?, ?)", (source, rel, mtime))

    @staticmethod
    def nearest(db: sqlite3.Connection, sources: list[str], vector: list[float],
                limit: int) -> list[tuple[float, str, str, int, int]]:
        want = unpack(pack(vector))
        scored = []
        for source in sources:
            for rel, a, b, blob in db.execute("SELECT rel, first, last, vector FROM chunks WHERE source = ?",
                                              (source,)):
                scored.append((sum(map(operator.mul, want, unpack(blob))), source, rel, a, b))
        scored.sort(reverse=True)
        return scored[:limit]


def all_sources(workspace: Path | None, data_dir: Path, claude_dir: Path) -> list[Source]:
    """Every project in the workspace, the handoffs, Claude's memory notes and its rules."""
    from .files import SKIP_DIRS
    out: list[Source] = []
    if workspace and workspace.is_dir():
        real = workspace.resolve()
        for p in sorted(real.iterdir()):
            if p.is_dir() and not p.name.startswith((".", "_")) and p.name not in SKIP_DIRS:
                out.append(Source(str(p.resolve()), "project", p.resolve()))
        out.append(Source(f"{real}|notes", "projects list", real, sorted(real.glob("*.md"))))
    if (data_dir / "handoffs").is_dir():
        root = (data_dir / "handoffs").resolve()
        out.append(Source(str(root), "handoff", root))
    if claude_dir.is_dir():
        root = claude_dir.resolve()
        notes = [p for p in sorted(root.glob("projects/*/memory/*.md")) if "scratch-workspaces" not in str(p)]
        out.append(Source(f"{root}|notes", "memory and rules", root, [*root.glob("CLAUDE.md"), *notes]))
    return out
