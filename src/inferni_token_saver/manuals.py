"""Manuals of the libraries the projects use, kept on this computer (data folder, manuals\\) so an answer comes from
the right version's own text, not from memory. `--manuals` fetches or refreshes them with git (only
the folder with the text); find_docs and Inferni AI search them. They stay out of a search in your own projects.

Add your own in config.toml:  manuals = ["name = owner/repo branch-or-tag folder"]
"""
from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .knowledge import Source

KIND = "manual"
_LINE = re.compile(r"([\w.-]+)\s*=\s*([\w.-]+/[\w.-]+)\s+([\w./-]+)\s+([\w./-]+)")
STANDARD = """
discord.js = discordjs/discord.js main apps/guide/content
discord.py = Rapptz/discord.py v2.7.1 docs
express = expressjs/expressjs.com main src/content/api/5x
fastapi = fastapi/fastapi master docs/en/docs
node = nodejs/node v24.x doc/api
python = python/cpython 3.11 Doc/library
powershell = MicrosoftDocs/PowerShell-Docs main reference/5.1
ollama = ollama/ollama main docs
"""


@dataclass
class Manual:
    name: str
    repo: str
    ref: str
    folder: str


def wanted(extra: list[str] | None = None) -> list[Manual]:
    """The standard ones and the owner's; the same name again replaces the first. A wrong line is an error."""
    out: dict[str, Manual] = {}
    for line in [*STANDARD.strip().splitlines(), *(extra or [])]:
        m = _LINE.fullmatch(line.strip())
        if not m or ".." in line or m[3].startswith("-") or m[4].startswith(("-", "/")) or m[1].startswith("."):
            raise ValueError(f"manuals: write it as 'name = owner/repo branch folder', not {line!r}")
        out[m[1].lower()] = Manual(m[1].lower(), m[2], m[3], m[4].strip("/"))
    return list(out.values())


def _git(*args: str, cwd: Path) -> None:
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, errors="replace", timeout=600,
                       stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode:
        raise OSError((r.stderr.strip().splitlines() or ["git failed"])[-1])


def fetch(manual: Manual, folder: Path, base: str = "https://github.com/") -> Path:
    """Get or refresh one manual. The old copy stays until the new one is complete."""
    folder.mkdir(parents=True, exist_ok=True)
    new, home = folder / f".new-{manual.name}", folder / manual.name
    _remove(new)
    _git("clone", "-q", "--depth", "1", "--filter=blob:none", "--sparse", "--branch", manual.ref,
         f"{base}{manual.repo}.git", str(new), cwd=folder)
    _git("sparse-checkout", "set", "--no-cone", f"/{manual.folder}/", cwd=new)
    if not (new / manual.folder).is_dir():
        _remove(new)
        raise OSError(f"no folder {manual.folder} in {manual.repo} {manual.ref}")
    _remove(new / ".git")
    _remove(home)
    new.rename(home)
    return home


def _remove(folder: Path) -> None:
    def writable(again, path, _error):      # git makes its files read-only, and Windows won't delete those
        Path(path).chmod(0o700)
        again(path)
    if folder.exists():
        shutil.rmtree(folder, onerror=writable)


def sources(data_dir: Path) -> list[Source]:
    root = data_dir / "manuals"
    if not root.is_dir():
        return []
    return [Source(str(p.resolve()), KIND, p.resolve()) for p in sorted(root.iterdir())
            if p.is_dir() and not p.name.startswith(".")]


def pick(found: list[Source], library: str) -> list[Source]:
    """The manual asked for (discordjs also finds discord.js), or all when none is named."""
    def bare(name: str) -> str:
        return re.sub(r"[^a-z0-9]", "", name.lower())
    if not library.strip():
        return found
    exact = [s for s in found if bare(s.root.name) == bare(library)]
    return exact or [s for s in found if bare(library) and bare(library) in bare(s.root.name)]
