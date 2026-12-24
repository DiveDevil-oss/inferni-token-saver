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
    def __init__(self, path: Path, embed=None, embed_model: str = "") -> None:
        """embed: (texts, query=False) -> vectors (or None for word matching only)."""
        self.path = path
        self.embed = embed
        self.embed_model = embed_model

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
                item["embed_model"] = self.embed_model
            except Exception:  # noqa: BLE001 - word matching still works
                pass
        items = self.all()
        same = [i for i in items if i["mistake"] == item["mistake"] and i.get("project") == project]
        if same:
            items.remove(same[0])
        items.append(item)
        self._save(items)
        return self._plain(item)

    def _save(self, items: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("".join(json.dumps(i, ensure_ascii=False) + "\n" for i in items[-MAX_LESSONS:]),
                             encoding="utf-8")

    @staticmethod
    def _plain(item: dict) -> dict:
        return {k: v for k, v in item.items() if k not in ("vector", "embed_model")}

    def _refresh(self, items: list[dict]) -> None:
        """Vectors of two models can't be compared: after a change of model, embed the old lessons again."""
        old = [i for i in items if i.get("vector") and i.get("embed_model") != self.embed_model]
        if old:
            vectors = self.embed([f"{i['mistake']}\n{i['fix']}" for i in old])
            for i, v in zip(old, vectors, strict=True):
                i["vector"], i["embed_model"] = v, self.embed_model
            self._save(items)

    def closest(self, task: str, project: str = "", limit: int = 6, least: float = 0.0) -> list[dict]:
        """least: how near by meaning a lesson must be; lessons that can't be compared by meaning are then left out."""
        items = self.all()
        if not items:
            return []
        qvec = None
        if self.embed and any("vector" in i for i in items):
            try:
                self._refresh(items)
                qvec = self.embed([task], query=True)[0]
            except Exception:  # noqa: BLE001
                qvec = None
        words = _words(task)
        scored = []
        for i in items:
            if qvec is not None and i.get("vector"):
                s = _cosine(qvec, i["vector"])
                if s < least:
                    continue
            elif least:
                continue
            else:
                lw = _words(f"{i['mistake']} {i['fix']}")
                s = len(words & lw) / (len(lw) or 1) ** 0.5
            if project and i.get("project") == project:
                s *= 1.3
            scored.append((s, i))
        scored.sort(key=lambda t: -t[0])
        return [self._plain(i) for s, i in scored[:limit] if s > 0]


def lessons_prompt(items: list[dict]) -> str:
    if not items:
        return ""
    lines = [f"- Don't: {i['mistake']}\n  Do: {i['fix']}" for i in items]
    return "Lessons from earlier corrections (follow them):\n" + "\n".join(lines)
