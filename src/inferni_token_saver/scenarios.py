"""One-step tools for everyday jobs, so Claude doesn't have to read logs, projects or git history itself."""
from __future__ import annotations

import re
import shutil
import subprocess
from collections import Counter
from pathlib import Path

from .files import MAX_LINE_CHARS, FileError, Files, estimate_tokens, redact

LOG_TAIL_BYTES = 2 * 1024 * 1024
_ERROR = re.compile(r"\b(error|exception|traceback|critical|fatal|failed|failure|panic|unhandled|crash(ed)?)\b",
                    re.IGNORECASE)
_WARN = re.compile(r"\bwarn(ing)?\b", re.IGNORECASE)
_EXC_LINE = re.compile(r"^[\w.]+(Error|Exception|Exit|Interrupt|Failure)\b")
_FRAME = re.compile(r'^\s+File "(.+?)", line \d+, in (.+)$')
_LIBRARY = re.compile(r"[\\/](lib|lib64|site-packages|dist-packages)[\\/]|^<", re.IGNORECASE)
_ANY_EXC = re.compile(r"^[A-Za-z_][\w.]*(: |$)")      # any name, right after a traceback's indented lines
_HEADER = ("Exception occurred during processing of request", "Exception in thread ", "Exception ignored in")
_CHAIN = ("During handling of the above", "The above exception was")
_NOISE = re.compile(r"\d{4}-\d\d-\d\d[ T]\d\d:\d\d:\d\d([.,]\d+)?|\b0x[0-9a-f]+\b|\b\d+\b", re.IGNORECASE)

README_NAMES = ("readme.md", "readme.rst", "readme.txt", "readme")
MANIFESTS = ("pyproject.toml", "setup.cfg", "setup.py", "requirements.txt", "package.json", "cargo.toml", "go.mod",
             "pom.xml", "build.gradle", "dockerfile", "docker-compose.yml", "compose.yaml", "makefile", "bots.json")
ENTRY_NAMES = ("main.py", "app.py", "__main__.py", "bot.py", "run.py", "run_ui.py", "server.py", "manage.py",
               "index.js", "index.ts", "server.js", "main.js", "main.ts", "main.go", "main.rs", "program.cs")


# ====================================================================== logs
def _tail(path: Path) -> tuple[list[str], bool]:
    size = path.stat().st_size
    with open(path, "rb") as f:
        if size > LOG_TAIL_BYTES:
            f.seek(size - LOG_TAIL_BYTES)
        raw = f.read()
    text = Files.read_text(path) if size <= LOG_TAIL_BYTES else raw.decode("utf-8", errors="replace")
    lines = text.splitlines()
    if size > LOG_TAIL_BYTES:
        lines = lines[1:]          # first line is probably cut in half
    return lines, size > LOG_TAIL_BYTES


def _ends_traceback(line: str, before: str) -> bool:
    """True for the line that names the error, also when its name doesn't end in Error (ConnectTimeout)."""
    return bool(_EXC_LINE.match(line) or (before[:1] in (" ", "\t") and _ANY_EXC.match(line)))


def _traceback_facts(block: list[str], first: int) -> dict[str, str]:
    """What a traceback's last line leaves out: the error that started it, and the last line of the program's own
    code. `first` is the line number of the block's first line."""
    facts: dict[str, str] = {}
    errors = [(first + k, b.strip()) for k, b in enumerate(block)
              if k and _ends_traceback(b, block[k - 1])]
    if len(errors) > 1:
        facts["started_with"] = f"{errors[0][0]}: {redact(errors[0][1][:MAX_LINE_CHARS])}"
    for k in range(len(block) - 1, -1, -1):
        m = _FRAME.match(block[k])
        if m and not _LIBRARY.search(m[1]):
            code = block[k + 1].strip() if k + 1 < len(block) and not _FRAME.match(block[k + 1]) else ""
            name = re.split(r"[\\/]", m[1])[-1]
            facts["own_code"] = (f"{first + k + bool(code)}: {name}, in {m[2]}"
                                 + (f": {redact(code[:MAX_LINE_CHARS])}" if code else ""))
            break
    return facts


def scan_log(files: Files, raw_path: str) -> dict[str, object]:
    """Errors and warnings in a log, grouped so repeats count once, with the latest error in full."""
    path = files.resolve(raw_path, "file")
    if not files.is_text(path):
        raise FileError(f"{path.name} is a binary file")
    lines, cut = _tail(path)
    groups: dict[str, dict] = {}
    warnings = 0
    last_block: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith(_HEADER) and i + 1 < len(lines) and lines[i + 1].startswith("Traceback "):
            i += 1               # only announces the traceback under it
            continue
        if _ERROR.search(line):
            block = [line]
            is_tb = line.lstrip().startswith("Traceback")
            j = i + 1
            while j < len(lines) and len(block) < (200 if is_tb else 40):
                nxt = lines[j]
                chained = nxt.startswith(_CHAIN) or (nxt.startswith("Traceback ") and not block[-1].strip())
                # a blank line stands before and after "During handling of the above exception, ..."
                gap = (is_tb and not nxt.strip() and j + 1 < len(lines)
                       and (lines[j + 1].startswith(_CHAIN)
                            or (block[-1].startswith(_CHAIN) and lines[j + 1].startswith("Traceback "))))
                if nxt[:1] in (" ", "\t") or gap or (is_tb and (chained or _ends_traceback(nxt, block[-1]))):
                    block.append(nxt)
                    j += 1
                    continue
                break
            # the real message of a traceback is its last line
            message = block[-1] if len(block) > 1 and line.lstrip().startswith("Traceback") else line
            facts = _traceback_facts(block, i + 1) if is_tb else {}
            # the same message from another place in the program is another error
            place = facts.get("own_code", "").partition(": ")[2]
            key = _NOISE.sub("#", message.strip())[:200] + "|" + _NOISE.sub("#", place)[:200]
            g = groups.setdefault(key, {"message": redact(message.strip()[:MAX_LINE_CHARS]), "count": 0,
                                        "first_line": i + 1})
            g["count"] += 1
            g["last_line"] = i + 1
            g.update(facts)      # of the newest one
            last_block = [f"{i + 1 + k}: {redact(b[:MAX_LINE_CHARS])}" for k, b in enumerate(block)][-40:]
            i = j
            continue
        if _WARN.search(line):
            warnings += 1
        i += 1
    ordered = sorted(groups.values(), key=lambda g: g["last_line"], reverse=True)
    out: dict[str, object] = {
        "path": str(path),
        "lines_checked": len(lines),
        "errors": sum(g["count"] for g in groups.values()),
        "different_errors": len(groups),
        "warnings": warnings,
        "error_groups": ordered[:15],
        "latest_error": last_block,
        "last_lines": [f"{len(lines) - 14 + k}: {redact(x[:MAX_LINE_CHARS])}" for k, x in enumerate(lines[-15:])]
        if len(lines) >= 15 else [f"{k + 1}: {redact(x[:MAX_LINE_CHARS])}" for k, x in enumerate(lines)],
    }
    if cut:
        out["note"] = "Large log: only the last 2 MB were checked. Line numbers count from there."
    if not groups:
        out["summary"] = "No errors found" + (f" ({warnings} warnings)" if warnings else "")
    return out


