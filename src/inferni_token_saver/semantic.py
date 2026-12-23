"""Search by meaning and by words: find_code splits a project's text files into small chunks, has a local embedding
model turn each into a vector, indexes their words, and returns the chunks that fit a question best ("where is the
guard re-pointed?"). Without the embedding model it still finds words.

The index is a local database (knowledge.py), and only files that changed since the last
search are indexed again. Results are file paths with line ranges and a short preview, so Claude reads only
those lines.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

from .files import Files, is_secret_file, redact
from .knowledge import DB_NAME, KnowledgeDB, Source
from .model import LocalModel, ModelError

CHUNK_LINES = 40
CHUNK_CHARS = 2000    # what is embedded of a chunk: a longer one is cut in two, so nothing goes unseen
MIN_TAIL_LINES = 10  # a shorter last piece is joined to the chunk before it
MIN_CHUNK_CHARS = 20
INDEX_VERSION = 4  # bump when chunking or the embedded text changes, so old indexes are rebuilt
MAX_FILE_BYTES = 300_000
MAX_MANUAL_BYTES = 1_500_000     # one page of a manual can be long (Node's fs)
MAX_CHUNKS = 4000    # per project searched by meaning; the rest is searched by words only
MAX_WORD_CHUNKS = 60_000
BATCH = 32
TEXT_SUFFIXES = {".py", ".pyw", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".html", ".css", ".scss", ".md",
                 ".txt", ".toml", ".ini", ".cfg", ".yaml", ".yml", ".json", ".ps1", ".psm1", ".bat", ".cmd", ".sh",
                 ".go", ".rs", ".java", ".kt", ".cs", ".c", ".h", ".cpp", ".hpp", ".rb", ".php", ".lua", ".sql",
                 ".vue", ".svelte", ".mdx", ".rst"}
SKIP_NAMES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "uv.lock", "Cargo.lock"}


_DATA = re.compile(r"data:[\w/+.-]+;base64,[A-Za-z0-9+/=]{100,}")
_START = re.compile(r"(async def|def|class|function|export|const|pub|fn|impl|@|#{1,4} )")


def _chunks(lines: list[str]) -> list[tuple[int, int, str]]:
    """Pieces of at most CHUNK_LINES lines and CHUNK_CHARS characters: (first line, last line, text). A cut is made
    before a function, class or heading when one is near. A short tail joins the chunk before it, so a 1-line leftover
    can't outrank real code on a vague match. Pictures in text and pieces that are nearly all numbers are left out."""
    lines = [_DATA.sub("data:", line) if len(line) > 100 else line for line in lines]
    out: list[tuple[int, int, str]] = []
    start = 0
    while start < len(lines):
        end, size = start, 0
        while end < len(lines) and end - start < CHUNK_LINES and (end == start or size + len(lines[end]) < CHUNK_CHARS):
            size += len(lines[end]) + 1
            end += 1
        left = lines[end:end + MIN_TAIL_LINES]
        if left and len(left) < MIN_TAIL_LINES and size + sum(map(len, left)) + len(left) <= CHUNK_CHARS:
            end = len(lines)
        elif left:
            for cut in range(end, start + (end - start) * 2 // 3, -1):
                if _START.match(lines[cut]):
                    end = cut
                    break
        text = "\n".join(lines[start:end]).strip()
        for at in range(0, len(text), CHUNK_CHARS):     # more than one only for a single very long line
            piece = text[at:at + CHUNK_CHARS]
            if len(piece) > MIN_CHUNK_CHARS and sum(map(str.isalpha, piece)) * 5 > len(piece):
                out.append((start + 1, end, piece))
        start = end
    return out


def _not_ignored(root: Path) -> set[str] | None:
    """The files git doesn't ignore (ignored ones are often logins and data), or None when git can't tell."""
    try:
        r = subprocess.run(["git", "-C", str(root), "ls-files", "-coz", "--exclude-standard"],
                           capture_output=True, timeout=60, stdin=subprocess.DEVNULL,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return None
    names = {n for n in r.stdout.decode("utf-8", "replace").split("\0") if n}
    return names if r.returncode == 0 and names else None


class CodeIndex:
    def __init__(self, files: Files, model: LocalModel, embed_model: str, folder: Path) -> None:
        """folder: the data folder, where the database is kept."""
        self.files = files
        self.model = model
        self.embed_model = embed_model
        self.db = KnowledgeDB(folder / DB_NAME, f"{INDEX_VERSION}|{embed_model}")

    def _candidates(self, source: Source) -> list[tuple[str, Path]]:
        if source.only is not None:
            return [(f.relative_to(source.root).as_posix(), f) for f in source.only]
        listed = _not_ignored(source.root)
        out = []
        for f in self.files._walk(source.root, "*", 20_000):
            rel = f.relative_to(source.root).as_posix()
            if listed is None or rel in listed:
                out.append((rel, f))
        return out

    def update(self, db, source: Source) -> dict[str, object]:
        """Bring one source up to date. Past MAX_CHUNKS files are indexed by their words
        only, past MAX_WORD_CHUNKS they are left out, and both are said."""
        old = self.db.known(db, source.key)
        todo: list[tuple[str, float, list[tuple[int, int, str]], bool]] = []
        keep: set[str] = set()
        total = left_out = words_only = 0
        for rel, f in self._candidates(source):
            if (f.suffix.lower() not in TEXT_SUFFIXES or f.name in SKIP_NAMES or ".min." in f.name
                    or is_secret_file(f)):
                continue
            try:
                st = f.stat()
                if st.st_size > (MAX_MANUAL_BYTES if source.kind == "manual" else MAX_FILE_BYTES):
                    continue
                if rel in old and abs(old[rel][0] - st.st_mtime) < 0.001:
                    chunks, count = None, old[rel][1]
                else:
                    chunks = _chunks(redact(self.files.read_text(f)).splitlines())
                    count = len(chunks)
            except OSError:
                continue
            if total + count > MAX_WORD_CHUNKS:
                left_out += 1
                continue
            by_meaning = total + count <= MAX_CHUNKS
            words_only += not by_meaning
            total += count
            keep.add(rel)
            if chunks is not None:
                todo.append((rel, st.st_mtime, chunks, by_meaning))
        gone = [rel for rel in old if rel not in keep]
        if gone:
            self.db.forget(db, source.key, gone)
        no_model = ""
        for rel, mtime, chunks, by_meaning in todo:
            vectors: list[list[float]] = []
            for i in range(0, len(chunks) if by_meaning else 0, BATCH):
                if not no_model:
                    try:
                        vectors += self.model.embed([f"{rel}\n{c[2]}" for c in chunks[i:i + BATCH]],
                                                    self.embed_model)
                    except ModelError as e:
                        no_model = str(e)
            if no_model and by_meaning:
                vectors, mtime = [], 0.0    # found by its words for now; the vectors follow once the model is back
            self.db.put(db, source.key, rel, mtime,
                        [(*c, v) for c, v in zip(chunks, vectors or [None] * len(chunks), strict=True)])
        out: dict[str, object] = {"files": len(keep), "chunks": total, "updated_now": len(todo)}
        if no_model:
            out["by_words_only"] = no_model
        if words_only:
            out["files_by_words_only"] = words_only
        if left_out:
            out["files_left_out"] = left_out
        return out

    def _vector(self, query: str) -> list[float] | None:
        try:
            return self.model.embed([query], self.embed_model, query=True)[0]
        except ModelError:
            return None     # no embedding model: search by words

    def _text(self, path: Path, a: int, b: int) -> str:
        try:
            return redact("\n".join(self.files.read_text(path).splitlines()[a - 1:b])).strip()
        except OSError:
            return ""

    def search(self, raw_path: str, query: str, max_results: int = 8) -> dict[str, object]:
        root = self.files.resolve(raw_path, "dir")
        source = Source(str(root), "project", root)
        with self.db.open() as db:
            indexed = self.update(db, source)
            qv = self._vector(query)
            found = self.db.find(db, [source.key], query, qv, max_results)
        results = [{"file": rel, "lines": f"{a}-{b}", "score": round(score, 3),
                    "preview": self._text(root / rel, a, b).split("\n")[0][:160]}
                   for score, _s, rel, a, b in found]
        return {"project": str(root), "results": results, "indexed": indexed,
                "hint": "Read only the line ranges you need with read_lines."}

    def fill(self, sources: list[Source], say=None) -> dict[str, int]:
        """Bring the database up to date for all sources, and drop the folders that no longer exist."""
        total = {"files": 0, "chunks": 0, "updated_now": 0, "files_left_out": 0}
        with self.db.open() as db:
            for key in self.db.drop_gone(db):
                if say:
                    say(f"gone, dropped: {key}")
            for source in sources:
                done = self.update(db, source)
                for k in total:
                    total[k] += int(done.get(k, 0))
                if say:
                    say(f"{source.kind}: {source.root.name}: {done}")
        return total

    def search_all(self, sources: list[Source], query: str, max_results: int = 8,
                   text_chars: int = 400) -> dict[str, object]:
        indexed = self.fill(sources)
        by_key = {s.key: s for s in sources}
        qv = self._vector(query)
        with self.db.open() as db:
            found = self.db.find(db, list(by_key), query, qv, max_results)
        results = []
        for score, key, rel, a, b in found:
            path = by_key[key].root / rel
            results.append({"path": str(path), "lines": f"{a}-{b}", "from": by_key[key].kind,
                            "score": round(score, 3), "text": self._text(path, a, b)[:text_chars]})
        return {"results": results, "indexed": indexed,
                "hint": "Texts are cut short. Read the line ranges you need with read_lines."}
