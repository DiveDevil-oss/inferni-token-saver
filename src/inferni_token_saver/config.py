"""Settings, read once at start-up from a small TOML file. Everything is optional.

Example ``config.toml``::

    # Folders the AI may search and read. Default: your home folder.
    roots = ["C:/Users/me/projects", "D:/logs"]

    # Local model for summaries. "auto" picks Ollama, then LM Studio, and the first model found.
    model = "auto"
    ollama_url = "http://127.0.0.1:11434"
    lmstudio_url = "http://127.0.0.1:1234"

    # How much text the local model reads at once (tokens). Bigger needs more graphics memory.
    context_tokens = 32768
"""
from __future__ import annotations

import os
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

ENV_CONFIG = "INFERNI_TS_CONFIG"
ENV_ROOTS = "INFERNI_TS_ROOTS"
ENV_MODEL = "INFERNI_TS_MODEL"
ENV_DATA_DIR = "INFERNI_TS_DATA_DIR"
KNOWN = {"roots", "model", "ollama_url", "lmstudio_url", "context_tokens", "allow_private_urls", "data_dir",
         "return_whole_below", "max_share", "max_result_tokens", "check_answers", "auto_handoff",
         "handoff_after_calls", "handoff_after_tokens", "context_window", "new_chat_at_percent",
         "read_guard", "read_guard_lines", "page_text_max_chars", "approx_context_reminder",
         "new_chat_after_tokens", "workspace", "squash", "squash_max_chars", "terse", "auto_handoff_hooks",
         "unsaved_check", "notes_files",
         "fast_model", "embed_model", "ai_page", "owner_name", "web_search", "status_url", "picture_games", "ai_map",
         "smart_squash", "smart_squash_seconds", "llm_handoff", "llm_outline",
         "cache_days", "vision_model", "code_model", "clean_web", "render_js", "scan_max_pages",
         "doc_guard", "describe_screenshots", "screenshot_seconds", "manuals",
         "screenshot_width"}


class ConfigError(ValueError):
    pass


@dataclass
class Config:
    roots: list[Path] = field(default_factory=lambda: [Path.home()])
    model: str = "auto"
    ollama_url: str = "http://127.0.0.1:11434"
    lmstudio_url: str = "http://127.0.0.1:1234"
    context_tokens: int = 32768
    allow_private_urls: bool = False
    data_dir: Path = field(default_factory=lambda: default_data_dir())
    # The cost/saving limit: texts smaller than return_whole_below tokens come back whole; otherwise a result
    # (checked answer plus the real lines behind it) costs at most max_share of the whole text, capped at
    # max_result_tokens. check_answers checks the local model's answer against the text.
    return_whole_below: int = 1500
    max_share: float = 0.15
    max_result_tokens: int = 1500
    check_answers: bool = True
    # Automatic handoffs: Claude is told to save (and update) handoffs itself, and results remind it once this
    # many tool calls or tokens of results have gone by since the last one.
    auto_handoff: bool = True
    handoff_after_calls: int = 25
    handoff_after_tokens: int = 30_000
    # New-chat reminder (Claude Code hook): suggest a fresh chat only once the context is this full.
    context_window: int = 200_000
    new_chat_at_percent: int = 85
    # Claude Code hook: also suggest a fresh chat each time the chat has processed this many tokens in total
    # (every reply re-reads the whole chat, so long chats cost far more than their size suggests). 0 = off.
    new_chat_after_tokens: int = 10_000_000
    # For apps without hooks (Claude Desktop): a rough new-chat reminder counted from tool results. Skipped in
    # Claude Code, where the hook knows the real figure.
    approx_context_reminder: bool = True
    # Read guard (Claude Code hook): turn down whole reads of files over this many lines, re-reads of unchanged
    # files, and page text over this many characters. Claude can repeat a call to get it anyway.
    read_guard: bool = True
    read_guard_lines: int = 200
    page_text_max_chars: int = 8000
    # Output squasher (Claude Code PostToolUse hook): tidy noisy command/browser output and park anything still
    # over squash_max_chars in a file, giving Claude its start, end, error lines and the file's path.
    squash: bool = True
    squash_max_chars: int = 6000
    # SessionStart hook: short-answer rules for Claude, and a warning when CLAUDE.md/MEMORY.md grow big.
    terse: bool = True
    # PreCompact/SessionEnd hooks: save an automatic handoff from the transcript and log the chat's real usage.
    auto_handoff_hooks: bool = True
    # Stop hook: ask Claude once to save project changes that never reached the notes. notes_files: your own notes
    # files that count as "saved" too, next to project memory, handoffs and Claude's memory notes.
    unsaved_check: bool = True
    notes_files: list[Path] = field(default_factory=list)
    # Local-model helpers. fast_model: a small model for quick jobs in hooks ("" = the main model). smart_squash:
    # the squasher adds the local model's short gist (and likely cause/fix if it failed) on top of the exact
    # lines, if it answers within smart_squash_seconds. llm_handoff: automatic handoffs are written by the local
    # model. llm_outline: the read guard asks the local model for a map of big files that have no code outline.
    # embed_model: for find_code (search by meaning). cache_days: how long local-model answers are reused.
    fast_model: str = ""
    embed_model: str = "embeddinggemma-2"
    # manuals: extra library manuals for --manuals, each "name = owner/repo branch folder"
    manuals: list[str] = field(default_factory=list)
    # Inferni AI's chat only. owner_name: what it calls the owner. web_search: a search region, for example "uk-en"
    # ("" = no web). status_url: a page of your own that gives the live state of apps and computers as JSON.
    # picture_games: the games your pictures are mostly from, for example "Sea of Thieves, DayZ".
    owner_name: str = ""
    web_search: str = ""
    status_url: str = ""
    # A short text file of your own about your devices and services: the chat always has it in front of it.
    ai_map: Path | None = None
    picture_games: str = ""
    ai_page: str = ""       # address of the owner's Inferni AI page, named when Claude's usage runs out
    smart_squash: bool = True
    smart_squash_seconds: int = 6
    llm_handoff: bool = True
    llm_outline: bool = True
    cache_days: int = 7
    # Documents, pictures and the web. vision_model: the model that looks at pictures and scanned pages ("" = the
    # main model; gemma4 can see). code_model: the model behind write_code ("" = the main model). clean_web: keep
    # only a page's main text (needs trafilatura). render_js: pages that show nothing without JavaScript are
    # opened in a hidden Edge/Chrome (needs playwright). scan_max_pages: scanned PDF pages read by the vision
    # model per call. doc_guard: the read guard points PDFs, Office files and big pictures to summarize_file /
    # describe_image first. describe_screenshots: browser screenshots reach Claude as the vision model's text
    # description instead of the picture (off by default: Claude can't click by pixels from a description).
    vision_model: str = ""
    code_model: str = ""
    clean_web: bool = True
    render_js: bool = True
    scan_max_pages: int = 10
    doc_guard: bool = True
    describe_screenshots: bool = False
    screenshot_seconds: int = 30
    # Full-size browser screenshots are made this wide before Claude sees them, unless the call sets a scale. 0 = off.
    screenshot_width: int = 1100
    # Project memory: a folder whose subfolders are your projects. PROJECTS.md is kept up to date there. None = off.
    workspace: Path | None = None
    source: Path | None = None


