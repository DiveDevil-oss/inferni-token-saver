"""A file's outline (classes, functions, headings with line numbers), so Claude can read just the part it needs.

The read guard adds this to its answer when it turns down reading a big file whole: instead of searching
around first, Claude sees the map and reads the right range straight away.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

MAX_ENTRIES = 80
MAX_CHARS = 3000
GENERIC = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:"
    r"(?:function\*?|class|interface|enum|struct|impl|trait|fn|func|def|sub|procedure|module)\s+[\w$.<>]+"
    r"|(?:const|let|var)\s+[\w$]+\s*=\s*(?:async\s*)?(?:\([^)]*\)|[\w$]+)\s*=>"
    r"|(?:public|private|protected|internal|static|\s)+[\w<>\[\],\s]+\s+\w+\s*\([^;]*\)\s*\{?\s*$)")
HEADING = re.compile(r"^(#{1,4})\s+\S")


def _python(text: str) -> list[str]:
    tree = ast.parse(text)
    out: list[str] = []

    def walk(nodes: list[ast.stmt], depth: int) -> None:
        for n in nodes:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                kind = "class" if isinstance(n, ast.ClassDef) else "def"
                end = getattr(n, "end_lineno", n.lineno)
                out.append(f"{'  ' * depth}{n.lineno}-{end}  {kind} {n.name}")
                if depth < 1:
                    walk(n.body, depth + 1)
    walk(tree.body, 0)
    return out


def _generic(lines: list[str], markdown: bool) -> list[str]:
    out = []
    for i, line in enumerate(lines, 1):
        if (markdown and HEADING.match(line)) or (not markdown and GENERIC.match(line)):
            out.append(f"{i}  {line.strip()[:100]}")
    return out


def outline(path: Path) -> str | None:
    """The outline as text, or None when there's nothing useful to show."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    suffix = path.suffix.lower()
    entries: list[str] = []
    if suffix in (".py", ".pyw"):
        try:
            entries = _python(text)
        except (SyntaxError, ValueError, RecursionError):
            entries = []
    if not entries:
        entries = _generic(text.splitlines(), suffix in (".md", ".markdown", ".rst", ".txt"))
    if len(entries) < 2:
        return None
    shown, used = [], 0
    for e in entries[:MAX_ENTRIES]:
        if used + len(e) > MAX_CHARS:
            break
        shown.append(e)
        used += len(e) + 1
    more = len(entries) - len(shown)
    return "\n".join(shown) + (f"\n... and {more} more" if more else "")
