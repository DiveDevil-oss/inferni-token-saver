"""Reading only the parts of files the AI needs, inside the folders the user allowed."""
from __future__ import annotations

import fnmatch
import os
import re
from collections.abc import Iterator
from pathlib import Path

MAX_LINE_CHARS = 400
MAX_FILE_BYTES = 50 * 1024 * 1024      # never read more than this from one file
SKIP_DIRS = {".git", ".hg", ".svn", "node_modules", ".venv", "venv", "__pycache__", ".mypy_cache",
             ".pytest_cache", ".ruff_cache", ".idea", ".vs", "dist", "build", ".next", ".cache", "site-packages"}
# Files that hold secrets. The AI can't read or search these at all.
SECRET_NAMES = [".env", ".env.*", "*.pem", "*.key", "*.pfx", "*.p12", "id_rsa*", "id_ed25519*", "id_ecdsa*",
                "*.kdbx", "credentials*", "secrets.*", ".netrc", ".git-credentials", ".pypirc", "*.keystore"]
REDACTED = "[redacted]"
_SECRET_PATTERNS = [
    # KEY = value, where KEY contains a secret-sounding word (DISCORD_TOKEN, api-key, ...) but not as part of a
    # longer word ("Authored-By", "tokens:")
    re.compile(r"(?i)((?<![a-z])(?:api[_-]?key|access[_-]?key|token|secret|password|passwd|pwd|authorization)"
               r"(?![a-z])[\w-]*\s*[=:]\s*)(['\"]?)([^\s'\"]{6,})"),
    re.compile(r"[MNO][A-Za-z\d_-]{23,25}\.[A-Za-z\d_-]{6}\.[A-Za-z\d_-]{27,}"),      # Discord bot token
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr|github_pat)_[A-Za-z0-9_]{30,}\b"),          # GitHub
    re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}\b"),                          # OpenAI / Anthropic keys
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),                                              # AWS access key
    re.compile(r"https://(?:\w+\.)?discord(?:app)?\.com/api/webhooks/\d+/[\w-]+"),
]



def expand_braces(glob: str) -> list[str]:
    """'*.{js,ts}' -> ['*.js', '*.ts'] (fnmatch has no braces). Nested braces work too."""
    m = re.search(r"\{([^{}]*)\}", glob)
    if not m:
        return [glob]
    out: list[str] = []
    for part in m.group(1).split(","):
        out += expand_braces(glob[:m.start()] + part + glob[m.end():])
    return list(dict.fromkeys(out))  # nested braces can repeat a pattern

class FileError(ValueError):
    pass


def estimate_tokens(text_or_chars: str | int) -> int:
    """About 4 characters per token for English text and code. An estimate, not an exact count."""
    n = text_or_chars if isinstance(text_or_chars, int) else len(text_or_chars)
    return max(1, round(n / 4))


def redact(text: str) -> str:
    for i, pat in enumerate(_SECRET_PATTERNS):
        if i == 0:
            text = pat.sub(lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}", text)
        else:
            text = pat.sub(REDACTED, text)
    return text


def is_secret_file(path: Path) -> bool:
    name = path.name.lower()
    return any(fnmatch.fnmatch(name, pat) for pat in SECRET_NAMES)


