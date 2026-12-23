"""--repo-check: what is lying about in your projects, and --missing-repos: which GitHub repos have no folder here.

Read only. It never fetches, deletes, commits or pushes, so "unpushed" is measured against what git last heard from
GitHub. A file, port or setting in a README counts as gone only when git's history shows the project once had it: a
README also names files of other programs, and files that are made later.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from .registry import Registry

DOCS = ("README.md", "CLAUDE.md")
MAX_TEXT_BYTES = 1_000_000
MOST_SHOWN = 12
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_SUFFIX = (r"py|pyw|js|mjs|cjs|ts|tsx|jsx|html|css|md|txt|toml|ini|cfg|ya?ml|json|jsonl|ps1|bat|cmd|sh|sql|db|exe|vbs|"
           r"png|jpg|svg|ico|rs|go|example")
_FILE = re.compile(rf"(?:[\w.@-]+(?: [\w.@-]+)*[\\/])*[\w.@-]+\.(?:{_SUFFIX})", re.IGNORECASE)
_TICKED = re.compile(r"(?<!`)`([^`\n]+)`(?!`)")
_LINK = re.compile(r"\]\(<?([^)>#\s]+)")
_PORT = re.compile(r"(?i)\bports?\s+(\d{4,5})\b|(?:localhost|127\.0\.0\.1|0\.0\.0\.0):(\d{2,5})\b")
_SETTING = re.compile(r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+|[a-z][a-z0-9]*(?:_[a-z0-9]+)+|--[a-z][a-z0-9-]+")


class RepoCheckError(RuntimeError):
    pass


def _git(root: Path, *args: str) -> str | None:
    """None when git says no. --no-optional-locks: even "status" writes nothing."""
    try:
        r = subprocess.run(["git", "--no-optional-locks", "-C", str(root), *args], capture_output=True, timeout=30,
                           stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.decode("utf-8", "replace").rstrip() if r.returncode == 0 else None


def _lines(text: str | None) -> list[str]:
    return [x for x in (text or "").splitlines() if x.strip()]


def _branches(root: Path) -> list[str]:
    """Unpushed commits, and branches whose work is already in the main branch."""
    out = []
    heads = _lines(_git(root, "for-each-ref", "--format=%(refname:short)", "refs/heads"))
    remotes = _lines(_git(root, "for-each-ref", "--format=%(refname) %(symref)", "refs/remotes"))
    if not _lines(_git(root, "remote")):
        out.append("no remote: nothing is pushed anywhere")
    else:
        for name in heads:
            count = _git(root, "rev-list", "--count", f"refs/heads/{name}", "--not", "--remotes")
            if count and count != "0":
                out.append(f"unpushed: {count} commit{'s' * (count != '1')} on {name}")
    refs = [x.split(" ")[0] for x in remotes]
    pointed = next((x.split(" ")[1] for x in remotes if x.startswith("refs/remotes/origin/HEAD ") and " " in x), "")
    main = pointed.removeprefix("refs/remotes/origin/") or next((n for n in ("main", "master") if n in heads), "")
    base = next((r for r in (f"refs/remotes/origin/{main}", f"refs/heads/{main}") if main and
                 (r in refs or r == f"refs/heads/{main}" and main in heads)), "")
    if base:
        merged = _lines(_git(root, "for-each-ref", "--format=%(refname)", f"--merged={base}", "refs/heads",
                             "refs/remotes"))
        now = _git(root, "symbolic-ref", "-q", "HEAD")
        for ref in merged:
            short = ref.removeprefix("refs/heads/").removeprefix("refs/remotes/")
            if ref != now and short.split("/", 1)[-1] not in (main, "HEAD") and short != main:
                where = "on the remote" if ref.startswith("refs/remotes/") else "local"
                out.append(f"merged branch left over ({where}): {short}")
    return out


def _tracked(root: Path) -> list[str]:
    return [n for n in (_git(root, "ls-files", "-coz", "--exclude-standard") or "").split("\0") if n]


def _code_text(root: Path, names: list[str]) -> str:
    """All text of the project that is not a document: what the README says should be in here somewhere."""
    parts = []
    for name in names:
        path = root / name
        if path.suffix.lower() == ".md" or path.name.lower().endswith(("lock", "-lock.json", "lock.yaml")):
            continue
        try:
            if path.stat().st_size > MAX_TEXT_BYTES:
                continue
            raw = path.read_bytes()
        except OSError:
            continue
        if b"\0" not in raw[:2000]:
            parts.append(raw.decode("utf-8", "replace"))
    return "\n".join(parts)


def _there(root: Path, name: str, tracked: set[str]) -> bool:
    name = name.replace("\\", "/").removeprefix("./").lower()
    if any(t == name or t.endswith("/" + name) for t in tracked):
        return True
    try:
        # Next to the projects counts too: a README may point at a neighbour
        return (root / name).exists() or (root.parent / name).exists()
    except OSError:
        return True


def _was_code(root: Path, word: str) -> bool:
    """Was this ever in the project's code? True too when git can't tell in time: better one hint too many."""
    found = _git(root, "log", "--all", "-1", "--format=%h", f"-S{word}", "--", ".", ":(exclude,icase)*.md")
    return found is None or bool(found)


def stale_references(root: Path) -> list[str]:
    """"README.md:12: file old.py" for each file, port or setting that the project once had and no longer has."""
    removed = _git(root, "-c", "core.quotepath=off", "log", "--all", "--no-renames", "--diff-filter=D", "--name-only",
                   "--format=")
    deleted = {n.rsplit("/", 1)[-1].lower() for n in _lines(removed)}
    once: dict[str, bool] = {}

    def gone(word: str) -> bool:
        if word not in once:
            once[word] = _was_code(root, word)
        return once[word]

    names = _tracked(root)
    tracked = {n.lower() for n in names}
    code = _code_text(root, names)
    low = code.lower()
    out: dict[str, None] = {}
    for doc in DOCS:
        try:
            text = (root / doc).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        fenced = False
        for n, line in enumerate(text.splitlines(), 1):
            if line.lstrip().startswith("```"):
                fenced = not fenced
                continue
            for m in _PORT.finditer(line):
                port = m.group(1) or m.group(2)
                if not re.search(rf"(?<!\d){port}(?!\d)", code) and gone(port):
                    out[f"{doc}:{n}: port {port}"] = None
            if fenced:
                continue
            ticked = [t.strip() for t in _TICKED.findall(line)]
            links = [x for x in _LINK.findall(line) if "://" not in x and not x.startswith("mailto:")]
            for name in ticked + [x.replace("%20", " ") for x in links]:
                if _FILE.fullmatch(name):
                    # Named in the code: made or read while it runs, so it is not stale
                    last = re.split(r"[\\/]", name)[-1].lower()
                    if last in deleted and last not in low and not _there(root, name, tracked):
                        out[f"{doc}:{n}: file {name}"] = None
            for name in ticked:
                setting = re.split(r"\s*[=:]\s*|\s", name, maxsplit=1)[0]
                if _SETTING.fullmatch(setting) and (setting == name or re.match(r"\s*[=:]", name[len(setting):])):
                    if not re.search(rf"(?<![\w-]){re.escape(setting)}(?![\w-])", code) and gone(setting):
                        out[f"{doc}:{n}: setting {setting}"] = None
    return list(out)


def check_project(root: Path) -> list[str]:
    if not (root / ".git").exists():
        return ["not a git project"]
    status = _git(root, "status", "--porcelain")
    if status is None:
        return ["git can't read this project"]
    out = []
    if changed := _lines(status):
        out.append(f"uncommitted: {len(changed)} file{'s' * (len(changed) != 1)}")
    out += _branches(root)
    out += [f"not found any more: {x}" for x in stale_references(root)]
    return out


def report(workspace: Path) -> str:
    out, clean = [], []
    for root in Registry(workspace).project_dirs():
        found = check_project(root)
        if not found:
            clean.append(root.name)
            continue
        more = [f"  ... and {len(found) - MOST_SHOWN} more"] if len(found) > MOST_SHOWN else []
        out.append("\n".join([root.name, *(f"  {x}" for x in found[:MOST_SHOWN]), *more]))
    if clean:
        out.append(f"Nothing to do: {', '.join(clean)}")
    return "\n\n".join(out) or "No projects."


def _repo_name(url: str) -> str:
    """owner/name in small letters, from any kind of GitHub address; "" for another site."""
    m = re.search(r"(?:^|[@/.])github\.com(?::\d+)?[:/]([^/\s]+/[^/\s]+?)(?:\.git)?/?$", url.strip(), re.IGNORECASE)
    return m.group(1).lower() if m else ""


def _github_repos() -> list[dict]:
    try:
        r = subprocess.run(["gh", "repo", "list", "--limit", "1000", "--json",
                            "nameWithOwner,url,isArchived,isFork,isPrivate"], capture_output=True, timeout=60,
                           stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)
    except (OSError, subprocess.SubprocessError) as e:
        raise RepoCheckError(f"GitHub's gh program did not run: {e}") from e
    if r.returncode != 0:
        raise RepoCheckError(f"gh: {r.stderr.decode('utf-8', 'replace').strip()[:300] or 'failed'}")
    return json.loads(r.stdout.decode("utf-8", "replace"))


def missing_repos(workspace: Path) -> list[str]:
    """Your GitHub repos that no project folder has as a remote. Compared by address: folders may have other names."""
    here = set()
    for root in Registry(workspace).project_dirs():
        if (root / ".git").exists():
            here |= {_repo_name(x.split()[1]) for x in _lines(_git(root, "remote", "-v")) if len(x.split()) > 1}
    out = []
    for repo in sorted(_github_repos(), key=lambda x: x["nameWithOwner"].lower()):
        if repo["nameWithOwner"].lower() not in here:
            kinds = [word for key, word in (("isPrivate", "private"), ("isFork", "fork"), ("isArchived", "archived"))
                     if repo.get(key)]
            out.append(repo["url"] + (f" ({', '.join(kinds)})" if kinds else ""))
    return out