def default_config_path() -> Path:
    """config.toml in the data folder if it is there: every program sees that one, also Windows tasks (see
    default_data_dir). Otherwise the usual settings folder."""
    shared = default_data_dir() / "config.toml"
    if shared.is_file():
        return shared
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "inferni-token-saver" / "config.toml"


def default_data_dir() -> Path:
    r"""Handoff notes and savings stats. In %USERPROFILE%\.inferni-token-saver rather than AppData, because
    Store-installed AI apps (Claude Desktop among them) redirect their children's AppData writes into a
    private copy that other AI apps can't see."""
    if os.environ.get(ENV_DATA_DIR):
        return Path(os.environ[ENV_DATA_DIR]).expanduser()
    return Path.home() / ".inferni-token-saver"


def _path(value: object, base: Path) -> Path:
    p = Path(os.path.expandvars(str(value))).expanduser()
    return p if p.is_absolute() else (base / p).resolve()


def load_config(path: Path | None = None, *, roots: list[str] | None = None, model: str | None = None) -> Config:
    explicit = path is not None or bool(os.environ.get(ENV_CONFIG))
    path = Path(path or os.environ.get(ENV_CONFIG) or default_config_path()).expanduser()
    data: dict = {}
    if path.is_file():
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError) as e:
            raise ConfigError(f"Can't read {path}: {e}") from e
    elif explicit:
        raise ConfigError(f"Config file not found: {path}")
    unknown = set(data) - KNOWN
    if unknown:
        raise ConfigError(f"{path}: unknown setting(s): {', '.join(sorted(unknown))}")

    cfg = Config(source=path if path.is_file() else None)
    base = path.parent
    raw_roots = roots or (os.environ[ENV_ROOTS].split(os.pathsep) if os.environ.get(ENV_ROOTS) else None) \
        or data.get("roots")
    if raw_roots is not None:
        if isinstance(raw_roots, str):
            raw_roots = [raw_roots]
        if not isinstance(raw_roots, list) or not all(isinstance(r, str) and r for r in raw_roots):
            raise ConfigError('roots must be a list of folders, for example roots = ["C:/Users/me/projects"]')
        cfg.roots = [_path(r, base) for r in raw_roots]
    if "manuals" in data:
        if not isinstance(data["manuals"], list) or not all(isinstance(m, str) for m in data["manuals"]):
            raise ConfigError('manuals must be a list, like manuals = ["pytest = pytest-dev/pytest main doc/en"]')
        cfg.manuals = data["manuals"]
    if "notes_files" in data:
        if not isinstance(data["notes_files"], list) or not all(isinstance(n, str) and n.strip()
                                                                for n in data["notes_files"]):
            raise ConfigError('notes_files must be a list of files, like notes_files = ["C:/Users/me/map.md"]')
        cfg.notes_files = [_path(n, base) for n in data["notes_files"]]
    if "ai_map" in data:
        if not isinstance(data["ai_map"], str):
            raise ConfigError('ai_map must be a file, like ai_map = "C:/Users/me/map.md"')
        cfg.ai_map = _path(data["ai_map"], base) if data["ai_map"].strip() else None
    for key in ("fast_model", "embed_model", "vision_model", "code_model", "ai_page", "owner_name", "web_search",
                "status_url", "picture_games"):
        if key in data:
            if not isinstance(data[key], str):
                raise ConfigError(f"{key} must be text")
            setattr(cfg, key, data[key].strip())
    for key in ("model", "ollama_url", "lmstudio_url"):
        if key in data:
            if not isinstance(data[key], str) or not data[key].strip():
                raise ConfigError(f"{key} must be text")
            setattr(cfg, key, data[key].strip().rstrip("/"))
    cfg.model = (model or os.environ.get(ENV_MODEL) or cfg.model).strip()
    if "context_tokens" in data:
        ct = data["context_tokens"]
        if not isinstance(ct, int) or not 2048 <= ct <= 1_048_576:
            raise ConfigError("context_tokens must be a whole number between 2048 and 1048576")
        cfg.context_tokens = ct
    if "allow_private_urls" in data:
        if not isinstance(data["allow_private_urls"], bool):
            raise ConfigError("allow_private_urls must be true or false")
        cfg.allow_private_urls = data["allow_private_urls"]
    limits = {"return_whole_below": (int, 0, 1_000_000), "max_result_tokens": (int, 100, 100_000),
              "max_share": (float, 0.01, 1.0), "handoff_after_calls": (int, 1, 10_000),
              "handoff_after_tokens": (int, 1000, 10_000_000),
              "context_window": (int, 10_000, 10_000_000), "new_chat_at_percent": (int, 1, 100),
              "new_chat_after_tokens": (int, 0, 10_000_000_000),
              "read_guard_lines": (int, 20, 1_000_000), "page_text_max_chars": (int, 500, 10_000_000),
              "squash_max_chars": (int, 1000, 1_000_000), "smart_squash_seconds": (int, 1, 60),
              "cache_days": (int, 0, 365), "scan_max_pages": (int, 0, 500),
              "screenshot_seconds": (int, 3, 120), "screenshot_width": (int, 0, 4000)}
    for key, (kind, lo, hi) in limits.items():
        if key in data:
            v = data[key]
            wrong_type = isinstance(v, bool) or not isinstance(v, kind if kind is int else (int, float))
            if wrong_type or not lo <= v <= hi:
                raise ConfigError(f"{key} must be a number between {lo} and {hi}")
            setattr(cfg, key, kind(v))
    for key in ("check_answers", "auto_handoff", "read_guard", "approx_context_reminder", "squash", "terse",
                "auto_handoff_hooks", "smart_squash", "llm_handoff", "llm_outline", "clean_web", "render_js",
                "doc_guard", "describe_screenshots", "unsaved_check"):
        if key in data:
            if not isinstance(data[key], bool):
                raise ConfigError(f"{key} must be true or false")
            setattr(cfg, key, data[key])
    if "workspace" in data:
        if not isinstance(data["workspace"], str) or not data["workspace"].strip():
            raise ConfigError("workspace must be a folder path")
        cfg.workspace = _path(data["workspace"], base)
        # A workspace inside an allowed folder may really live elsewhere (a junction to another drive): paths are
        # checked after resolving, so its real location has to be allowed too.
        real = cfg.workspace.resolve()
        if any(r == cfg.workspace or r in cfg.workspace.parents for r in cfg.roots) and real not in cfg.roots:
            cfg.roots = [*cfg.roots, real]
    if "data_dir" in data:
        cfg.data_dir = _path(data["data_dir"], base)
    return cfg


def log(message: str) -> None:
    """Diagnostics go to stderr: stdout belongs to the MCP protocol."""
    print(f"inferni-token-saver: {message}", file=sys.stderr, flush=True)
