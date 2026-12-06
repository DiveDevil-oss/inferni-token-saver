"""Command line: ``inferni-token-saver`` runs the server; ``--check`` shows what it found."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .config import ConfigError, default_config_path, load_config, log

EXAMPLE_CONFIG = """\
# Inferni Token Saver settings. Everything is optional.

# Folders the AI may search and read. Default: your home folder.
# roots = ["C:/Users/you/projects", "D:/logs"]

# Local model for summaries: "auto" picks Ollama, then LM Studio, and the first chat model found.
# model = "gemma4:12b"
# ollama_url = "http://127.0.0.1:11434"
# lmstudio_url = "http://127.0.0.1:1234"

# How much text the local model reads at once, in tokens. More needs more graphics memory.
# 32768 suits a 12-16 GB card with a 12B model; use 8192-16384 on 8 GB cards.
# context_tokens = 32768

# The cost/saving limit. Texts under return_whole_below tokens come back whole (exact; a summary isn't worth
# the risk). Bigger ones come back as a checked answer plus the real lines behind it, costing at most
# max_share of reading the whole text and never more than max_result_tokens.
# return_whole_below = 1500
# max_share = 0.15
# max_result_tokens = 1500

# Check the local model's answers against the text before Claude sees them. Costs a few seconds, not tokens.
# check_answers = true

# Automatic handoffs: Claude keeps one up-to-date handoff note per piece of work, and is reminded after this
# many tool calls or tokens of results since the last one.
# auto_handoff = true
# handoff_after_calls = 25
# handoff_after_tokens = 30000

# New-chat reminder for Claude Code (see README, "New-chat reminder"): Claude suggests a fresh chat only once
# the context is this full. Set context_window to your model's context size (1000000 for 1M-context models).
# context_window = 200000
# new_chat_at_percent = 85
# Also suggest a fresh chat each time the chat has processed this many tokens in total (0 = off). Long chats
# cost the most because every reply re-reads everything, even when the context is far from full.
# new_chat_after_tokens = 10000000

# Claude Desktop has no hooks, so the server estimates how full the chat is from its own tool results and
# reminds Claude at new_chat_at_percent. Rough, and skipped in Claude Code (the hook knows the real figure).
# approx_context_reminder = true

# Let summarize_url fetch addresses on your own network (routers, local servers). Off by default.
# allow_private_urls = false

