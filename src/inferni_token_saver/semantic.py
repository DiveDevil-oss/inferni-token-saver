"""Search by meaning: find_code splits a project's text files into small chunks, has a local embedding model
turn each into a vector, and returns the chunks closest to a question ("where is the guard re-pointed?").

The index is a local database (knowledge.py), and only files that changed since the last
search are embedded again.Results are file paths with line ranges and a short preview, so Claude reads only
those lines.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

from .files import Files, is_secret_file, redact
from .knowledge import DB_NAME, KnowledgeDB, Source
from .model import LocalModel

CHUNK_LINES = 40
MIN_TAIL_LINES = 10  # a shorter last piece is joined to the chunk before it
MIN_CHUNK_CHARS = 20
INDEX_VERSION = 3  # bump when chunking or the embedded text changes, so old indexes are rebuilt
MAX_FILE_BYTES = 300_000
MAX_CHUNKS = 4000
BATCH = 32
TEXT_SUFFIXES = {".py", ".pyw", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".html", ".css", ".scss", ".md",
                 ".txt", ".toml", ".ini", ".cfg", ".yaml", ".yml", ".json", ".ps1", ".psm1", ".bat", ".cmd", ".sh",
                 ".go", ".rs", ".java", ".kt", ".cs", ".c", ".h", ".cpp", ".hpp", ".rb", ".php", ".lua", ".sql",
                 ".vue", ".svelte"}
SKIP_NAMES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "uv.lock", "Cargo.lock"}


def _chunks(lines: list[str]) -> list[tuple[int, int, str]]:
    """Split into CHUNK_LINES-line chunks. A short tail joins the chunk before it, so a 1-line leftover
    can't outrank real code on a vague match."""
    starts = list(range(0, len(lines), CHUNK_LINES))
    if len(starts) > 1 and len(lines) - starts[-1] < MIN_TAIL_LINES:
        starts.pop()
    out = []
    for i, start in enumerate(starts):
        end = starts[i + 1] if i + 1 < len(starts) else len(lines)
        text = "\n".join(lines[start:end]).strip()
        if len(text) > MIN_CHUNK_CHARS:
            out.append((start + 1, end, text))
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
        """Bring one source up to date. Files past MAX_CHUNKS are left out, and that is said."""
        old = self.db.known(db, source.key)
        todo: list[tuple[str, float, list[tuple[int, int, str]]]] = []
        keep: set[str] = set()
        total = left_out = 0
        for rel, f in self._candidates(source):
            if (f.suffix.lower() not in TEXT_SUFFIXES or f.name in SKIP_NAMES or ".min." in f.name
                    or is_secret_file(f)):
                continue
            try:
                st = f.stat()
                if st.st_size > MAX_FILE_BYTES:
                    continue
                if rel in old and abs(old[rel][0] - st.st_mtime) < 0.001:
                    chunks, count = None, old[rel][1]
                else:
                    chunks = _chunks(redact(self.files.read_text(f)).splitlines())
                    count = len(chunks)
            except OSError:
                continue
            if total + count > MAX_CHUNKS:
                left_out += 1
                continue
            total += count
            keep.add(rel)
            if chunks is not None:
                todo.append((rel, st.st_mtime, chunks))
        gone = [rel for rel in old if rel not in keep]
        if gone:
            self.db.forget(db, source.key, gone)
        for rel, mtime, chunks in todo:
            vectors: list[list[float]] = []
            for i in range(0, len(chunks), BATCH):
                vectors += self.model.embed([f"{rel}\n{c[2][:2000]}" for c in chunks[i:i + BATCH]],
                                            self.embed_model)
            self.db.put(db, source.key, rel, mtime,
                        [(a, b, v) for (a, b, _t), v in zip(chunks, vectors, strict=True)])
        out: dict[str, object] = {"files": len(keep), "chunks": total, "updated_now": len(todo)}
        if left_out:
            out["files_left_out"] = left_out
        return out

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
            qv = self.model.embed([query], self.embed_model, query=True)[0]
            found = self.db.nearest(db, [source.key], qv, max_results)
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
        qv = self.model.embed([query], self.embed_model, query=True)[0]
        with self.db.open() as db:
            found = self.db.nearest(db, list(by_key), qv, max_results)
        results = []
        for score, key, rel, a, b in found:
            path = by_key[key].root / rel
            results.append({"path": str(path), "lines": f"{a}-{b}", "from": by_key[key].kind,
                            "score": round(score, 3), "text": self._text(path, a, b)[:text_chars]})
        return {"results": results, "indexed": indexed,
                "hint": "Texts are cut short. Read the line ranges you need with read_lines."}
