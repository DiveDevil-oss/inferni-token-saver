"""What the chats really cost: every reply of the last weeks, weighted by Anthropic's API prices.

The savings tally says what was avoided. A plain token count says little too: on Opus a written token costs as much
as a hundred re-read from the cache. So this works out each reply's price, in US dollars. On a subscription that is
not what you pay, but it lets one week be compared with another. Tool shares are estimates (text length / 4).
"""
from __future__ import annotations

import json
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

from .usage import _group, _tokens

PRICES_DATE = "2026-12-25"   # https://platform.claude.com/docs/en/about-claude/pricing
# $ per million tokens: input, cache read, output. Cache writes: 1.25x input (5 minutes) or 2x input (1 hour).
PRICES: dict[str, tuple[float, float, float]] = {
    "claude-fable-5-2": (8, .20, 40), "claude-fable-5-1": (10, .25, 50), "claude-fable-5": (10, 1, 50),
    "claude-opus-5-6": (4, .20, 20), "claude-opus-5-5": (4, .20, 20), "claude-opus-5": (5, .50, 25),
    "claude-sonnet-5-6": (2, .10, 10), "claude-sonnet-5-5": (2, .10, 10), "claude-sonnet-5": (2, .20, 10),
    "claude-haiku-5-5": (.10, .01, .50), "claude-haiku-4-5": (1, .10, 5),
}
HAIKU_LONG = (.50, .05, 2.50)   # Haiku 5.5, prompts over 100,000 tokens
DAY = 86400


def price(model: str, context: int = 0) -> tuple[tuple[float, float, float], bool]:
    """A model's prices, and whether they are known. An unknown model gets its family's newest (else Opus) prices."""
    known = next((k for k in PRICES if model == k or model.startswith(k + "-20")), None)
    key = known or next((k for k in PRICES if k.split("-")[1] in model), "claude-opus-5-6")
    if key == "claude-haiku-5-5" and context > 100_000:
        return HAIKU_LONG, bool(known)
    return PRICES[key], bool(known)


