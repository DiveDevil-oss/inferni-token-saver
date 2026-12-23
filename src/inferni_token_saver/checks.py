"""Checks without a model, so exact and quick: check_code (mistakes and leaked secrets in what was changed) and
find_structure (code by its shape). Uses ruff, gitleaks, ast-grep and node when they are installed, and says which are
not. Only reads."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

RULES = "E9,F,B,PLE,ASYNC,S602,S605"     # real mistakes, not style
MOST = 40
NO_SECRET = {"discord-client-id"}       # public: it is in every invite link of a bot
PYTHON, SCRIPT = {".py", ".pyw"}, {".js", ".mjs", ".cjs"}


def tool(name: str) -> str | None:
    """Next to this Python first (its virtual environment), then on the PATH, then where winget puts it."""
    beside = shutil.which(name, path=str(Path(sys.executable).parent))
    links = Path.home() / "AppData/Local/Microsoft/WinGet/Links"
    return beside or shutil.which(name) or shutil.which(name, path=str(links))


def _run(args: list[str], cwd: Path, seconds: int = 60) -> subprocess.CompletedProcess:
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=seconds, stdin=subprocess.DEVNULL,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def changed(root: Path) -> list[str]:
    """Files changed since the last commit and new ones, as paths from root."""
    names: list[str] = []
    for args in (["diff", "--name-only", "--relative", "-z", "HEAD"],
                 ["ls-files", "--others", "--exclude-standard", "-z"]):
        r = _run(["git", *args], root)
        if r.returncode:
            raise ValueError((r.stderr.strip().splitlines() or ["git failed"])[0])
        names += [n for n in r.stdout.split("\0") if n]
    return [n for n in dict.fromkeys(names) if (root / n).is_file()]


def check_code(root: Path, everything: bool = False) -> dict[str, object]:
    if everything:
        r = _run(["git", "ls-files", "-z"], root)
        if r.returncode:
            raise ValueError("Not a git project")
        names = [n for n in r.stdout.split("\0") if n and (root / n).is_file()]
    else:
        names = changed(root)
    found: list[str] = []
    ran, missing = [], []

    def of(kinds: set[str]) -> list[str]:
        return [n for n in names if Path(n).suffix.lower() in kinds]

    if of(PYTHON):
        if ruff := tool("ruff"):
            ran.append("ruff")
            for part in _parts(of(PYTHON)):
                r = _run([ruff, "check", "--no-cache", "--extend-select", RULES, "--select", RULES,
                          "--output-format", "json", "--", *part], root)
                if r.returncode > 1:
                    raise ValueError(f"ruff failed: {r.stderr.strip()[:300]}")
                for f in json.loads(r.stdout or "[]"):
                    place = Path(f["filename"]).relative_to(root).as_posix()
                    found.append(f"{place}:{f['location']['row']} {f['code'] or 'syntax'} {f['message']}")
        else:
            missing.append("ruff")
    if of(SCRIPT):
        if node := tool("node"):
            ran.append("node --check")
            for name in of(SCRIPT)[:MOST]:
                r = _run([node, "--check", f"./{name}"], root)
                if r.returncode:
                    lines = r.stderr.strip().splitlines()
                    error = next((x for x in lines if "Error" in x), "syntax error")
                    found.append(f"{name}:{lines[0].rsplit(':', 1)[-1] if lines else '?'} {error}")
        else:
            missing.append("node")
    if names:
        if leaks := tool("gitleaks"):
            ran.append("gitleaks")
            for name in names if not everything else ["."]:
                r = _run([leaks, "dir", name, "--no-banner", "--redact", "--report-format", "json",
                          "--report-path", "-", "--exit-code", "0", "--log-level", "error"], root, 180)
                if r.returncode:
                    raise ValueError(f"gitleaks failed: {r.stderr.strip()[:300]}")
                known = {str((root / n).resolve()).lower() for n in names}
                for f in json.loads(r.stdout or "[]") or []:
                    path = (root / f["File"]).resolve()
                    place = f"{path.relative_to(root.resolve()).as_posix()}:{f['StartLine']} SECRET "
                    # Not files git ignores: secrets belong there. One line can fit more than one rule: say it once
                    if f["RuleID"] in NO_SECRET:
                        continue
                    if str(path).lower() in known and not any(x.startswith(place) for x in found):
                        found.append(place + f["Description"])
        else:
            missing.append("gitleaks")
    out: dict[str, object] = {"files": len(names), "ran": ran, "problems": len(found), "found": found[:MOST]}
    if missing:
        out["not_installed"] = missing
    return out


def _parts(names: list[str], size: int = 100) -> list[list[str]]:
    return [names[i:i + size] for i in range(0, len(names), size)]      # Windows has a limit on a command's length


def find_structure(root: Path, pattern: str, language: str, most: int = 20) -> dict[str, object]:
    sg = tool("ast-grep")
    if not sg:
        raise ValueError("ast-grep isn't installed. Get it with: pip install ast-grep-cli")
    r = _run([sg, "run", f"--pattern={pattern}", f"--lang={language}", "--json=compact", "."], root)
    if r.returncode > 1 or (r.returncode and r.stderr.strip()):
        raise ValueError(f"ast-grep: {r.stderr.strip()[:300]}")
    hits = json.loads(r.stdout or "[]")
    return {"matches": len(hits), "found": [
        f"{Path(h['file']).as_posix()}:{h['range']['start']['line'] + 1} {h['text'].splitlines()[0][:160]}"
        for h in hits[:most]]}
