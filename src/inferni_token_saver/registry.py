"""Project memory: a PROJECTS.md in the workspace folder listing every project and its current state.

A new chat reads this one small file instead of exploring every project. Facts (type, description, git state,
last change, recently edited files) are collected automatically; status, notes and next steps are written by
Claude through ``update_project``. A Claude Code PostToolUse hook (``--project-hook``) records each edit, and a
SessionStart hook (``--session-hook``) hands the file to Claude at the start of a chat.
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

SKIP_DIRS = {".git", ".venv", "venv", "env", "node_modules", "__pycache__", ".idea", ".vscode", "dist", "build",
             ".pytest_cache", ".mypy_cache", ".ruff_cache", "site-packages", "backups"}
MAX_RECENT = 8
MAX_SCAN_FILES = 20_000
MARKERS = {"pyproject.toml": "Python", "setup.py": "Python", "requirements.txt": "Python",
           "package.json": "Node", "Cargo.toml": "Rust", "go.mod": "Go", "pom.xml": "Java",
           "build.gradle": "Java", "Dockerfile": "Docker", "index.html": "Web"}
STATUSES = ("active", "paused", "done", "idea", "broken")
STATE_FILE = ".project-memory.json"
DOC_FILE = "PROJECTS.md"


class RegistryError(ValueError):
    pass


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def _norm(p: str | Path) -> str:
    return os.path.normcase(os.path.abspath(str(p)))


def _git(root: Path, *args: str) -> str | None:
    try:
        r = subprocess.run(["git", "--no-optional-locks", "-C", str(root), *args], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def _git_facts(root: Path) -> dict | None:
    """Branch, uncommitted files and last commit, or None when git gives no answer."""
    status = _git(root, "status", "--porcelain")
    if status is None:
        return None
    last = _git(root, "log", "-1", "--date=format-local:%Y-%m-%d %H:%M", "--format=%cd%x09%s (%cs)") or ""
    when, _, commit = last.partition("\t")
    return {"branch": _git(root, "rev-parse", "--abbrev-ref", "HEAD") or "?",
            "uncommitted": len(status.splitlines()), "last_commit": commit, "committed": when}


def _description(root: Path) -> str:
    pyproject = root / "pyproject.toml"
    if pyproject.is_file():
        try:
            import tomllib
            d = tomllib.loads(pyproject.read_text(encoding="utf-8")).get("project", {}).get("description")
            if d:
                return str(d)[:200]
        except (OSError, ValueError):
            pass
    for name in ("README.md", "readme.md", "README.txt", "README"):
        f = root / name
        if f.is_file():
            try:
                for line in f.read_text(encoding="utf-8", errors="replace").splitlines()[:40]:
                    line = line.strip().strip("*_ ")
                    if line and not line.startswith(("#", "[", "!", "<", "-", "=", "```")):
                        return line[:200]
            except OSError:
                break
    return ""


def _newest_change(root: Path) -> float:
    newest, seen = 0.0, 0
    for dirpath, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
        for n in names:
            seen += 1
            if seen > MAX_SCAN_FILES:
                return newest
            try:
                newest = max(newest, os.stat(os.path.join(dirpath, n)).st_mtime)
            except OSError:
                pass
    return newest


class Registry:
    def __init__(self, workspace: Path):
        self.workspace = Path(workspace)
        self.state_path = self.workspace / STATE_FILE
        self.doc_path = self.workspace / DOC_FILE

    # ------------------------------------------------------------ state
    def _load(self) -> dict:
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            if isinstance(data.get("projects"), dict):
                return data
        except (OSError, ValueError):
            pass
        return {"projects": {}}

    def _save(self, data: dict) -> None:
        data["updated"] = _now()
        self.workspace.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.state_path)
        self.doc_path.write_text(self.render(data), encoding="utf-8")

    def project_dirs(self) -> list[Path]:
        try:
            return sorted((p for p in self.workspace.iterdir()
                           if p.is_dir() and not p.name.startswith((".", "_")) and p.name not in SKIP_DIRS),
                          key=lambda p: p.name.lower())
        except OSError:
            return []

    def project_of(self, file_path: str | Path) -> str | None:
        """Name of the project folder a file is in, or None when it is outside the workspace's projects."""
        f, w = _norm(file_path), _norm(self.workspace)
        if not f.startswith(w + os.sep):
            return None
        first = f[len(w) + 1:].split(os.sep, 1)[0]
        for p in self.project_dirs():
            if os.path.normcase(p.name) == first:
                return p.name
        return None

    # ------------------------------------------------------------ operations
    def scan(self) -> dict:
        """Refresh the automatic facts for every project folder; keep the notes Claude wrote."""
        data = self._load()
        projects = data["projects"]
        names = {p.name for p in self.project_dirs()}
        for p in self.project_dirs():
            e = projects.setdefault(p.name, {"status": "active", "note": "", "next": ""})
            kinds = sorted({k for m, k in MARKERS.items() if (p / m).exists()})
            e["type"] = ", ".join(kinds) or "unknown"
            e["description"] = _description(p) or e.get("description", "")
            newest = _newest_change(p)
            if newest:
                e["last_change"] = datetime.fromtimestamp(newest).strftime("%Y-%m-%d %H:%M")
            if (p / ".git").exists():
                e["git"] = _git_facts(p) or e.get("git") or {"branch": "?", "uncommitted": 0, "last_commit": ""}
            else:
                e.pop("git", None)
        for gone in set(projects) - names:
            projects[gone]["missing"] = True
        for name in names:
            projects[name].pop("missing", None)
        self._save(data)
        return data

    def refresh_git(self) -> None:
        """Bring the git facts of every project up to date. No folder scan, so it is quick enough for each read."""
        repos = [p for p in self.project_dirs() if (p / ".git").exists()]
        if not repos:
            return
        with ThreadPoolExecutor(max_workers=8) as pool:
            found = {p.name: g for p, g in zip(repos, pool.map(_git_facts, repos), strict=True) if g}
        data = self._load()  # after git has answered, so an edit recorded meanwhile is kept
        changed = False
        for name, g in found.items():
            e = data["projects"].setdefault(name, {"status": "active", "note": "", "next": ""})
            if e.get("git") != g:
                e["git"], changed = g, True
                e["last_change"] = max(e.get("last_change", ""), g["committed"])
        if changed:
            self._save(data)

    def update(self, name: str, status: str | None = None, note: str | None = None,
               next_steps: str | None = None) -> dict:
        data = self._load()
        match = next((n for n in data["projects"] if n.lower() == name.strip().lower()), None)
        if match is None:
            if not (self.workspace / name).is_dir():
                raise RegistryError(f"No project folder called {name!r} in {self.workspace}")
            match = name
            data["projects"][match] = {"status": "active", "note": "", "next": ""}
        e = data["projects"][match]
        if status is not None:
            if status not in STATUSES:
                raise RegistryError(f"status must be one of: {', '.join(STATUSES)}")
            e["status"] = status
        if note is not None:
            e["note"] = note.strip()[:600]
        if next_steps is not None:
            e["next"] = next_steps.strip()[:400]
        e["noted"] = _now()
        self._save(data)
        return {"project": match, **{k: e.get(k) for k in ("status", "note", "next", "noted")}}

    def touch(self, file_path: str | Path) -> bool:
        """Record an edit (from the PostToolUse hook). Cheap: no folder scan."""
        name = self.project_of(file_path)
        if not name:
            return False
        data = self._load()
        e = data["projects"].setdefault(name, {"status": "active", "note": "", "next": ""})
        rel = os.path.relpath(str(file_path), str(self.workspace / name)).replace("\\", "/")
        recent = [r for r in e.get("recent", []) if r != rel]
        e["recent"] = ([rel] + recent)[:MAX_RECENT]
        e["last_change"] = _now()
        self._save(data)
        return True

    # ------------------------------------------------------------ output
    def render(self, data: dict | None = None) -> str:
        data = data or self._load()
        out = ["# Projects", "",
               f"_Project memory, kept by Inferni Token Saver. Updated {data.get('updated', _now())}. "
               "Git facts refresh at each read; status/notes/next are set with `update_project`._", ""]
        if data.get("rules"):
            out += ["## Rules", *[f"- {r}" for r in data["rules"]], ""]
        for name, e in sorted(data["projects"].items(), key=lambda kv: kv[0].lower()):
            flag = " (folder missing)" if e.get("missing") else ""
            out.append(f"## {name} - {e.get('status', 'active')}{flag}")
            if e.get("description"):
                out.append(e["description"])
            facts = [f"type: {e.get('type', '?')}"]
            if e.get("last_change"):
                facts.append(f"last change: {e['last_change']}")
            g = e.get("git")
            if g:
                facts.append(f"git: {g['branch']}, {g['uncommitted']} uncommitted")
            out.append("- " + " | ".join(facts))
            if g and g.get("last_commit"):
                out.append(f"- last commit: {g['last_commit']}")
            if e.get("note"):
                out.append(f"- state: {e['note']}")
            if e.get("next"):
                out.append(f"- next: {e['next']}")
            if e.get("recent"):
                out.append("- recently edited: " + ", ".join(e["recent"]))
            out.append("")
        return "\n".join(out)

    def read(self, refresh: bool = False) -> str:
        if refresh or not self.state_path.is_file():
            self.scan()
        else:
            self.refresh_git()
        return self.doc_path.read_text(encoding="utf-8") if self.doc_path.is_file() else self.render()


def session_context(registry: Registry, max_chars: int = 6000) -> dict | None:
    """SessionStart hook output: the project memory, so a new chat starts knowing every project."""
    if not registry.state_path.is_file():
        registry.scan()
    text = registry.read()
    if len(text) > max_chars:
        text = text[:max_chars] + "\n...(cut; call project_memory for the rest)"
    note = ("Inferni Token Saver project memory for "
            f"{registry.workspace} (as of {time.strftime('%Y-%m-%d %H:%M')}):\n"
            + text + "\nAfter finishing a piece of work on a project, call update_project with its status, "
            "current state and next steps.")
    return {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": note}}


def touched_path(hook_input: dict) -> str | None:
    """File path from a PostToolUse hook's input for Edit/Write/NotebookEdit."""
    ti = hook_input.get("tool_input") or {}
    return ti.get("file_path") or ti.get("notebook_path")