class Files:
    def __init__(self, roots: list[Path]) -> None:
        self.roots = [r.resolve() for r in roots]

    def resolve(self, raw: str, want: str = "any") -> Path:
        """An allowed, existing path. ``want`` is "file", "dir" or "any"."""
        if not raw or not raw.strip():
            raise FileError("Give a file or folder path")
        p = Path(os.path.expandvars(raw.strip().strip('"'))).expanduser()
        if not p.is_absolute():
            if len(self.roots) != 1:
                raise FileError("Use a full path, for example " + str(self.roots[0] / "notes.txt"))
            p = self.roots[0] / p
        try:
            p = p.resolve()
        except OSError as e:
            raise FileError(f"Can't open {p}: {e}") from e
        if not any(p == r or r in p.parents for r in self.roots):
            allowed = ", ".join(str(r) for r in self.roots)
            raise FileError(f"{p} is outside the folders Inferni Token Saver may read ({allowed}). "
                            "Add its folder to roots in the config to allow it.")
        if not p.exists():
            raise FileError(f"Not found: {p}")
        if want == "file" and not p.is_file():
            raise FileError(f"Not a file: {p}")
        if want == "dir" and not p.is_dir():
            raise FileError(f"Not a folder: {p}")
        if p.is_file() and is_secret_file(p):
            raise FileError(f"{p.name} holds secrets, so it can't be read")
        return p

    # ---------------------------------------------------------------- reading
    @staticmethod
    def is_text(path: Path) -> bool:
        try:
            with open(path, "rb") as f:
                chunk = f.read(8192)
        except OSError:
            return False
        if b"\x00" in chunk:
            return chunk.startswith((b"\xff\xfe", b"\xfe\xff"))  # UTF-16 has zeros but is text
        return True

    @staticmethod
    def read_text(path: Path, limit: int = MAX_FILE_BYTES) -> str:
        with open(path, "rb") as f:
            raw = f.read(limit)
        for bom, enc in ((b"\xef\xbb\xbf", "utf-8-sig"), (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16")):
            if raw.startswith(bom):
                return raw.decode(enc, errors="replace")
        return raw.decode("utf-8", errors="replace")

    def info(self, raw: str) -> dict[str, object]:
        p = self.resolve(raw)
        if p.is_dir():
            files = list(self._walk(p, "*", 5000))
            size = sum(f.stat().st_size for f in files if f.exists())
            return {"path": str(p), "type": "folder", "files": len(files), "size_kb": round(size / 1024, 1),
                    "tokens_if_read_whole": estimate_tokens(size)}
        size = p.stat().st_size
        out: dict[str, object] = {"path": str(p), "type": "file", "size_kb": round(size / 1024, 1)}
        if not self.is_text(p):
            out["text"] = False
            out["note"] = "Binary file: it can't be read as text"
            return out
        text = self.read_text(p)
        lines = text.count("\n") + (0 if text.endswith("\n") or not text else 1)
        out.update({"text": True, "lines": lines, "tokens_if_read_whole": estimate_tokens(text)})
        out["advice"] = ("Small: fine to read whole with read_lines" if estimate_tokens(text) < 2000 else
                         "Large: use search_files, read_lines for a part, or summarize_file instead of reading it all")
        return out

    def read_lines(self, raw: str, start: int, count: int) -> dict[str, object]:
        p = self.resolve(raw, "file")
        if not self.is_text(p):
            raise FileError(f"{p.name} is a binary file")
        lines = self.read_text(p).splitlines()
        start = max(1, start)
        picked = lines[start - 1:start - 1 + count]
        body = [f"{start + i}: {redact(line[:MAX_LINE_CHARS])}" for i, line in enumerate(picked)]
        out: dict[str, object] = {"path": str(p), "total_lines": len(lines), "lines": body}
        end = start + len(picked) - 1
        if end < len(lines):
            out["more"] = f"Lines {end + 1}-{len(lines)} not shown. Ask for them with start={end + 1}."
        return out

    # ---------------------------------------------------------------- searching
    def _walk(self, folder: Path, glob: str, limit: int) -> Iterator[Path]:
        n = 0
        pats = [p.lower().removeprefix("**/") for p in expand_braces(glob)]
        for dirpath, dirnames, filenames in os.walk(folder):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
            for name in sorted(filenames):
                rel = (Path(dirpath) / name).relative_to(folder).as_posix().lower()
                if any(fnmatch.fnmatch(rel if "/" in p else name.lower(), p) for p in pats):
                    p = Path(dirpath) / name
                    if not is_secret_file(p):
                        yield p
                        n += 1
                        if n >= limit:
                            return

    def list_folder(self, raw: str, glob: str = "*", max_entries: int = 200) -> dict[str, object]:
        p = self.resolve(raw, "dir")
        entries = []
        for f in self._walk(p, glob, max_entries + 1):
            try:
                entries.append({"file": str(f.relative_to(p)), "kb": round(f.stat().st_size / 1024, 1)})
            except OSError:
                continue
        out: dict[str, object] = {"folder": str(p), "files": entries[:max_entries]}
        if len(entries) > max_entries:
            out["more"] = f"Only the first {max_entries} files are shown. Narrow it with glob, e.g. '*.py'."
        return out

    def search(self, raw: str, query: str, regex: bool = False, glob: str = "*", max_results: int = 50,
               context: int = 0) -> dict[str, object]:
        if not query:
            raise FileError("Give some text to search for")
        try:
            pat = re.compile(query if regex else re.escape(query), re.IGNORECASE)
        except re.error as e:
            raise FileError(f"Bad pattern: {e}") from e
        p = self.resolve(raw)
        targets = [p] if p.is_file() else self._walk(p, glob, 20000)
        results, files_hit, scanned = [], 0, 0
        for f in targets:
            if len(results) >= max_results:
                break
            try:
                if f.stat().st_size > MAX_FILE_BYTES or not self.is_text(f):
                    continue
                lines = self.read_text(f).splitlines()
            except OSError:
                continue
            scanned += 1
            where = str(f.relative_to(p)) if p.is_dir() else f.name
            # Matches whose context windows touch or overlap are merged into one block (no repeated lines).
            blocks: list[list[int]] = []   # [lo, hi, first_match_line, last_match_line]
            for i, line in enumerate(lines):
                if pat.search(line):
                    lo, hi = max(0, i - context), min(len(lines), i + context + 1)
                    if blocks and lo < blocks[-1][1]:
                        blocks[-1][1] = hi
                        blocks[-1][3] = i + 1
                    else:
                        if len(results) + len(blocks) >= max_results:
                            break
                        blocks.append([lo, hi, i + 1, i + 1])
            for lo, hi, first, last in blocks:
                snippet = [redact(lines[j][:MAX_LINE_CHARS]) for j in range(lo, hi)]
                entry: dict[str, object] = {"file": where, "line": first,
                                            "text": snippet[0] if len(snippet) == 1 else snippet}
                if last != first:   # merged block: say which lines it covers
                    entry["lines"] = f"{lo + 1}-{hi}"
                results.append(entry)
            files_hit += bool(blocks)
        out: dict[str, object] = {"searched": str(p), "files_scanned": scanned, "files_with_matches": files_hit,
                                  "matches": results}
        if len(results) >= max_results:
            out["more"] = f"Stopped at {max_results} matches. Search for something more specific."
        if not results:
            out["note"] = "No matches"
        return out