def log_digest(scan: dict) -> str:
    """The parts of a log scan worth giving the local model."""
    parts = ["Error types (most frequent first, with how often each happened):"]
    for g in sorted(scan["error_groups"], key=lambda g: -g["count"]):
        text = f"- {g['count']} time{'s' * (g['count'] > 1)} (lines {g['first_line']}-{g['last_line']}): "
        if g.get("own_code"):        # citations as [L12]: a bare line number would be checked as a fact of the log
            line, _, place = g["own_code"].partition(": ")
            text += f"{place} [L{line}] failed with "
        text += g["message"]
        if g.get("started_with"):
            line, _, first = g["started_with"].partition(": ")
            text += f" (it started with {first} [L{line}])"
        parts.append(text)
    parts += ["", "Latest error in full:", *scan["latest_error"], "", "Last lines of the log:", *scan["last_lines"]]
    return "\n".join(parts)


# ====================================================================== projects
def project_material(files: Files, raw_path: str, budget_chars: int) -> tuple[Path, str]:
    """The files someone would open first to understand a project, trimmed to fit."""
    root = files.resolve(raw_path, "dir")
    all_files = list(files._walk(root, "*", 3000))
    exts = Counter((f.suffix.lower() or f.name.lower()) for f in all_files)
    top = sorted({f.relative_to(root).parts[0] + ("/" if len(f.relative_to(root).parts) > 1 else "")
                  for f in all_files})
    out = [f"Project folder: {root.name}", f"{len(all_files)} files. Most common types: "
           + ", ".join(f"{e} x{n}" for e, n in exts.most_common(10)),
           "Top level: " + ", ".join(top[:60])]

    def by_name(names: tuple[str, ...], depth: int) -> list[Path]:
        hits = [f for f in all_files if f.name.lower() in names and len(f.relative_to(root).parts) <= depth]
        return sorted(hits, key=lambda f: (len(f.relative_to(root).parts), str(f)))

    picks: list[tuple[Path, int]] = []
    picks += [(f, 300) for f in by_name(README_NAMES, 1)[:1]]
    picks += [(f, 120) for f in by_name(MANIFESTS, 2)[:6]]
    picks += [(f, 150) for f in by_name(ENTRY_NAMES, 2)[:5]]
    picks += [(f, 60) for f in by_name(("changelog.md", "changes.md", "todo.md"), 1)[:2]]
    used = sum(len(x) for x in out)
    for f, max_lines in picks:
        if used >= budget_chars:
            out.append("\n(more key files left out to fit)")
            break
        try:
            body = "\n".join(files.read_text(f).splitlines()[:max_lines])
        except OSError:
            continue
        body = body[: max(0, budget_chars - used)]
        out.append(f"\n===== {f.relative_to(root)} (first {max_lines} lines) =====\n{body}")
        used += len(body) + 80
    return root, "\n".join(out)


# ====================================================================== git
def git_material(files: Files, raw_path: str, commits: int, budget_chars: int) -> tuple[Path, str, int]:
    """Recent commits and uncommitted changes. Returns (folder, text, size of everything before trimming)."""
    root = files.resolve(raw_path, "dir")
    git = shutil.which("git")
    if not git:
        raise FileError("git isn't installed (or not on PATH)")

    def run(*args: str) -> str:
        r = subprocess.run([git, "-C", str(root), *args], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=60,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.returncode != 0:
            raise FileError((r.stderr or r.stdout).strip()[:300] or "git failed")
        return r.stdout

    try:
        run("rev-parse", "--is-inside-work-tree")
    except FileError as e:
        raise FileError(f"{root} isn't a git project") from e
    status = run("status", "--short", "--branch")
    log = run("log", f"-n{commits}", "--date=short", "--stat=120", "--format=%n### %h %ad %an%n%s%n%b")
    diff = run("diff", "HEAD") if len(status.strip().splitlines()) > 1 else ""
    full = len(status) + len(log) + len(diff)
    text = f"git status:\n{status}\nRecent commits (newest first):\n{log}"
    if diff:
        room = max(2000, budget_chars - len(text))
        text += "\nUncommitted changes (diff):\n" + diff[:room] + ("\n(diff cut short)" if len(diff) > room else "")
    return root, text[:budget_chars], estimate_tokens(full)
