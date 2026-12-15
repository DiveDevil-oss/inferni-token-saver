"""Repo map: a ranked list of a project's most important functions and classes, within a token budget.

Like Aider's repo-map: definitions are found in each code file (Python with ast, other languages by pattern), a
file that uses a name defined in another file links to it, and PageRank over those links ranks files by how much
the rest of the project leans on them. A question or focus files tilt the ranking towards what they mention.
Claude gets the signatures with line numbers, so it reads only the right ranges. No local model needed.
"""
from __future__ import annotations

import ast
import re
from collections import Counter, defaultdict
from pathlib import Path

CODE_SUFFIXES = {".py", ".pyw", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".go", ".rs", ".java", ".kt", ".cs",
                 ".cpp", ".cc", ".c", ".h", ".hpp", ".rb", ".php", ".swift", ".lua", ".ps1"}
MAX_FILES = 3000
MAX_FILE_BYTES = 400_000
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
DEF = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:static\s+)?"
    r"(?:function\*?|class|interface|enum|struct|impl|trait|fn|func|def|type|module)\s+([A-Za-z_]\w*)"
    r"|^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_]\w*)\s*=\s*(?:async\s*)?(?:\([^)]*\)|\w+)\s*=>"
    r"|^\s*(?:public|private|protected|internal)\s+(?:static\s+)?[\w<>\[\],\s]+?\s+([A-Za-z_]\w*)\s*\(")
CODE_GLOB = "*.{" + ",".join(sorted(s[1:] for s in CODE_SUFFIXES)) + "}"
COMMON = {"self", "this", "None", "True", "False", "null", "true", "false", "return", "function", "const", "class",
          "def", "import", "from", "string", "number", "init", "main", "get", "set", "new", "run", "test"}


def _defs(path: Path, text: str) -> list[tuple[str, int, str]]:
    """(name, line, signature) for each definition."""
    lines = text.splitlines()
    out = []
    if path.suffix in (".py", ".pyw"):
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError, RecursionError):
            tree = None
        if tree is not None:
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    sig = lines[node.lineno - 1].strip() if node.lineno <= len(lines) else node.name
                    out.append((node.name, node.lineno, sig.rstrip(":")[:110]))
            return out
    for i, line in enumerate(lines, 1):
        m = DEF.match(line)
        if m:
            name = next(g for g in m.groups() if g)
            out.append((name, i, line.strip().rstrip("{").strip()[:110]))
    return out


def _pagerank(nodes: list[str], edges: dict[str, Counter], bias: dict[str, float], rounds: int = 30,
              damping: float = 0.85) -> dict[str, float]:
    n = len(nodes)
    total_bias = sum(bias.values())
    base = {f: (bias.get(f, 0) / total_bias if total_bias else 1 / n) for f in nodes}
    rank = dict(base)
    for _ in range(rounds):
        new = {f: (1 - damping) * base[f] for f in nodes}
        for src in nodes:
            out = edges.get(src)
            if not out:
                for f in nodes:
                    new[f] += damping * rank[src] * base[f]
                continue
            weight = sum(out.values())
            for dst, w in out.items():
                new[dst] += damping * rank[src] * w / weight
        rank = new
    return rank


def repo_map(files: list[Path], root: Path, question: str | None = None, focus: list[Path] | None = None,
             max_tokens: int = 1500) -> dict[str, object]:
    texts: dict[str, str] = {}
    code = [f for f in files if f.suffix.lower() in CODE_SUFFIXES][:MAX_FILES]   # filter first, then cap
    for f in code:
        try:
            if f.stat().st_size <= MAX_FILE_BYTES:
                texts[f.relative_to(root).as_posix()] = f.read_text(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            continue
    defs = {rel: _defs(Path(rel), t) for rel, t in texts.items()}
    where: dict[str, set[str]] = defaultdict(set)
    for rel, ds in defs.items():
        for name, _line, _sig in ds:
            if name not in COMMON and not name.startswith("__"):
                where[name].add(rel)
    uses: dict[str, Counter] = {rel: Counter(m for m in IDENT.findall(t) if m in where) for rel, t in texts.items()}
    edges: dict[str, Counter] = defaultdict(Counter)
    for rel, used in uses.items():
        for name, count in used.items():
            homes = where[name] - {rel}
            for home in homes:
                edges[rel][home] += min(count, 10) ** 0.5 / len(homes)
    words = {w.lower() for w in IDENT.findall(question or "")}
    focus_rel = {p.relative_to(root).as_posix() for p in focus or [] if p.is_relative_to(root)}
    bias = {}
    for rel in texts:
        b = 1.0
        if rel in focus_rel:
            b += 20
        b += 5 * sum(1 for w in words if w in rel.lower())
        b += 3 * sum(1 for name, _l, _s in defs[rel] if name.lower() in words)
        bias[rel] = b
    rank = _pagerank(list(texts), edges, bias)
    # score each definition: its file's rank times how much the other files use it
    used_by_others = Counter()
    for rel, used in uses.items():
        for name, count in used.items():
            if rel not in where[name] or len(where[name]) > 1:
                used_by_others[name] += count
    scored = []
    for rel, ds in defs.items():
        for name, line, sig in ds:
            s = rank[rel] * (1 + used_by_others.get(name, 0)) * (3 if name.lower() in words else 1)
            scored.append((s, rel, line, sig))
    scored.sort(reverse=True)
    budget = max_tokens * 4
    chosen: dict[str, list[tuple[int, str]]] = defaultdict(list)
    used_chars = 0
    for _s, rel, line, sig in scored:
        cost = len(sig) + 8 + (0 if rel in chosen else len(rel) + 2)
        if used_chars + cost > budget:
            break
        chosen[rel].append((line, sig))
        used_chars += cost
    order = sorted(chosen, key=lambda r: -rank[r])
    text = "\n".join(f"{rel}:\n" + "\n".join(f"  {ln}  {sig}" for ln, sig in sorted(chosen[rel])) for rel in order)
    all_defs = sum(len(d) for d in defs.values())
    shown = sum(len(v) for v in chosen.values())
    return {"map": text, "files_scanned": len(texts), "definitions": all_defs, "shown": shown,
            # only the files on the map, about one ranged read each: nobody reads a whole project
            "source_chars": sum(min(len(texts[f]), 16_000) for f in chosen)}
