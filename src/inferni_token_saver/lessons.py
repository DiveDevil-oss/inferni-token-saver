"""Lessons memory for the coding model: each time Claude fixes code that write_code drafted, the mistake and the
fix are saved. The lessons closest to a new coding job are put into its prompt, so the local model stops
repeating the same mistakes and picks up the project's style.

Lessons live in lessons.jsonl in the data folder, one per line. Closest means by meaning (the embedding model)
when it is running, else by shared words.
"""
from __future__ import annotations

import json
import math
import re
import time
from pathlib import Path

MAX_LESSONS = 2000
WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")


def _words(text: str) -> set[str]:
    return {w.lower() for w in WORD.findall(text)}


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


class Lessons:
    def __init__(self, path: Path, embed=None) -> None:
        """embed: texts -> vectors (or None for word matching only)."""
        self.path = path
        self.embed = embed

    def all(self) -> list[dict]:
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        out = []
        for line in lines:
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if isinstance(item, dict) and item.get("mistake"):
                out.append(item)
        return out

    def add(self, mistake: str, fix: str, project: str = "", language: str = "") -> dict:
        item = {"mistake": mistake.strip(), "fix": fix.strip(), "project": project, "language": language,
                "time": time.strftime("%Y-%m-%d %H:%M")}
        if self.embed:
            try:
                item["vector"] = self.embed([f"{mistake}\n{fix}"])[0]
            except Exception:  # noqa: BLE001 - word matching still works
                pass
        items = self.all()
        same = [i for i in items if i["mistake"] == item["mistake"] and i.get("project") == project]
        if same:
            items.remove(same[0])
        items.append(item)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("".join(json.dumps(i, ensure_ascii=False) + "\n" for i in items[-MAX_LESSONS:]),
                             encoding="utf-8")
        return {k: v for k, v in item.items() if k != "vector"}

    def closest(self, task: str, project: str = "", limit: int = 6) -> list[dict]:
        items = self.all()
        if not items:
            return []
        qvec = None
        if self.embed and any("vector" in i for i in items):
            try:
                qvec = self.embed([task])[0]
            except Exception:  # noqa: BLE001
                qvec = None
        words = _words(task)
        scored = []
        for i in items:
            if qvec is not None and i.get("vector"):
                s = _cosine(qvec, i["vector"])
            else:
                lw = _words(f"{i['mistake']} {i['fix']}")
                s = len(words & lw) / (len(lw) or 1) ** 0.5
            if project and i.get("project") == project:
                s *= 1.3
            scored.append((s, i))
        scored.sort(key=lambda t: -t[0])
        return [{k: v for k, v in i.items() if k != "vector"} for s, i in scored[:limit] if s > 0]


def lessons_prompt(items: list[dict]) -> str:
    if not items:
        return ""
    lines = [f"- Don't: {i['mistake']}\n  Do: {i['fix']}" for i in items]
    return "Lessons from earlier corrections (follow them):\n" + "\n".join(lines)
