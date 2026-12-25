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

# Output squasher for Claude Code (PostToolUse hook): tidies noisy command and browser output, and parks
# anything still over squash_max_chars in a file (Claude gets the start, end, error lines and the path).
# squash = true
# squash_max_chars = 6000

# Local model in the hooks (each falls back if the model is slow or off): a gist on top of cut output,
# a section map for big files with no code outline, and the automatic handoff's summary.
# smart_squash = true
# smart_squash_seconds = 6
# llm_outline = true
# llm_handoff = true
# A smaller model for those quick jobs (empty = the main model), e.g. "gemma3:1b".
# fast_model = ""
# Embedding model for find_code (ollama pull embeddinggemma-2), and how long answers are cached.
# embed_model = "embeddinggemma-2"
# Extra library manuals for --manuals: name = owner/repo branch folder
# manuals = ["pytest = pytest-dev/pytest main doc/en"]
# cache_days = 7

# SessionStart hook: short-answer rules, and a warning when CLAUDE.md or MEMORY.md grow big.
# terse = true

# PreCompact and SessionEnd hooks: automatic handoff from the transcript, and the chat's real token use.
# auto_handoff_hooks = true

# Stop hook: ask Claude once to save project changes that never reached the notes. notes_files: your own notes files
# that count as saved too.
# unsaved_check = true
# notes_files = ["C:/Users/me/map.md"]
"""


def format_savings(r: dict, real: dict | None = None, after: dict | None = None) -> str:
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
    if real:
        lines += ["", f"  Real chats, last 7 days: {real['chats']} chats, {real['tokens_processed']:,} tokens "
                      f"processed, {real['output']:,} written"]
        lines += [f"    {name:<32}{t:>12,}" for name, t in real["tool_results_by_tool"].items()]
    if after:
        lines += ["", f"  After ask_ai, last {after['days']} days: {after['questions']} questions, "
                      f"{after['then_read_by_hand']} still needed reading by hand "
                      f"({after['lines_per_question']} lines per question)"]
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
    ap.add_argument("--post-tool", action="store_true",
                    help="Claude Code PostToolUse hook (Bash|PowerShell|browser text): shrink noisy output")
    ap.add_argument("--compact-hook", action="store_true",
                    help="Claude Code PreCompact hook: save an automatic handoff before the chat is summarized")
    ap.add_argument("--end-hook", action="store_true",
                    help="Claude Code SessionEnd hook: save an automatic handoff and log the chat's real usage")
    ap.add_argument("--stop-hook", action="store_true",
                    help="Claude Code Stop hook: ask Claude once to save changes that never reached the notes")
    ap.add_argument("--limit-hook", action="store_true",
                    help="Claude Code StopFailure hook (rate_limit): save a handoff and say the local AI can carry on")
    ap.add_argument("--ask", metavar="QUESTION", help="ask Inferni AI about your projects, then exit")
    ap.add_argument("--chat", action="store_true", help="run Inferni AI's chat for a web page (port 8783)")
    ap.add_argument("--listen", default="127.0.0.1", help="--chat: address to listen on (default: this PC only)")
    ap.add_argument("--allow", action="append", default=[],
                    help="--chat: address of a computer that may ask (repeatable)")
    ap.add_argument("--index", action="store_true",
                    help="bring the search database (projects, handoffs, notes) up to date, then exit")
    ap.add_argument("--scan-projects", action="store_true",
                    help="rescan the workspace and rewrite PROJECTS.md, then exit")
    ap.add_argument("--manuals", nargs="*", metavar="NAME",
                    help="fetch or refresh the library manuals for find_docs from GitHub (all, or just these) and stop")
    ap.add_argument("--repo-check", action="store_true",
                    help="list uncommitted and unpushed work, merged branches and outdated README lines, then exit")
    ap.add_argument("--missing-repos", action="store_true",
                    help="list your GitHub repos that have no folder in the workspace (needs gh), then exit")
    ap.add_argument("--usage", nargs="?", const="latest", metavar="TRANSCRIPT",
                    help="show where a Claude Code chat's tokens went (default: the latest chat), then exit")
    ap.add_argument("--cost", action="store_true",
                    help="show what your Claude Code chats really cost: last 7 days and the 7 before, then exit")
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
        hook = (args.context_hook or args.read_guard or args.project_hook or args.session_hook or args.post_tool
                or args.compact_hook or args.end_hook or args.limit_hook or args.stop_hook)
        return 0 if hook else 2

    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")   # hooks get UTF-8; Windows would read cp1252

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
                from .guard import make_mapper, read_guard
                mapper = None
                if cfg.llm_outline:
                    from .cache import AnswerCache
                    from .model import fast_model
                    mapper = make_mapper(fast_model(cfg), AnswerCache(cfg.data_dir / "cache", cfg.cache_days),
                                         cfg.smart_squash_seconds)
                out = read_guard(json.load(sys.stdin), cfg.data_dir / "guard", cfg.read_guard_lines,
                                 cfg.page_text_max_chars, mapper=mapper, doc_guard=cfg.doc_guard)
                if out:
                    print(json.dumps(out))
        except Exception as e:  # noqa: BLE001
            log(f"read guard: {e}")
        return 0

    if args.post_tool:
        # Never in the way: any problem leaves the tool's output as it was.
        try:
            if cfg.squash:
                from .notes import Savings
                from .squash import make_gist, post_tool
                data = json.load(sys.stdin)
                if cfg.describe_screenshots:
                    from .model import vision_model
                    from .squash import describe_screenshots, make_describer
                    shot, saved = describe_screenshots(data, make_describer(vision_model(cfg),
                                                                            cfg.screenshot_seconds))
                    if shot:
                        print(json.dumps(shot))
                        Savings(cfg.data_dir / "savings.json").record("screenshot_describe", saved, 0)
                        return 0
                from .screens import shrink_screens, trim_tabs
                trimmed, tab_tokens = trim_tabs(data, cfg.data_dir)
                if trimmed:
                    data["tool_response"] = trimmed
                    Savings(cfg.data_dir / "savings.json").record("tab_lists", tab_tokens, 0)
                shot, before, after = shrink_screens(data, cfg.data_dir, cfg.screenshot_width)
                if shot:
                    print(json.dumps(shot))
                    Savings(cfg.data_dir / "savings.json").record("screenshots", before, after)
                    return 0
                gist = None
                if cfg.smart_squash:
                    from .model import fast_model
                    gist = make_gist(fast_model(cfg), cfg.smart_squash_seconds)
                out, before, after = post_tool(data, cfg.data_dir, cfg.squash_max_chars, gist=gist)
                if out:
                    print(json.dumps(out))
                    Savings(cfg.data_dir / "savings.json").record("output_squash", before // 4, after // 4)
                elif trimmed:
                    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse",
                                                             "updatedToolOutput": trimmed}}))
        except Exception as e:  # noqa: BLE001
            log(f"post-tool hook: {e}")
        return 0

    if args.compact_hook or args.end_hook:
        try:
            if cfg.auto_handoff_hooks:
                from .lifecycle import auto_handoff, log_usage, make_writer
                data = json.load(sys.stdin)
                if args.compact_hook:
                    from .screens import forget
                    forget(cfg.data_dir, data)
                writer = None
                if cfg.llm_handoff:
                    from .model import fast_model
                    writer = make_writer(fast_model(cfg), 15)
                auto_handoff(data, cfg.data_dir / "handoffs", "before the chat was summarized" if args.compact_hook
                             else f"chat ended: {data.get('reason') or 'exit'}", writer=writer)
                if args.end_hook:
                    log_usage(data, cfg.data_dir)
        except Exception as e:  # noqa: BLE001
            log(f"{'compact' if args.compact_hook else 'end'} hook: {e}")
        return 0

    if args.stop_hook:
        # Never in the way: any problem lets Claude stop as usual.
        try:
            if cfg.unsaved_check:
                from .unsaved import unsaved_check
                out = unsaved_check(json.load(sys.stdin), cfg.workspace, cfg.notes_files, cfg.data_dir / "unsaved")
                if out:
                    print(json.dumps(out))
        except Exception as e:  # noqa: BLE001
            log(f"stop hook: {e}")
        return 0

    if args.limit_hook:
        try:
            from .lifecycle import limit_reached
            limit_reached(json.load(sys.stdin), cfg)
        except Exception as e:  # noqa: BLE001
            log(f"limit hook: {e}")
        return 0

    if args.ask or args.chat:
        from .assistant import Assistant
        from .model import LocalModel, ModelError
        assistant = Assistant(cfg, LocalModel(cfg))
        if args.chat:
            from .chatserver import PORT, make_server_when_ready
            server = make_server_when_ready(assistant, args.listen, PORT, args.allow)
            log(f"Inferni AI chat: http://{args.listen}:{PORT}")
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            return 0
        try:
            for part in assistant.answer([{"role": "user", "content": args.ask}], online=True):
                if part.get("text"):
                    print(part["text"], end="", flush=True)
                if part.get("sources"):
                    print("\n\nFrom: " + "; ".join(part["sources"]), end="")
        except ModelError as e:
            log(str(e))
            return 1
        print()
        return 0

    if args.project_hook:
        # Hooks never block: any problem means nothing is recorded.
        try:
            from .registry import Registry, touched_path
            if cfg.workspace:
                path = touched_path(json.load(sys.stdin))
                if path:
                    Registry(cfg.workspace).touch(path)
        except Exception as e:  # noqa: BLE001
            log(f"project hook: {e}")
        return 0

    if args.session_hook:
        # Each part on its own: a problem in one still lets the others through.
        notes: list[str] = []
        try:
            data = json.load(sys.stdin)
        except Exception:  # noqa: BLE001
            data = {}
        try:
            from .lifecycle import start_notes
            notes += start_notes(data, cfg.terse, ai_map=cfg.ai_map)
        except Exception as e:  # noqa: BLE001
            log(f"session hook: {e}")
        try:
            from .registry import Registry, session_context
            if cfg.workspace:
                ctx = session_context(Registry(cfg.workspace))
                if ctx:
                    notes.append(ctx["hookSpecificOutput"]["additionalContext"])
        except Exception as e:  # noqa: BLE001
            log(f"project hook: {e}")
        if notes:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart",
                                                     "additionalContext": "\n\n".join(notes)}}))
        return 0

    if args.index:
        from .files import Files
        from .knowledge import all_sources
        from .model import LocalModel
        from .semantic import CodeIndex
        cfg = load_config(args.config)
        sources = all_sources(cfg.workspace, cfg.data_dir, Path.home() / ".claude")
        print(CodeIndex(Files(cfg.roots), LocalModel(cfg), cfg.embed_model, cfg.data_dir).fill(sources, print))
        return 0
    if args.manuals is not None:
        import subprocess

        from . import manuals
        from .files import Files
        from .model import LocalModel
        from .semantic import CodeIndex
        cfg = load_config(args.config)
        failed = 0
        try:
            todo = [m for m in manuals.wanted(cfg.manuals) if not args.manuals or m.name in args.manuals]
        except ValueError as e:
            print(e)
            return 1
        for m in todo:
            try:
                manuals.fetch(m, cfg.data_dir / "manuals")
                print(f"{m.name}: fetched ({m.repo} {m.ref})", flush=True)
            except (OSError, subprocess.SubprocessError) as e:
                failed += 1
                print(f"{m.name}: not fetched, an older copy stays: {e}", flush=True)
        index = CodeIndex(Files(cfg.roots), LocalModel(cfg), cfg.embed_model, cfg.data_dir)
        print(index.fill(manuals.sources(cfg.data_dir), print))
        return 1 if failed or not todo else 0
    if args.repo_check or args.missing_repos:
        from .repocheck import RepoCheckError, missing_repos, report
        if not cfg.workspace:
            print("Set workspace = \"C:/path/to/projects\" in the config first.")
            return 1
        if args.repo_check:
            print(report(cfg.workspace))
        if args.missing_repos:
            try:
                missing = missing_repos(cfg.workspace)
            except RepoCheckError as e:
                print(e)
                return 1
            print("On GitHub, but no folder here:\n  " + "\n  ".join(missing) if missing
                  else "Every GitHub repo of yours has a folder here.")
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

    if args.cost:
        from .cost import cost_report, format_cost
        report = cost_report()
        print(format_cost(report) if report else "No Claude Code chats found.")
        return 0

    if args.savings:
        from .lifecycle import USAGE_LOG, usage_report
        from .notes import Savings
        from .usage import after_ask_report
        print(format_savings(Savings(cfg.data_dir / "savings.json").report(), usage_report(cfg.data_dir / USAGE_LOG),
                             after_ask_report(cfg.data_dir)))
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