def _when(entry: dict) -> float:
    try:
        return datetime.fromisoformat(str(entry.get("timestamp")).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _read(path: Path, seen: set[str]) -> tuple[list[dict], list[tuple[int, str, int]]]:
    """A transcript's replies (each once, also when a forked chat copied them) and its tool results."""
    replies: dict[str, dict] = {}
    tools: dict[str, str] = {}
    results: list[tuple[int, str, int]] = []   # (replies before it, tool, tokens)
    with path.open(encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            msg = entry.get("message") if isinstance(entry, dict) else None
            if not isinstance(msg, dict):
                continue
            content = msg.get("content")
            blocks = [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []
            if entry.get("type") == "assistant":
                for b in blocks:
                    if b.get("type") == "tool_use":
                        tools[str(b.get("id"))] = str(b.get("name") or "?")
                usage, model = msg.get("usage"), str(msg.get("model") or "")
                if isinstance(usage, dict) and model != "<synthetic>":
                    key = str(msg.get("id") or entry.get("uuid") or len(replies))
                    when = replies[key]["when"] if key in replies else _when(entry)
                    replies[key] = {"when": when, "usage": usage, "model": model, "copy": key in seen}
            elif entry.get("type") == "user":
                results += [(len(replies), _group(tools.get(str(b.get("tool_use_id")), "?")), _tokens(b.get("content")))
                            for b in blocks if b.get("type") == "tool_result"]
    seen.update(replies)
    return list(replies.values()), results


def _add(path: Path, main: bool, weeks: list[dict], now: float, days: int, seen: set[str]) -> None:
    replies, results = _read(path, seen)
    start, before, used = 0, 0, set()
    segment, ends = 0, []   # a summary of the chat ends a segment: older results are no longer re-read
    for i, r in enumerate(replies):
        u = r["usage"]
        n = {k: int(u.get(k) or 0) for k in ("input_tokens", "cache_creation_input_tokens",
                                             "cache_read_input_tokens", "output_tokens")}
        written, cached = n["cache_creation_input_tokens"], n["cache_read_input_tokens"]
        context = n["input_tokens"] + written + cached
        hour = min(written, int((u.get("cache_creation") or {}).get("ephemeral_1h_input_tokens") or 0))
        (p_in, p_read, p_out), known = price(r["model"], context)
        r["read"], r["write"] = p_read, p_in * (2 if hour * 2 >= written and hour else 1.25)
        if i == 0:
            start = context
        if context < before / 2:
            segment += 1
        before = context
        ends.append(segment)
        week = int((now - r["when"]) // (days * DAY)) if r["when"] <= now else 0
        r["week"] = week = None if r["copy"] or not 0 <= week < len(weeks) else week
        if week is None:
            continue
        w = weeks[week]
        parts = {"re-reading the chat": cached * p_read, "writing and thinking": n["output_tokens"] * p_out,
                 "storing new text": hour * p_in * 2 + (written - hour) * p_in * 1.25 + n["input_tokens"] * p_in}
        w["kind"].update(parts)
        w["model"][r["model"]] += sum(parts.values())
        w["replies"] += 1
        if not known:
            w["unknown"].add(r["model"])
        if main:
            used.add(week)
            w["part"]["chat start"] += (min(start, written) * r["write"] if i == 0 else 0) + min(start, cached) * p_read
            if i == 0:
                w["starts"].append(start)
    for week in used:
        weeks[week]["chats"] += 1
    for at, tool, tokens in results:
        for i in range(at, len(replies)):
            if ends[i] != ends[at]:
                break
            r = replies[i]
            if r["week"] is not None:
                part = "browser" if tool.startswith("browser ") else tool
                weeks[r["week"]]["part"][part] += tokens * (r["write"] if i == at else r["read"])


def cost_report(projects: Path | None = None, days: int = 7, now: float | None = None) -> dict | None:
    """The last ``days`` days next to the ``days`` before. None when there are no chats."""
    projects = projects or Path.home() / ".claude" / "projects"
    now = now or time.time()
    weeks = [{"chats": 0, "replies": 0, "kind": Counter(), "model": Counter(), "part": Counter(), "starts": [],
              "unknown": set()} for _ in range(2)]
    found = []
    for path in projects.glob("**/*.jsonl"):
        try:
            if (changed := path.stat().st_mtime) >= now - 2 * days * DAY:
                found.append((changed, path))
        except OSError:
            continue
    seen: set[str] = set()
    for _changed, path in sorted(found):
        try:
            _add(path, "subagents" not in path.parts, weeks, now, days, seen)
        except OSError:
            continue
    if not any(w["replies"] for w in weeks):
        return None
    out = [_week(w) for w in weeks]
    return {"days": days, "now": out[0], "before": out[1], "prices_from": PRICES_DATE,
            "unknown_models": sorted(weeks[0]["unknown"] | weeks[1]["unknown"]),
            "note": "US dollars at API prices, to compare weeks. Not what a subscription pays. "
                    "Tool shares are estimates."}


def _week(w: dict) -> dict | None:
    if not w["replies"]:
        return None
    total = sum(w["kind"].values()) or 1

    def share(c: Counter, top: int | None = None) -> dict[str, float]:
        return {k: round(100 * v / total, 1) for k, v in c.most_common(top)}

    starts = sorted(w["starts"])
    return {"cost": round(total / 1e6, 2), "chats": w["chats"], "replies": w["replies"],
            "cost_per_chat": round(total / 1e6 / w["chats"], 2) if w["chats"] else None,
            "cost_per_reply": round(total / 1e6 / w["replies"], 3),
            "usual_chat_start": starts[len(starts) // 2] if starts else None,
            "share_by_kind": share(w["kind"]), "share_by_model": share(w["model"]),
            "share_by_part": share(w["part"], 8)}


def format_cost(r: dict) -> str:
    a, b = r["now"] or {}, r["before"] or {}

    def cell(v: object, form: str) -> str:
        return "-" if v is None else format(v, form)

    def row(name: str, x: object, y: object, form: str) -> str:
        return f"  {name:<38}{cell(x, form):>14}{cell(y, form):>14}"

    lines = [f"  {'Real cost':<38}{'last ' + str(r['days']) + ' days':>14}{'before that':>14}"]
    for name, key, form in (("Total ($ at API prices)", "cost", ",.2f"), ("Chats", "chats", ","),
                            ("Replies", "replies", ","), ("Per chat ($)", "cost_per_chat", ",.2f"),
                            ("Per reply ($)", "cost_per_reply", ",.3f"),
                            ("Usual chat start (tokens)", "usual_chat_start", ",")):
        lines.append(row(name, a.get(key), b.get(key), form))
    for title, key in (("What it went on (%)", "share_by_kind"), ("Model (%)", "share_by_model"),
                       ("Of which, roughly (%)", "share_by_part")):
        x, y = a.get(key) or {}, b.get(key) or {}
        lines += ["", f"  {title}"] + [row("  " + k[:35], x.get(k), y.get(k), ".1f") for k in (x or y)]
    lines += ["", f"  {r['note']}", f"  Prices from {r['prices_from']}."]
    if r["unknown_models"]:
        lines.append(f"  No price known, guessed from its family: {', '.join(r['unknown_models'])}.")
    return "\n".join(lines)
