"""Answer cache: the same question about the same text (same model, same settings) is answered from disk.

The key is a hash of the exact text plus the question and settings, so any change to the file or page means a
fresh answer. Entries older than ``cache_days`` are ignored and tidied away.
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

MAX_ENTRIES = 2000


class AnswerCache:
    def __init__(self, folder: Path, days: int) -> None:
        self.folder = folder
        self.max_age = days * 86400

    @staticmethod
    def key(*parts: object) -> str:
        h = hashlib.sha256()
        for p in parts:
            h.update(str(p).encode("utf-8", "replace"))
            h.update(b"\x00")
        return h.hexdigest()[:32]

    def get(self, key: str, now: float | None = None) -> dict | None:
        if self.max_age <= 0:
            return None
        path = self.folder / f"{key}.json"
        try:
            if (now or time.time()) - path.stat().st_mtime > self.max_age:
                return None
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def put(self, key: str, value: dict) -> None:
        if self.max_age <= 0:
            return
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            (self.folder / f"{key}.json").write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
            self._tidy()
        except OSError:
            pass

    def _tidy(self) -> None:
        entries = sorted(self.folder.glob("*.json"), key=lambda p: p.stat().st_mtime)
        cutoff = time.time() - self.max_age
        for i, p in enumerate(entries):
            if i < len(entries) - MAX_ENTRIES or p.stat().st_mtime < cutoff:
                try:
                    p.unlink()
                except OSError:
                    pass
