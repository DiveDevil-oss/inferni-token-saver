"""Search by meaning: find_code splits a project's text files into small chunks, has a local embedding model
turn each into a vector, and returns the chunks closest to a question ("where is the guard re-pointed?").

The index lives under the data folder, one file per project folder, and only files that changed since the last
search are embedded again. Results are file paths with line ranges and a short preview, so Claude reads only
those lines.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

from .files import Files, redact
from .model import LocalModel

CHUNK_LINES = 40
MIN_TAIL_LINES = 10  # a shorter last piece is joined to the chunk before it
MIN_CHUNK_CHARS = 20
INDEX_VERSION = 2  # bump when chunking changes, so old indexes are rebuilt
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


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


class CodeIndex:
    def __init__(self, files: Files, model: LocalModel, embed_model: str, folder: Path) -> None:
        self.files = files
        self.model = model
        self.embed_model = embed_model
        self.folder = folder

    def _index_path(self, root: Path) -> Path:
        h = hashlib.sha1(f"{root}|{self.embed_model}".lower().encode()).hexdigest()[:16]
        return self.folder / f"{h}.json"

    def _load(self, path: Path) -> dict:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if (isinstance(data, dict) and isinstance(data.get("files"), dict)
                    and data.get("version") == INDEX_VERSION):
                return data
        except (OSError, ValueError):
            pass
        return {"files": {}}

    def update(self, root: Path) -> tuple[dict, int]:
        """Bring the index up to date. Returns (index, files embedded again)."""
        path = self._index_path(root)
        index = self._load(path)
        old = index["files"]
        new: dict[str, dict] = {}
        todo: list[tuple[str, float, list[tuple[int, int, str]]]] = []
        total = 0
        for f in self.files._walk(root, "*", 20_000):
            if f.suffix.lower() not in TEXT_SUFFIXES or f.name in SKIP_NAMES or ".min." in f.name:
                continue
            try:
                st = f.stat()
            except OSError:
                continue
            if st.st_size > MAX_FILE_BYTES:
                continue
            rel = f.relative_to(root).as_posix()
            prev = old.get(rel)
            if prev and abs(prev.get("mtime", 0) - st.st_mtime) < 0.001:
                new[rel] = prev
                total += len(prev["chunks"])
                continue
            try:
                text = redact(self.files.read_text(f))
            except OSError:
                continue
            chunks = _chunks(text.splitlines())
            if total + len(chunks) > MAX_CHUNKS:
                break
            total += len(chunks)
            todo.append((rel, st.st_mtime, chunks))
        for rel, mtime, chunks in todo:
            vectors: list[list[float]] = []
            for i in range(0, len(chunks), BATCH):
                batch = chunks[i:i + BATCH]
                vectors += self.model.embed([f"{rel}\n{c[2][:2000]}" for c in batch], self.embed_model)
            new[rel] = {"mtime": mtime, "chunks": [[a, b, [round(x, 5) for x in v]]
                                                   for (a, b, _t), v in zip(chunks, vectors, strict=True)]}
        index = {"version": INDEX_VERSION, "root": str(root), "embed_model": self.embed_model, "files": new}
        if todo or set(old) != set(new):
            self.folder.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(index), encoding="utf-8")
        return index, len(todo)

    def search(self, raw_path: str, query: str, max_results: int = 8) -> dict[str, object]:
        root = self.files.resolve(raw_path, "dir")
        index, refreshed = self.update(root)
        qv = self.model.embed([query], self.embed_model)[0]
        scored = []
        for rel, entry in index["files"].items():
            for a, b, v in entry["chunks"]:
                scored.append((_cosine(qv, v), rel, a, b))
        scored.sort(reverse=True)
        results = []
        for score, rel, a, b in scored[:max_results]:
            preview = ""
            try:
                lines = self.files.read_text(root / rel).splitlines()[a - 1:b]
                preview = next((ln.strip() for ln in lines if ln.strip()), "")[:160]
            except OSError:
                pass
            results.append({"file": rel, "lines": f"{a}-{b}", "score": round(score, 3), "preview": preview})
        chunks = sum(len(e["chunks"]) for e in index["files"].values())
        return {"project": str(root), "results": results, "indexed": {"files": len(index["files"]),
                "chunks": chunks, "updated_now": refreshed},
                "hint": "Read only the line ranges you need with read_lines."}
