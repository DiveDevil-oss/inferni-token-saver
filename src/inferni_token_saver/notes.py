"""Handoff notes (carry a long chat's state into a fresh, cheap chat) and the running savings tally."""
from __future__ import annotations

import json
import os
import re
import threading
import time
from contextlib import contextmanager
from pathlib import Path


class NoteError(ValueError):
    pass


def _slug(title: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return s[:50] or "handoff"


KEEP_HANDOFFS = 50          # older notes are removed so the folder doesn't grow forever
KEEP_AUTO = 15              # automatic notes (from hooks) have their own limit, so they never push out saved ones
UPDATE_WITHIN_DAYS = 7       # saving under the same title within this time updates the note instead


class Handoffs:
    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def save(self, title: str, summary: str, next_steps: str | None = None, files: list[str] | None = None,
             now: float | None = None) -> dict:
        """Save a note. Saving again under the same title (within a week) updates that note, so a long piece
        of work keeps one up-to-date handoff instead of a pile of old ones."""
        if not title.strip() or not summary.strip():
            raise NoteError("A handoff needs a title and a summary")
        now = now or time.time()
        self.folder.mkdir(parents=True, exist_ok=True)
        slug = _slug(title)
        existing = next((p for p in self._all() if p.stem.split("-", 2)[-1] == slug
                         and now - p.stat().st_mtime < UPDATE_WITHIN_DAYS * 86400), None)
        stamp = time.strftime("%Y-%m-%d %H:%M", time.localtime(now))
        if existing:
            path = existing
            first = re.search(r"^Saved ([\d-]+ [\d:]+)", existing.read_text(encoding="utf-8"), re.M)
            saved_line = f"Saved {first.group(1) if first else stamp}, updated {stamp}"
        else:
            path = self.folder / f"{time.strftime('%Y%m%d-%H%M%S', time.localtime(now))}-{slug}.md"
            saved_line = f"Saved {stamp}"
        body = [f"# {title.strip()}", "", saved_line, "", "## Where we got to", "", summary.strip()]
        if next_steps and next_steps.strip():
            body += ["", "## Next steps", "", next_steps.strip()]
        if files:
            body += ["", "## Files involved", ""] + [f"- {f}" for f in files]
        path.write_text("\n".join(body) + "\n", encoding="utf-8")
        os.utime(path, (now, now))
        self._prune()
        return {"saved": path.stem, "updated": existing is not None, "file": str(path),
                "tip": "Start a new chat and say: continue from my handoff " + repr(title.strip())}

    @staticmethod
    def is_auto(path: Path) -> bool:
        return path.stem.split("-", 2)[-1].startswith("auto-")

    def _prune(self) -> None:
        notes = self._all()
        auto = [p for p in notes if self.is_auto(p)]
        own = [p for p in notes if not self.is_auto(p)]
        for old in auto[KEEP_AUTO:] + own[KEEP_HANDOFFS:]:
            try:
                old.unlink()
            except OSError:
                pass

    def _all(self) -> list[Path]:
        """Newest (most recently saved or updated) first."""
        if not self.folder.is_dir():
            return []
        return sorted(self.folder.glob("*.md"), key=lambda p: (p.stat().st_mtime, p.name), reverse=True)

    def list(self, limit: int = 20) -> list[dict]:
        out = []
        for p in self._all()[:limit]:
            first = p.read_text(encoding="utf-8").splitlines()[:1]
            out.append({"name": p.stem, "title": first[0].lstrip("# ").strip() if first else p.stem,
                        "saved": time.strftime("%Y-%m-%d %H:%M", time.localtime(p.stat().st_mtime))})
        return out

    def load(self, name: str = "latest") -> dict:
        notes = self._all()
        if not notes:
            raise NoteError("No handoffs saved yet")
        key = name.strip().lower()
        if key in ("", "latest", "last"):
            p = notes[0]
        else:
            matches = [p for p in notes if p.stem.lower() == key] or \
                      [p for p in notes if key in p.read_text(encoding="utf-8").splitlines()[0].lower()] or \
                      [p for p in notes if _slug(key) in p.stem]
            if not matches:
                raise NoteError(f"No handoff matches {name!r}. Use list_handoffs to see them.")
            p = matches[0]
        return {"name": p.stem, "handoff": p.read_text(encoding="utf-8")}


class Activity:
    """How busy this session has been since the last handoff, to remind Claude to save one.

    The server can't see the chat itself, so this counts tool calls and the tokens they returned. A pause of
    more than IDLE_RESET_S usually means a new chat, so the count starts again.
    """

    IDLE_RESET_S = 30 * 60
    # Rough size of a chat as seen from a tool: what the app loads before any message (instructions, tool
    # descriptions), plus the tool results, plus about this much for each exchange (the question, Claude's reply
    # and the tool call). It only ever counts what passed through these tools, so it errs on the low side.
    CONTEXT_BASELINE = 25_000
    CONTEXT_PER_CALL = 1_200

    def __init__(self, after_calls: int = 25, after_tokens: int = 30_000, window: int = 200_000,
                 percent: int = 85, estimate_context: bool = False) -> None:
        self.after_calls = after_calls
        self.after_tokens = after_tokens
        self.window = window
        self.percent = percent
        self.estimate_context = estimate_context
        self.last = 0.0
        self.reset()
        self._reset_context()

    def reset(self) -> None:
        """A handoff was saved: start counting for the next one. The chat itself carries on, so the context
        estimate is not reset."""
        self.calls = 0
        self.tokens = 0
        self.reminders = 0

    def _reset_context(self) -> None:
        self.ctx_calls = 0
        self.ctx_tokens = 0
        self.ctx_reminders = 0

    def estimated_context(self) -> int:
        return self.CONTEXT_BASELINE + self.ctx_tokens + self.ctx_calls * self.CONTEXT_PER_CALL

    def context_note(self) -> str | None:
        """For apps without hooks (Claude Desktop): a rough 'the chat is getting full' reminder, at the new-chat
        percentage of the window and again every 10% after that. None when switched off or not yet due."""
        if not self.estimate_context:
            return None
        used = self.estimated_context()
        if used < self.window * self.percent / 100 + self.ctx_reminders * self.window * 0.10:
            return None
        self.ctx_reminders += 1
        share = min(99, round(100 * used / self.window))
        return (f"Rough estimate: this chat is about {share}% full (counted from tool results, so the real figure "
                "may be higher). Save a handoff now with save_handoff (reuse the same title), then suggest "
                "continuing in a fresh chat with load_handoff, and tell the user in one or two lines.")

    def note(self, tokens: int, now: float | None = None) -> str | None:
        """Count one tool call. Returns a reminder when a handoff is due (then again at twice the amount)."""
        now = now or time.time()
        if self.last and now - self.last > self.IDLE_RESET_S:
            self.reset()
            self._reset_context()      # a long pause usually means a new chat
        self.last = now
        self.calls += 1
        self.tokens += max(0, tokens)
        self.ctx_calls += 1
        self.ctx_tokens += max(0, tokens)
        level = self.reminders + 1
        if self.calls >= self.after_calls * level or self.tokens >= self.after_tokens * level:
            self.reminders += 1
            return (f"This chat has used these tools a lot ({self.calls} calls, about {self.tokens:,} tokens of "
                    "results since the last handoff). Save a handoff now with save_handoff (reuse the same title "
                    "to update an earlier one) and tell the user in one line. Don't suggest a new chat for this; "
                    "that waits until the context is 85% full.")
        return None


class Savings:
    """How many tokens the tools kept out of Claude's conversations (estimates)."""

    _thread_lock = threading.Lock()   # calls in one server run in threads; several servers can share the file
    REPEAT_WINDOW = 3600              # seconds: the same source again within this time is already in the chat

    def __init__(self, path: Path) -> None:
        self.path = path
        self._seen: dict[str, float] = {}

    @contextmanager
    def _locked(self, timeout: float = 5.0, stale: float = 10.0):
        """Only one record() at a time, across threads and across processes (lock file). Never blocks for long."""
        lock = self.path.with_suffix(".lock")
        with self._thread_lock:
            fd, deadline = None, time.monotonic() + timeout
            try:
                lock.parent.mkdir(parents=True, exist_ok=True)
                while fd is None:
                    try:
                        fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                    except FileExistsError:
                        try:
                            if time.time() - lock.stat().st_mtime > stale:
                                lock.unlink()      # left behind by a crashed process
                                continue
                        except OSError:
                            pass
                        if time.monotonic() > deadline:
                            break                  # give up waiting: better a rare lost count than a stuck tool
                        time.sleep(0.01)
            except OSError:
                pass
            try:
                yield
            finally:
                if fd is not None:
                    os.close(fd)
                    try:
                        lock.unlink()
                    except OSError:
                        pass

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    @staticmethod
    def _bucket(d: dict) -> dict:
        return {"uses": int(d.get("uses", 0)), "source": int(d.get("source", 0)), "result": int(d.get("result", 0))}

    @staticmethod
    def _saved(b: dict) -> int:
        return max(0, b["source"] - b["result"])

    def _is_repeat(self, key: str | None, now: float) -> bool:
        """True if this source was already read through the tools within REPEAT_WINDOW. Without the tools Claude
        would have read it once and had it in the chat since, so a repeat is not a new saving."""
        if not key:
            return False
        last = self._seen.get(key)
        self._seen[key] = now
        if len(self._seen) > 500:
            self._seen = {k: t for k, t in self._seen.items() if now - t < self.REPEAT_WINDOW}
        return last is not None and now - last < self.REPEAT_WINDOW

    def record(self, tool: str, source_tokens: int, result_tokens: int, today: str | None = None,
               key: str | None = None, now: float | None = None) -> dict[str, int]:
        """Add one use, and return the running totals so the tool can show them. `key` names the source read
        (path or URL plus size); asking about the same source again within an hour counts the use but saves 0."""
        repeat = self._is_repeat(key, time.time() if now is None else now)
        if repeat:
            source_tokens = result_tokens
        with self._locked():
            data = self._read()
            today = today or time.strftime("%Y-%m-%d")
            data.setdefault("since", today)
            tool_bucket = data.setdefault("tools", {}).setdefault(tool, {})
            day_bucket = data.setdefault("days", {}).setdefault(today, {})
            for bucket in (tool_bucket, day_bucket):
                b = self._bucket(bucket)
                bucket.update(uses=b["uses"] + 1, source=b["source"] + int(source_tokens),
                              result=b["result"] + int(result_tokens))
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
                tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
                tmp.replace(self.path)
            except OSError:
                pass  # the tally is nice to have, never worth failing a tool call over
        out = {"this_call": max(0, int(source_tokens) - int(result_tokens)),
               "today": self._saved(self._bucket(data["days"][today])),
               "all_time": sum(self._saved(self._bucket(t)) for t in data["tools"].values())}
        if repeat:
            out["repeat"] = True      # same source as an earlier call: no new saving counted
        return out

    def report(self, today: str | None = None) -> dict:
        data = self._read()
        today = today or time.strftime("%Y-%m-%d")
        tools = {k: self._bucket(v) for k, v in data.get("tools", {}).items()}
        days = {k: self._bucket(v) for k, v in data.get("days", {}).items()}
        week_start = time.strftime("%Y-%m-%d", time.localtime(time.mktime(time.strptime(today, "%Y-%m-%d"))
                                                              - 6 * 86400))
        week = [b for d, b in days.items() if week_start <= d <= today]
        source = sum(t["source"] for t in tools.values())
        saved = sum(self._saved(t) for t in tools.values())
        uses = sum(t["uses"] for t in tools.values())
        out = {
            "since": data.get("since"),
            "today": {"saved": self._saved(days[today]) if today in days else 0,
                      "uses": days[today]["uses"] if today in days else 0},
            "last_7_days": {"saved": sum(self._saved(b) for b in week), "uses": sum(b["uses"] for b in week)},
            "all_time": {"saved": saved, "uses": uses, "percent_saved": round(100 * saved / source) if source else 0},
            "by_tool": {k: {"uses": v["uses"], "saved": self._saved(v)}
                        for k, v in sorted(tools.items(), key=lambda kv: -self._saved(kv[1]))},
            "by_day": {d: self._saved(b) for d, b in sorted(days.items())[-14:]},
            "note": "Token estimates: what Claude would have read without these tools, minus what it read instead.",
        }
        if uses:
            out["headline"] = (f"Saved about {saved:,} tokens over {uses} uses since {data.get('since')} "
                               f"({out['all_time']['percent_saved']}% less than reading everything in full).")
        else:
            out["headline"] = "Nothing saved yet. Savings appear once Claude uses these tools on files or pages."
        return out
