"""Changes that never reached the notes (Claude Code Stop hook).

When Claude finishes a reply, the chat's transcript is checked: were project files edited after the last time
something was saved (update_project, save_handoff, a memory note, or one of your own ``notes_files``)? Then Claude is
asked once to save it. The same edits are never brought up twice, and no model is used.

Only the file tools are seen (Edit, Write, ...): not what a shell command changed, nor what a subagent did.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from .lifecycle import EDIT_TOOLS

SAVE_TOOLS = ("update_project", "save_handoff")
MAX_NAMES = 6
STATE_KEEP_DAYS = 14


def _same(path: Path) -> str:
    """One spelling per file: links and junctions resolved, case ignored."""
    try:
        path = path.resolve()
    except OSError:
        pass
    return str(path).casefold()


def is_note(path: Path, notes_files: list[Path]) -> bool:
    """A Claude memory note, PROJECTS.md, or one of the owner's own notes files."""
    parts = [p.casefold() for p in path.parts]
    if path.name.casefold() in ("memory.md", "projects.md") or (".claude" in parts and "memory" in parts):
        return True
    return _same(path) in {_same(n) for n in notes_files}


def project_of(path: Path, workspace: Path | None) -> str | None:
    """The project a file belongs to: a folder in the workspace, or any git checkout. None = not a project file."""
    if workspace:
        try:
            inside = path.resolve().relative_to(workspace.resolve())
            return inside.parts[0] if len(inside.parts) > 1 else workspace.name
        except (OSError, ValueError):
            pass
    return next((p.name for p in path.parents if (p / ".git").exists()), None)


def unsaved_edits(transcript: Path, workspace: Path | None, notes_files: list[Path]) -> list[tuple[str, str, Path]]:
    """(tool call id, project, file) of each project edit made after the last save. Failed calls don't count."""
    calls: list[tuple[str, str, Path | None]] = []
    failed: set[str] = set()
    with transcript.open(encoding="utf-8", errors="replace") as f:
        for line in f:
            if '"tool_use"' not in line and '"is_error"' not in line:
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if not isinstance(entry, dict) or entry.get("isSidechain"):
                continue
            content = (entry.get("message") or {}).get("content")
            for b in content if isinstance(content, list) else []:
                if not isinstance(b, dict):
                    continue
                if b.get("type") == "tool_result" and b.get("is_error"):
                    failed.add(str(b.get("tool_use_id")))
                elif b.get("type") == "tool_use":
                    name, given = str(b.get("name") or ""), b.get("input") or {}
                    if name.split("__")[-1] in SAVE_TOOLS:
                        calls.append((str(b.get("id")), "save", None))
                    elif name in EDIT_TOOLS:
                        p = given.get("file_path") or given.get("notebook_path")
                        if p:
                            calls.append((str(b.get("id")), "edit", Path(p)))
    open_edits: list[tuple[str, str, Path]] = []
    for call, kind, path in calls:
        if call in failed:
            continue
        if kind == "save" or is_note(path, notes_files):
            open_edits = []
        else:
            project = project_of(path, workspace)
            if project:
                open_edits.append((call, project, path))
    return open_edits


def _state_file(state_dir: Path, session: str) -> Path:
    return state_dir / (re.sub(r"[^A-Za-z0-9_-]", "_", session)[:80] or "chat")


def _tidy(state_dir: Path, now: float) -> None:
    for old in state_dir.iterdir():
        try:
            if now - old.stat().st_mtime > STATE_KEEP_DAYS * 86400:
                old.unlink()
        except OSError:
            pass


def reminder(edits: list[tuple[str, str, Path]], notes_files: list[Path]) -> str:
    files: dict[str, None] = {}
    for _, project, path in edits:
        files[f"{project}: {path.name}"] = None
    names = list(files)
    more = f" and {len(names) - MAX_NAMES} more" if len(names) > MAX_NAMES else ""
    own = f"; {', '.join(str(n) for n in notes_files)} if something in it changed" if notes_files else ""
    return ("Inferni Token Saver: project files were changed in this chat and nothing was saved to the notes since "
            f"({', '.join(names[:MAX_NAMES])}{more}). Save what a later chat needs to know now: update_project for the "
            f"project's state, a memory note for a lasting fact or decision{own}. If there is nothing worth keeping, "
            "save nothing. Then end with your closing message for the user again, short, with any question you had for "
            "them. Don't mention this reminder. It comes once for these changes.")


def unsaved_check(hook_input: dict, workspace: Path | None, notes_files: list[Path], state_dir: Path) -> dict | None:
    """The Stop hook's answer: a one-time request to save, or None to let Claude stop."""
    if hook_input.get("stop_hook_active"):
        return None
    given = hook_input.get("transcript_path")
    if not given or not Path(given).is_file():
        return None
    edits = unsaved_edits(Path(given), workspace, notes_files)
    if not edits:
        return None
    state = _state_file(state_dir, str(hook_input.get("session_id") or Path(given).stem))
    last = edits[-1][0]
    try:
        if state.read_text(encoding="utf-8") == last:
            return None
    except OSError:
        pass
    # Written first: if this fails, there is no reminder rather than one after every reply
    state_dir.mkdir(parents=True, exist_ok=True)
    state.write_text(last, encoding="utf-8")
    _tidy(state_dir, time.time())
    return {"decision": "block", "reason": reminder(edits, notes_files)}
