"""How full Claude's context is, read from the chat transcript, for the new-chat reminder.

The MCP server can't see the chat, but Claude Code can run ``inferni-token-saver --context-hook`` before each
message (a UserPromptSubmit hook). The hook is given the transcript path; every reply Claude writes there
records the tokens it read, which is how full the context was at that point.
"""
from __future__ import annotations

import json
from pathlib import Path

TAIL_BYTES = 2_000_000  # the last reply is near the end; don't read a huge transcript whole

# The one-click move to a new chat. The user starting the card is their OK to archive the old chat; the new chat
# does it, because archiving yourself ends the conversation.
MOVE = (
    "put up one card with start_session (if it isn't loaded: ToolSearch \"select:mcp__ccd_session__start_session,"
    "mcp__ccd_session_mgmt__get_session\"): initiation own_initiative, context fresh, use_worktree false when work is "
    "uncommitted or on this checkout's branch, title \"Continue: <work>\". Its brief names the handoff's title and "
    "this chat's session id and title (get_session \"self\"), states that the user agrees to archiving this old chat "
    "by starting the card, and says: load the handoff with load_handoff, say in one line what is next, archive that "
    "old chat (archive_session) and no other, then carry on. Tell the user in one line to click the card. Only one "
    "card per chat: if you already put it up, just keep the handoff up to date. If start_session isn't available, "
    "tell the user in one line to start a new chat and say: continue from my handoff '<title>'."
)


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


def chat_cost(transcript: Path) -> tuple[int, int] | None:
    """(replies, tokens processed) for the whole chat: every reply re-reads its context, so this is the sum of
    each reply's context. Streams the file and only parses lines with usage, so big transcripts stay cheap."""
    seen: dict[str, int] = {}
    try:
        with transcript.open(encoding="utf-8", errors="replace") as f:
            for line in f:
                if '"usage"' not in line or '"assistant"' not in line:
                    continue
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if entry.get("type") != "assistant" or entry.get("isSidechain"):
                    continue
                msg = entry.get("message") or {}
                usage = msg.get("usage") or {}
                key = msg.get("id") or entry.get("uuid") or str(len(seen))
                seen[key] = sum(int(usage.get(k) or 0) for k in
                                ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
    except OSError:
        return None
    return len(seen), sum(seen.values())


def _cost_note(path: Path, budget: int, state_dir: Path | None) -> str | None:
    """Once per `budget` tokens processed: offer the move to a new chat after the current piece of work."""
    if budget <= 0:
        return None
    cost = chat_cost(path)
    if not cost or cost[1] < budget:
        return None
    replies, processed = cost
    step = processed // budget
    if state_dir is not None:
        state = state_dir / f"cost-{path.stem}.json"
        try:
            last = json.loads(state.read_text(encoding="utf-8")).get("step", 0)
        except (OSError, ValueError):
            last = 0
        if step <= last:
            return None
        try:
            state_dir.mkdir(parents=True, exist_ok=True)
            state.write_text(json.dumps({"step": step}), encoding="utf-8")
        except OSError:
            pass
    return (f"Inferni Token Saver: this chat has processed about {processed / 1e6:.1f}M tokens over {replies} "
            "replies. Every reply re-reads the whole chat, so a long chat costs far more than its size suggests. "
            "Finish the current piece of work, save a handoff with save_handoff (reuse the same title), then "
            + MOVE)


def context_reminder(hook_input: dict, window: int, percent: int, budget: int = 0,
                     state_dir: Path | None = None) -> dict | None:
    """The hook's answer: extra context for Claude once the chat is at least `percent` full, or each time it has
    processed another `budget` tokens in total; else None."""
    path = hook_input.get("transcript_path")
    if not path:
        return None
    used = context_used(Path(path))
    if used is None:
        return None
    share = round(100 * used / window)
    if share < percent:
        note = _cost_note(Path(path), budget, state_dir)
        if not note:
            return None
        return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": note}}
    note = (f"Inferni Token Saver: this chat's context is about {share}% full ({used:,} of {window:,} tokens). "
            "Save a handoff now with save_handoff (reuse the same title to update an earlier one), then, after "
            "answering, " + MOVE)
    return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": note}}
