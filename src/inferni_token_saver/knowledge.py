"""One local database (search.db in the data folder) with everything search needs: for each chunk of a file its
place, its vector (search by meaning) and an index of its words (search by words, SQLite's FTS5). Secrets are blanked
before anything is stored. find_code looks in one project, find_anything in all of them plus handoffs, Claude's memory
notes and rules.
"""
from __future__ import annotations

import contextlib
import math
import operator
import re
import sqlite3
from array import array
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

DB_NAME = "search.db"      # not knowledge.db: a copy of an older version still running would empty a changed one
POOL = 100                 # how many of the best by meaning and by words are joined
WORDS_WEIGHT = 0.75        # how much the words count next to the meaning; measured with evals/search_quality.py
RANK_SOFTENER = 10         # higher = the first places count less
_STOP = frozenset("a an and are as at be been but by can did do does for from had has have how i if in into is it its "
                  "me my no not of on or our so that the their them then there these they this to was we were what "
                  "when where which who why will with would you your".split())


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


def split_names(text: str) -> str:
    """readGuard and read_guard also as "read guard", so a plain question finds them."""
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text).replace("_", " ")


def words_query(question: str) -> str:
    """A question as an FTS5 search: any of its words will do, the rare ones count most. Empty: nothing to look for."""
    found = re.findall(r"\w+", f"{question} {split_names(question)}".lower())
    return " OR ".join(f'"{w}"' for w in dict.fromkeys(found) if w not in _STOP and len(w) > 1)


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
                CREATE TABLE IF NOT EXISTS chunks (id INTEGER PRIMARY KEY, source TEXT, rel TEXT, first INTEGER,
                                                   last INTEGER, vector BLOB);
                CREATE INDEX IF NOT EXISTS chunk_place ON chunks (source, rel);
            """)
            # Words only, without the text itself, where SQLite can also delete from such a table
            bare = ", content='', contentless_delete=1" if sqlite3.sqlite_version_info >= (3, 43) else ""
            db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS words USING fts5(path, body, "
                       f"tokenize='porter unicode61'{bare})")
            row = db.execute("SELECT value FROM meta WHERE name = 'stamp'").fetchone()
            if not row or row[0] != self.stamp:
                with db:
                    db.execute("DELETE FROM words")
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
            db.executemany("DELETE FROM words WHERE rowid IN (SELECT id FROM chunks WHERE source = ? AND rel = ?)",
                           [(source, r) for r in rels])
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
            db.executemany("DELETE FROM words WHERE rowid IN (SELECT id FROM chunks WHERE source = ?)",
                           [(k,) for k in gone])
            db.executemany("DELETE FROM chunks WHERE source = ?", [(k,) for k in gone])
            db.executemany("DELETE FROM files WHERE source = ?", [(k,) for k in gone])
        return gone

    @staticmethod
    def put(db: sqlite3.Connection, source: str, rel: str, mtime: float,
            chunks: list[tuple[int, int, str, list[float] | None]]) -> None:
        """chunks: first line, last line, text, vector (None: found by its words only)."""
        with db:    # one file at a time: a first index that is stopped halfway carries on where it was
            db.execute("DELETE FROM words WHERE rowid IN (SELECT id FROM chunks WHERE source = ? AND rel = ?)",
                       (source, rel))
            db.execute("DELETE FROM chunks WHERE source = ? AND rel = ?", (source, rel))
            path = f"{rel} {split_names(rel)}"
            for first, last, text, vector in chunks:
                row = db.execute("INSERT INTO chunks (source, rel, first, last, vector) VALUES (?, ?, ?, ?, ?)",
                                 (source, rel, first, last, pack(vector) if vector else None)).lastrowid
                db.execute("INSERT INTO words (rowid, path, body) VALUES (?, ?, ?)",
                           (row, path, f"{text}\n{split_names(text)}"))
            db.execute("INSERT OR REPLACE INTO files VALUES (?, ?, ?)", (source, rel, mtime))

    @staticmethod
    def nearest(db: sqlite3.Connection, sources: list[str], vector: list[float], limit: int) -> list[int]:
        """Chunk ids, closest in meaning first."""
        want = unpack(pack(vector))
        rows = [row for source in sources for row in db.execute(
            "SELECT id, vector FROM chunks WHERE source = ? AND vector IS NOT NULL", (source,))]
        try:
            import numpy as np
        except ImportError:     # works without, only slower
            scored = sorted(((sum(map(operator.mul, want, unpack(blob))), i) for i, blob in rows), reverse=True)
            return [i for _score, i in scored[:limit]]
        if not rows:
            return []
        table = np.frombuffer(b"".join(blob for _i, blob in rows), dtype="f4").reshape(len(rows), -1)
        order = np.argsort(-(table @ np.array(want, dtype="f4")), kind="stable")[:limit]
        return [rows[k][0] for k in order]

    @staticmethod
    def with_words(db: sqlite3.Connection, sources: list[str], question: str, limit: int) -> list[int]:
        """Chunk ids, best match on words first."""
        query = words_query(question)
        if not query or not sources:
            return []
        marks = ", ".join("?" * len(sources))
        return [i for (i,) in db.execute(
            f"SELECT c.id FROM words JOIN chunks c ON c.id = words.rowid WHERE words MATCH ? AND c.source IN ({marks}) "
            "ORDER BY bm25(words, 2.0, 1.0) LIMIT ?", (query, *sources, limit))]

    def find(self, db: sqlite3.Connection, sources: list[str], question: str, vector: list[float] | None,
             limit: int) -> list[tuple[float, str, str, int, int]]:
        """The best chunks by meaning and by words together. Score: 1 = first in both."""
        score: dict[int, float] = {}
        lists = [(self.with_words(db, sources, question, POOL), WORDS_WEIGHT)]
        if vector:
            lists.append((self.nearest(db, sources, vector, POOL), 1.0))
        for ids, weight in lists:
            for place, i in enumerate(ids):
                score[i] = score.get(i, 0.0) + weight * RANK_SOFTENER / (RANK_SOFTENER + place)
        most = sum(weight for _ids, weight in lists)
        if vector:      # a chunk without a vector can't score on meaning: its words count for both
            for i in lists[0][0]:
                if db.execute("SELECT vector IS NULL FROM chunks WHERE id = ?", (i,)).fetchone()[0]:
                    score[i] *= most / WORDS_WEIGHT
        best = sorted(score, key=lambda i: -score[i])[:limit]
        return [(score[i] / most, *db.execute("SELECT source, rel, first, last FROM chunks WHERE id = ?",
                                              (i,)).fetchone()) for i in best]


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
        # One real file can be reached through two folders (a junction), and chats without a project folder keep
        # their notes in a scratch folder, sometimes a copy of a project's note: each text once, projects first.
        notes, seen = [], set()
        for p in sorted(root.glob("projects/*/memory/*.md"), key=lambda p: ("scratch-workspaces" in str(p), str(p))):
            try:
                text = p.read_bytes()
            except OSError:
                continue
            if text not in seen:
                seen.add(text)
                notes.append(p)
        out.append(Source(f"{root}|notes", "memory and rules", root, [*root.glob("CLAUDE.md"), *notes]))
    return out
