"""Where a whole Claude Code chat's tokens went, read from its transcript.

The savings tally only counts this tool's own calls, so it can say "81% saved" while the chat as a whole was
expensive. This report looks at the whole chat: every reply re-reads the context, so the tokens processed add
up across replies, and the tool results (files, commands, screenshots, pages) are what fills that context.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

IMAGE_TOKENS = 1500  # a screenshot as Claude sees it, roughly


def _tokens(content: object) -> int:
    """Estimated tokens of a tool result's content."""
    if isinstance(content, str):
        return len(content) // 4
    if isinstance(content, list):
        total = 0
        for block in content:
            if isinstance(block, dict) and block.get("type") == "image":
                total += IMAGE_TOKENS
            elif isinstance(block, dict):
                total += len(str(block.get("text") or "")) // 4
        return total
    return 0


def _group(tool: str) -> str:
    """Tool name -> a readable group (MCP tools by their last part, e.g. browser screenshot)."""
    if not tool.startswith("mcp__"):
        return tool
    parts = tool.split("__")
    server, name = parts[1] if len(parts) > 2 else "", parts[-1]
    if "browser" in server.lower() or "chrome" in server.lower():
        return f"browser {name}"
    return f"{server} {name}".strip()


def latest_transcript(projects: Path | None = None) -> Path | None:
    projects = projects or Path.home() / ".claude" / "projects"
    found = sorted(projects.glob("*/*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    return found[0] if found else None


def session_usage(transcript: Path, guard_dir: Path | None = None) -> dict:
    replies: dict[str, dict] = {}
    tools: dict[str, str] = {}
    by_tool: dict[str, dict[str, int]] = {}
    with transcript.open(encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if entry.get("isSidechain"):
                continue
            msg = entry.get("message") or {}
            content = msg.get("content")
            if entry.get("type") == "assistant":
                usage = msg.get("usage")
                if usage:
                    replies[msg.get("id") or entry.get("uuid") or str(len(replies))] = usage
                for block in content if isinstance(content, list) else []:
                    if isinstance(block, dict) and block.get("type") == "tool_use":
                        tools[block.get("id")] = str(block.get("name") or "?")
            elif entry.get("type") == "user" and isinstance(content, list):
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "tool_result":
                        g = by_tool.setdefault(_group(tools.get(block.get("tool_use_id"), "?")),
                                               {"calls": 0, "tokens": 0})
                        g["calls"] += 1
                        g["tokens"] += _tokens(block.get("content"))

    def total(key: str) -> int:
        return sum(int(u.get(key) or 0) for u in replies.values())

    fresh, created, cached, output = (total("input_tokens"), total("cache_creation_input_tokens"),
                                      total("cache_read_input_tokens"), total("output_tokens"))
    contexts = [sum(int(u.get(k) or 0) for k in ("input_tokens", "cache_creation_input_tokens",
                                                 "cache_read_input_tokens")) for u in replies.values()]
    results = sum(g["tokens"] for g in by_tool.values())
    report = {
        "transcript": str(transcript),
        "replies": len(replies),
        "tokens_processed": fresh + created + cached,
        "cache_reads": cached,
        "cache_writes": created,
        "uncached_input": fresh,
        "output": output,
        "peak_context": max(contexts, default=0),
        "average_context": round(sum(contexts) / len(contexts)) if contexts else 0,
        "tool_results_tokens": results,
        "by_tool": dict(sorted(((k, {**v, "share": round(100 * v["tokens"] / results) if results else 0})
                                for k, v in by_tool.items()), key=lambda kv: -kv[1]["tokens"])),
    }
    if guard_dir is not None:
        try:
            g = json.loads((guard_dir / f"{transcript.stem}.json").read_text(encoding="utf-8"))
            report["read_guard"] = {"turned_down": g.get("blocked", 0), "tokens_avoided": g.get("blocked_tokens", 0)}
        except (OSError, ValueError):
            report["read_guard"] = {"turned_down": 0, "tokens_avoided": 0}
    return report


def format_usage(r: dict, top: int = 8) -> str:
    lines = [f"Chat: {r['transcript']}", "",
             f"  Replies               {r['replies']:>12,}",
             f"  Tokens processed      {r['tokens_processed']:>12,}   (every reply re-reads the context)",
             f"    from cache          {r['cache_reads']:>12,}",
             f"    written to cache    {r['cache_writes']:>12,}",
             f"  Output                {r['output']:>12,}",
             f"  Context: average      {r['average_context']:>12,}   peak {r['peak_context']:,}",
             "", f"  Tool results put {r['tool_results_tokens']:,} tokens into the context:"]
    for name, t in list(r["by_tool"].items())[:top]:
        lines.append(f"    {name:<32}{t['tokens']:>10,}  {t['share']:>3}%   ({t['calls']} calls)")
    if "read_guard" in r:
        g = r["read_guard"]
        lines += ["", f"  Read guard turned down {g['turned_down']} calls (about {g['tokens_avoided']:,} tokens)."]
    return "\n".join(lines)


AFTER_ASK_LOG = "after_ask_ai.jsonl"


def note_after_ask(data_dir: Path, lines: int = 0, first: bool = False, question: str = "",
                   file: str = "") -> None:
    """One line in the log: a question to ask_ai (lines 0), or lines read by hand after it. ``first``: the first
    read after that question; that row also says what was asked and what was read. It never stops the tool call."""
    row = {"date": time.strftime("%Y-%m-%d"), "lines": lines, "first": first}
    if first:
        row |= {"question": question[:300], "file": file[:300]}
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        with (data_dir / AFTER_ASK_LOG).open("a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
    except OSError:
        pass


def after_ask_report(data_dir: Path, days: int = 7, now: float | None = None) -> dict | None:
    """Did ask_ai save the reading? Its questions of the last days, and what was still read by hand after them."""
    since = time.strftime("%Y-%m-%d", time.localtime((now or time.time()) - (days - 1) * 86400))
    try:
        text = (data_dir / AFTER_ASK_LOG).read_text(encoding="utf-8")
    except OSError:
        return None
    rows, asked = [], []
    for line in text.splitlines():
        try:
            row = json.loads(line)
            if row["date"] >= since:
                rows.append((int(row["lines"]), bool(row["first"])))
                if row.get("question"):
                    asked.append({"question": row["question"], "then_read": row.get("file") or ""})
        except (ValueError, KeyError, TypeError):
            continue
    questions = sum(not n for n, _first in rows)
    if not questions:
        return None
    lines = sum(n for n, _first in rows)
    out = {"days": days, "questions": questions, "then_read_by_hand": sum(first for _n, first in rows),
            "lines_read": lines, "lines_per_question": round(lines / questions)}
    if asked:
        out["last_questions_read_after"] = asked[-5:]     # what the local model's answer was not enough for
    return out
