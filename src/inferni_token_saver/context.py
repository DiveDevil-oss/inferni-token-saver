"""How full Claude's context is, read from the chat transcript, for the new-chat reminder.

The MCP server can't see the chat, but Claude Code can run ``inferni-token-saver --context-hook`` before each
message (a UserPromptSubmit hook). The hook is given the transcript path; every reply Claude writes there
records the tokens it read, which is how full the context was at that point.
"""
from __future__ import annotations

import json
from pathlib import Path

TAIL_BYTES = 2_000_000  # the last reply is near the end; don't read a huge transcript whole


def context_used(transcript: Path) -> int | None:
    """Tokens in the context at Claude's latest reply in this chat (not counting sub-agents), or None."""
    try:
        with transcript.open("rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - TAIL_BYTES))
            lines = f.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        if '"assistant"' not in line or '"usage"' not in line:
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue  # a partial first line from seeking into the middle
        if entry.get("type") != "assistant" or entry.get("isSidechain"):
            continue
        usage = (entry.get("message") or {}).get("usage") or {}
        used = sum(int(usage.get(k) or 0) for k in
                   ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens"))
        if used:
            return used
    return None


def context_reminder(hook_input: dict, window: int, percent: int) -> dict | None:
    """The hook's answer: extra context for Claude once the chat is at least `percent` full, else None."""
    path = hook_input.get("transcript_path")
    if not path:
        return None
    used = context_used(Path(path))
    if used is None:
        return None
    share = round(100 * used / window)
    if share < percent:
        return None
    note = (f"Inferni Token Saver: this chat's context is about {share}% full ({used:,} of {window:,} tokens). "
            "Save a handoff now with save_handoff (reuse the same title to update an earlier one), then, after "
            "answering, suggest in one line that the user continues in a fresh chat with load_handoff.")
    return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": note}}