# Read guard for Claude Code (see README, "Read guard"): turns down reading a file over read_guard_lines lines
# whole, re-reading a file that hasn't changed, and page text over page_text_max_chars. Repeating a call gets it.
# read_guard = true
# read_guard_lines = 200
# page_text_max_chars = 8000
"""


def format_savings(r: dict) -> str:
    """The savings report as a few readable lines for a terminal."""
    if not r["all_time"]["uses"]:
        return r["headline"]
    lines = ["Inferni Token Saver: estimated tokens kept out of your AI chats", "",
             f"  Today          {r['today']['saved']:>12,}   ({r['today']['uses']} uses)",
             f"  Last 7 days    {r['last_7_days']['saved']:>12,}   ({r['last_7_days']['uses']} uses)",
             f"  All time       {r['all_time']['saved']:>12,}   ({r['all_time']['uses']} uses since {r['since']}, "
             f"{r['all_time']['percent_saved']}% less than reading in full)", "", "  By tool:"]
    lines += [f"    {name:<20}{t['saved']:>12,}   ({t['uses']} uses)" for name, t in r["by_tool"].items()]
    if r["by_day"]:
        peak = max(r["by_day"].values()) or 1
        lines += ["", "  Last 14 days:"]
        lines += [f"    {day}  {'#' * max(1, round(28 * v / peak)) if v else '':<28} {v:,}"
                  for day, v in r["by_day"].items()]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="inferni-token-saver",
                                 description="MCP server that keeps big files and pages out of Claude's chats.")
    ap.add_argument("--config", type=Path, help=f"config file (default: {default_config_path()})")
    ap.add_argument("--root", action="append", help="folder the AI may read (repeatable; overrides the config)")
    ap.add_argument("--model", help="local model to use, e.g. gemma4:12b (overrides the config)")
    ap.add_argument("--check", action="store_true", help="print the settings and local model status, then exit")
    ap.add_argument("--init", action="store_true", help="create an example config file, then exit")
    ap.add_argument("--savings", action="store_true", help="show how many tokens have been saved, then exit")
    ap.add_argument("--context-hook", action="store_true",
                    help="Claude Code UserPromptSubmit hook: remind Claude when the chat's context is nearly full")
    ap.add_argument("--read-guard", action="store_true",
                    help="Claude Code PreToolUse hook: turn down reading big files or pages whole")
    ap.add_argument("--project-hook", action="store_true",
                    help="Claude Code PostToolUse hook (Edit|Write): record the edit in PROJECTS.md")
    ap.add_argument("--session-hook", action="store_true",
                    help="Claude Code SessionStart hook: give Claude the project memory at the start of a chat")
    ap.add_argument("--scan-projects", action="store_true", help="rescan the workspace and rewrite PROJECTS.md, then exit")
    ap.add_argument("--usage", nargs="?", const="latest", metavar="TRANSCRIPT",
                    help="show where a Claude Code chat's tokens went (default: the latest chat), then exit")
    ap.add_argument("--version", action="version", version=f"inferni-token-saver {__version__}")
    args = ap.parse_args(argv)

    if args.init:
        path = args.config or default_config_path()
        if path.exists():
            print(f"Config already exists: {path}")
            return 1
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(EXAMPLE_CONFIG, encoding="utf-8")
        print(f"Created {path}")
        return 0

    try:
        cfg = load_config(args.config, roots=args.root, model=args.model)
    except ConfigError as e:
        log(str(e))
        # Exit code 2 from a hook would block the user's message or the tool call
        return 0 if (args.context_hook or args.read_guard or args.project_hook or args.session_hook) else 2

    if args.context_hook:
        # A hook must never block the user's message: any problem means no reminder.
        try:
            from .context import context_reminder
            out = context_reminder(json.load(sys.stdin), cfg.context_window, cfg.new_chat_at_percent,
                                   cfg.new_chat_after_tokens, cfg.data_dir / "context")
            if out:
                print(json.dumps(out))
        except Exception as e:  # noqa: BLE001
            log(f"context hook: {e}")
        return 0

    if args.read_guard:
        # Like the context hook: a problem in the guard lets the tool call through.
        try:
            if cfg.read_guard:
                from .guard import read_guard
                out = read_guard(json.load(sys.stdin), cfg.data_dir / "guard", cfg.read_guard_lines,
                                 cfg.page_text_max_chars)
                if out:
                    print(json.dumps(out))
        except Exception as e:  # noqa: BLE001
            log(f"read guard: {e}")
        return 0

    if args.project_hook or args.session_hook:
        # Hooks never block: any problem means nothing is recorded or added.
        try:
            from .registry import Registry, session_context, touched_path
            if cfg.workspace:
                reg = Registry(cfg.workspace)
                if args.project_hook:
                    path = touched_path(json.load(sys.stdin))
                    if path:
                        reg.touch(path)
                else:
                    print(json.dumps(session_context(reg)))
        except Exception as e:  # noqa: BLE001
            log(f"project hook: {e}")
        return 0

    if args.scan_projects:
        from .registry import Registry
        if not cfg.workspace:
            print("Set workspace = \"C:/path/to/projects\" in the config first.")
            return 1
        print(Registry(cfg.workspace).scan() and f"Wrote {cfg.workspace / 'PROJECTS.md'}")
        return 0

    if args.usage:
        from .usage import format_usage, latest_transcript, session_usage
        path = latest_transcript() if args.usage == "latest" else Path(args.usage)
        if not path or not path.is_file():
            print("No Claude Code chat transcript found.")
            return 1
        print(format_usage(session_usage(path, cfg.data_dir / "guard")))
        return 0

    if args.savings:
        from .notes import Savings
        print(format_savings(Savings(cfg.data_dir / "savings.json").report()))
        return 0

    if args.check:
        from .model import LocalModel, ModelError
        report: dict[str, object] = {
            "version": __version__,
            "config_file": str(cfg.source) if cfg.source else f"none (looked for {default_config_path()})",
            "roots": [str(r) for r in cfg.roots],
            "data_dir": str(cfg.data_dir),
            "context_tokens": cfg.context_tokens,
        }
        try:
            b = LocalModel(cfg).backend()
            report["local_model"] = {"ready": True, "using": b.label, "available": b.models}
        except ModelError as e:
            report["local_model"] = {"ready": False, "problem": str(e)}
        print(json.dumps(report, indent=2))
        return 0

    import logging

    from .server import build_server
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    log(f"{__version__} starting (reading under: {', '.join(str(r) for r in cfg.roots)})")
    build_server(cfg).run("stdio")
    return 0


if __name__ == "__main__":
    sys.exit(main())
