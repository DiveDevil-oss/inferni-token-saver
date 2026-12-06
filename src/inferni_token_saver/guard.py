"""Read guard: a Claude Code PreToolUse hook that stops Claude reading big things whole.

The token-saving tools only help when Claude calls them, and a busy Claude reaches for Read out of habit. The
guard makes the cheap way the default: ``inferni-token-saver --read-guard`` runs before Read, a plain
``cat``/``Get-Content`` of one file, and a browser's full page text, and turns down:

- a whole big file (more than ``read_guard_lines`` lines): search it, read a range, or summarize it instead;
- a file read again in the same chat although it hasn't changed: it is already in the context;
- page text with no limit or a limit over ``page_text_max_chars``.

It is a nudge, never a wall: when Claude repeats a call the guard turned down, it goes through. Any problem in
the guard itself lets the call through too.
"""
from __future__ import annotations

import json
import re
import shlex
import time
from pathlib import Path

PAGE_TEXT_TOOLS = ("get_page_text",)
SKIP_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico", ".pdf", ".ipynb", ".svg"}
WHOLE_FILE_COMMAND = re.compile(r"^\s*(cat|type|get-content|gc)\s+(.+?)\s*$", re.IGNORECASE)
STATE_DAYS = 7
MAX_COUNT_BYTES = 20_000_000  # don't count lines of something huge; it's big either way


def count_lines(path: Path) -> int:
    n = 0
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            n += chunk.count(b"\n")
            if f.tell() > MAX_COUNT_BYTES:
                return n + 10**6
    return n


class GuardState:
    """What this chat has already read (path -> mtime) and which calls were turned down once."""

    def __init__(self, folder: Path, session: str) -> None:
        safe = re.sub(r"[^A-Za-z0-9_-]", "_", session or "unknown")[:80]
        self.path = folder / f"{safe}.json"
        try:
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.data = {}
        self.data.setdefault("reads", {})
        self.data.setdefault("denied", [])
        self.data.setdefault("blocked", 0)
        self.data.setdefault("blocked_tokens", 0)
        self._folder = folder

    def save(self) -> None:
        try:
            self._folder.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.data), encoding="utf-8")
            cutoff = time.time() - STATE_DAYS * 86400
            for old in self._folder.glob("*.json"):
                if old.stat().st_mtime < cutoff:
                    old.unlink(missing_ok=True)
        except OSError:
            pass

    def second_try(self, key: str) -> bool:
        """True (and forgets it) when this exact call was turned down before: let it through this time."""
        if key in self.data["denied"]:
            self.data["denied"].remove(key)
            return True
        return False

    def deny(self, key: str, tokens: int) -> None:
        self.data["denied"] = (self.data["denied"] + [key])[-50:]
        self.data["blocked"] += 1
        self.data["blocked_tokens"] += tokens


def _deny(reason: str) -> dict:
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": f"Inferni Token Saver: {reason}"}}


def _file_check(path: Path, state: GuardState, max_lines: int, call: str) -> dict | None:
    """Decision for reading `path` whole."""
    if path.suffix.lower() in SKIP_SUFFIXES or not path.is_file():
        return None
    try:
        path = path.resolve()  # one key per file, whatever slashes or relative path the call used
    except OSError:
        pass
    key = f"{call}:{path}"
    mtime = path.stat().st_mtime
    if state.second_try(key):
        state.data["reads"][str(path)] = mtime
        return None
    lines = count_lines(path)
    tokens = path.stat().st_size // 4
    if lines > max_lines:
        state.deny(key, tokens)
        return _deny(
            f"{path.name} has {lines:,} lines (about {tokens:,} tokens). Don't read it whole: use Grep or "
            f"search_files to find the part you need, then Read with offset/limit (or read_lines); use "
            f"summarize_file to understand it, check_log for a log. If you really need all of it, repeat the "
            f"same call and it will go through.")
    seen = state.data["reads"].get(str(path))
    if seen is not None and abs(seen - mtime) < 0.001:
        state.deny(key, tokens)
        return _deny(
            f"{path.name} hasn't changed since you read it earlier in this chat, so it is already in your "
            f"context. Use what you read before. If it was dropped from the context (after a summary), repeat "
            f"the same call and it will go through.")
    state.data["reads"][str(path)] = mtime
    return None


def _command_path(command: str, cwd: str) -> Path | None:
    """The file a plain `cat file` / `Get-Content file` command prints whole, else None."""
    if any(c in command for c in "|;&><`$\n"):
        return None
    m = WHOLE_FILE_COMMAND.match(command)
    if not m:
        return None
    raw = m.group(2).strip()
    if len(raw) > 1 and raw[0] == raw[-1] and raw[0] in "\"'":
        raw = raw[1:-1]  # one quoted path (keeps Windows backslashes as they are)
    elif "\\" in raw:
        if " " in raw:
            return None  # an unquoted Windows path with a space is several arguments
    else:
        try:
            args = shlex.split(raw)
        except ValueError:
            return None
        if len(args) != 1:
            return None  # flags (-n, -TotalCount, -Tail...) or several files: leave it alone
        raw = args[0]
    if not raw or raw.startswith("-"):
        return None
    if re.match(r"^/[a-zA-Z]/", raw):  # Git Bash: /c/Users -> C:/Users
        raw = f"{raw[1].upper()}:{raw[2:]}"
    p = Path(raw).expanduser()
    return p if p.is_absolute() else Path(cwd or ".") / p


def read_guard(hook_input: dict, state_dir: Path, max_lines: int, page_max_chars: int) -> dict | None:
    """The hook's answer for one tool call: a deny decision, or None to let it through."""
    tool = str(hook_input.get("tool_name") or "")
    args = hook_input.get("tool_input") or {}
    state = GuardState(state_dir, str(hook_input.get("session_id") or ""))
    out = None

    if tool == "Read":
        if args.get("offset") is None and args.get("limit") is None and args.get("file_path"):
            out = _file_check(Path(args["file_path"]), state, max_lines, "read")
    elif tool in ("Bash", "PowerShell"):
        path = _command_path(str(args.get("command") or ""), str(hook_input.get("cwd") or ""))
        if path is not None:
            out = _file_check(path, state, max_lines, "cmd")
    elif tool.startswith("mcp__") and tool.rsplit("__", 1)[-1] in PAGE_TEXT_TOOLS:
        limit = args.get("max_chars")
        if not isinstance(limit, int) or limit > page_max_chars:
            key = f"page:{args.get('tabId')}:{limit}"
            if not state.second_try(key):
                state.deny(key, (limit or 50_000) // 4)
                out = _deny(
                    f"full page text can be tens of thousands of tokens. Use find or read_page for the part you "
                    f"need, a small zoomed screenshot, or get_page_text with max_chars of {page_max_chars} or "
                    f"less (summarize_url for a public page). Repeat the same call to read it all anyway.")
    else:
        return None
    state.save()
    return out
