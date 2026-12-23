"""Follow a function to the functions it calls, so "does X do Y?" is answered from what X really runs.

A function often hands the work on, so a model that reads only the first one wrongly says "no". This puts the called
functions next to it, two steps deep.
"""
from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path

from .repomap import CODE_SUFFIXES, COMMON, _defs

STEPS = 2
BODY_LINES = 40
MOST_FUNCTIONS = 14
MOST_PLACES = 2     # a name defined in more places than this says too little about which one is called

_USED = re.compile(r"\.([A-Za-z_]\w*)|\b([A-Za-z_]\w*)\s*\(")
_NAMED = re.compile(r"`([A-Za-z_]\w*)(?:\(\))?`|\b([A-Za-z_]\w*)\(|"
                    r"\b([a-z0-9]+(?:_[a-z0-9]+)+|_[a-z]\w+|[a-z]+[A-Z]\w*)\b")


def names_in(text: str) -> list[str]:
    """Words in a question or answer that look like a function: in backticks, with a bracket, or written_like_this."""
    found = (next(g for g in m.groups() if g) for m in _NAMED.finditer(text))
    return list(dict.fromkeys(n for n in found if len(n) > 2))


def _is_test(path: Path) -> bool:
    return path.name.startswith("test_") or "tests" in path.parts or ".test." in path.name


def body(lines: list[str], start: int) -> int:
    """Last line (1 = top) of the function that starts at this line, by its indent."""
    indent = len(lines[start - 1]) - len(lines[start - 1].lstrip())
    last = start
    for n in range(start + 1, len(lines) + 1):
        line = lines[n - 1]
        if not line.strip():
            continue
        if len(line) - len(line.lstrip()) <= indent:
            if line.lstrip().startswith((")", "{")):     # the end of a long first line
                last = n
                continue
            return n if line.lstrip().startswith("}") else last
        last = n
    return last


def follow(files: Iterable[tuple[Path, str]], name: str) -> list[tuple[Path, int, int, str]]:
    """(file, first line, last line, how it was reached) for the function and what it calls; [] when it isn't there."""
    texts: dict[Path, list[str]] = {}
    places: dict[str, list[tuple[Path, int]]] = defaultdict(list)
    for path, text in files:
        if path.suffix.lower() not in CODE_SUFFIXES or _is_test(path):
            continue
        texts[path] = text.splitlines()
        for found, line, sign in _defs(path, text):
            if not re.match(r"(?:export\s+)?(?:default\s+)?(?:class|interface|enum|struct|type|module)\b", sign):
                places[found].append((path, line))
    out: list[tuple[Path, int, int, str]] = []
    done: set[tuple[Path, int]] = set()
    todo = [(path, line, name) for path, line in places.get(name, [])[:MOST_PLACES]]
    for step in range(STEPS + 1):
        later = []
        for path, line, way in todo:
            if (path, line) in done or len(out) >= MOST_FUNCTIONS:
                continue
            done.add((path, line))
            last = body(texts[path], line)
            out.append((path, line, min(last, line + BODY_LINES - 1), way))
            if step == STEPS:
                continue
            used = (a or b for a, b in _USED.findall("\n".join(texts[path][line:last])))
            for called in dict.fromkeys(used):
                at = places.get(called, [])
                if called in COMMON or not at:
                    continue
                near = [p for p in at if p[0] == path] or at
                if len(near) <= MOST_PLACES:
                    later += [(p, n, f"{way} -> {called}") for p, n in near]
        todo = later
    return out
