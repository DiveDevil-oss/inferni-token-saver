"""Handoff notes (carry a long chat's state into a fresh, cheap chat) and the running savings tally."""
from __future__ import annotations

import json
import re
import time
from pathlib import Path


class NoteError(ValueError):
    pass


def _slug(title: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return s[:50] or "handoff"


class Handoffs:
    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def save(self, title: str, summary: str, next_steps: str | None = None, files: list[str] | None = None) -> dict:
        if not title.strip() or not summary.strip():
            raise NoteError("A handoff needs a title and a summary")
        self.folder.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y-%m-%d %H:%M")
        name = f"{time.strftime('%Y%m%d-%H%M%S')}-{_slug(title)}"
        body = [f"# {title.strip()}", "", f"Saved {stamp}", "", "## Where we got to", "", summary.strip()]
        if next_steps and next_steps.strip():
            body += ["", "## Next steps", "", next_steps.strip()]
        if files:
            body += ["", "## Files involved", ""] + [f"- {f}" for f in files]
        path = self.folder / f"{name}.md"
        path.write_text("\n".join(body) + "\n", encoding="utf-8")
        return {"saved": name, "file": str(path),
                "tip": "Start a new chat and say: load my handoff " + repr(title.strip())}

    def _all(self) -> list[Path]:
        return sorted(self.folder.glob("*.md"), reverse=True) if self.folder.is_dir() else []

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


class Savings:
    """How many tokens the tools kept out of Claude's conversations (estimates)."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def record(self, tool: str, source_tokens: int, result_tokens: int) -> None:
        data = self._read()
        data.setdefault("since", time.strftime("%Y-%m-%d"))
        t = data.setdefault("tools", {}).setdefault(tool, {"uses": 0, "source": 0, "result": 0})
        t["uses"] += 1
        t["source"] += int(source_tokens)
        t["result"] += int(result_tokens)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
            tmp.replace(self.path)
        except OSError:
            pass  # the tally is nice to have, never worth failing a tool call over

    def report(self) -> dict:
        data = self._read()
        tools = data.get("tools", {})
        source = sum(t["source"] for t in tools.values())
        result = sum(t["result"] for t in tools.values())
        saved = max(0, source - result)
        return {"since": data.get("since"), "tokens_saved_estimate": saved,
                "percent_saved": round(100 * saved / source) if source else 0,
                "by_tool": {k: {"uses": v["uses"], "saved_estimate": max(0, v["source"] - v["result"])}
                            for k, v in sorted(tools.items())},
                "note": "Estimates: tokens Claude would have read without these tools, minus what it read instead."}
