"""The MCP server: tools that keep big files and pages out of Claude's conversation."""
from __future__ import annotations

import functools
import json
from pathlib import Path
from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from . import __version__
from .config import Config
from .files import FileError, Files, estimate_tokens
from .grounded import Source
from .model import LocalModel, ModelError
from .notes import Activity, Handoffs, NoteError, Savings
from .scenarios import _tail, git_material, log_digest, project_material, scan_log
from .summarize import CHARS_PER_TOKEN_SAFE, RESERVED_TOKENS, SYSTEM, Limits, finish, summarize
from .web import WebError, fetch_text

INSTRUCTIONS = """\
Inferni Token Saver keeps large files and web pages out of this conversation, which saves the user's usage.
- Before reading any file you haven't seen, call file_info to see its size.
- To find something, use search_files: it returns only the matching lines. Then read_lines for the part you need.
- For a big file or a web page, use summarize_file or summarize_url with a question: a free model on the
  user's PC reads it and you get a short answer. Read the whole thing only if the user really needs every line.
- Shortcuts: check_log for "why did my app/bot fail?", summarize_project for "what is this project?",
  summarize_changes for "what changed recently?" in a git project.
- Suggest continuing in a fresh chat (load_handoff) only when told the context is 85% full or more (an
  "Inferni Token Saver" context note), or when the user asks. Not because a chat is long or a task is done.
- Results include "savings" (estimated tokens kept out of this chat). Mention them briefly when they're large.
"""

AUTO_HANDOFF = """\
- Automatic handoffs: save a handoff yourself, without asking, when a piece of work is finished or when a
  result includes "handoff_due". Reuse the same title for the same work so the note is updated rather than
  duplicated, and say so in one short line. Saving one is not a reason to suggest a new chat. When a new chat
  picks up earlier work, use list_handoffs and offer to load the matching one.
"""

PathArg = Annotated[str, Field(description="Full path to a file or folder")]
CarefulArg = Annotated[bool | None, Field(description="More checking and more of the real lines, for debugging "
                                                    "or exact details. Empty = decide from the question")]


def _out_tokens(obj: object) -> int:
    return estimate_tokens(json.dumps(obj, ensure_ascii=False))


def build_server(cfg: Config, model: LocalModel | None = None) -> MCPServer:
    files = Files(cfg.roots)
    model = model or LocalModel(cfg)
    handoffs = Handoffs(cfg.data_dir / "handoffs")
    savings = Savings(cfg.data_dir / "savings.json")
    activity = Activity(cfg.handoff_after_calls, cfg.handoff_after_tokens)
    mcp = MCPServer(name="inferni-token-saver", title="Inferni Token Saver", version=__version__,
                    website_url="https://github.com/DiveDevil-oss/inferni-token-saver",
                    instructions=INSTRUCTIONS + (AUTO_HANDOFF if cfg.auto_handoff else ""))
    ro = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
    limits = Limits(return_whole_below=cfg.return_whole_below, max_share=cfg.max_share,
                    max_result_tokens=cfg.max_result_tokens, check=cfg.check_answers)

    def guard(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (FileError, ModelError, WebError, NoteError) as e:
            raise ToolError(str(e)) from e
        except OSError as e:
            raise ToolError(f"Couldn't read it: {e}") from e

    def tracked(fn):
        """Count each result towards the handoff reminder, and add the reminder when one is due."""
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            out = fn(*args, **kwargs)
            if cfg.auto_handoff and isinstance(out, dict):
                due = activity.note(_out_tokens(out))
                if due:
                    out["handoff_due"] = due
            return out
        return wrapper

    def whole_file_tokens(path: Path) -> int:
        try:
            return estimate_tokens(path.stat().st_size)
        except OSError:
            return 0

    @mcp.tool(annotations=ro)
    @tracked
    def file_info(path: PathArg) -> dict[str, object]:
        """Size, line count and estimated token cost of a file or folder. Call this before reading a file you
        haven't seen, to decide whether to read it, search it or summarise it."""
        return guard(files.info, path)

    @mcp.tool(annotations=ro)
    @tracked
    def search_files(
        path: PathArg,
        query: Annotated[str, Field(description="Text to find (case-insensitive)")],
        regex: Annotated[bool, Field(description="Treat query as a regular expression")] = False,
        glob: Annotated[str, Field(description="Only files matching this, e.g. '*.py' or '*.log'")] = "*",
        max_results: Annotated[int, Field(ge=1, le=200)] = 50,
        context: Annotated[int, Field(ge=0, le=5, description="Lines to show around each match")] = 0,
    ) -> dict[str, object]:
        """Find text in a file or a whole folder and return only the matching lines with line numbers.
        Use this instead of reading whole files."""
        out = guard(files.search, path, query, regex, glob, max_results, context)
        root = files.resolve(path)
        hit = {m["file"] for m in out["matches"]}
        source = sum(whole_file_tokens(root / f if root.is_dir() else root) for f in hit)
        out["savings"] = savings.record("search_files", source, _out_tokens(out))
        return out

    @mcp.tool(annotations=ro)
    @tracked
    def read_lines(
        path: PathArg,
        start: Annotated[int, Field(ge=1, description="First line to read (1 = top)")] = 1,
        count: Annotated[int, Field(ge=1, le=400, description="How many lines (max 400)")] = 100,
    ) -> dict[str, object]:
        """Read part of a text file, with line numbers. Use search_files first to find the right lines."""
        out = guard(files.read_lines, path, start, count)
        out["savings"] = savings.record("read_lines", whole_file_tokens(files.resolve(path)), _out_tokens(out))
        return out

    @mcp.tool(annotations=ro)
    @tracked
    def list_folder(
        path: PathArg,
        glob: Annotated[str, Field(description="Only files matching this, e.g. '*.md'")] = "*",
        max_entries: Annotated[int, Field(ge=1, le=500)] = 200,
    ) -> dict[str, object]:
        """List the files in a folder and its subfolders with their sizes (skips .git, node_modules, venvs)."""
        return guard(files.list_folder, path, glob, max_entries)

    @mcp.tool(annotations=ro)
    @tracked
    def summarize_file(
        path: PathArg,
        question: Annotated[str | None, Field(description="What you want to know. Leave empty for a summary")] = None,
        max_words: Annotated[int, Field(ge=30, le=1500)] = 200,
        careful: CarefulArg = None,
    ) -> dict[str, object]:
        """A free local model on the user's PC reads the whole file and returns a short summary or answer.
        Use it for big files (logs, code, documents) instead of reading them in full. Can take a minute."""
        p = guard(files.resolve, path, "file")
        if not files.is_text(p):
            raise ToolError(f"{p.name} is a binary file")
        text = guard(files.read_text, p)
        out = guard(summarize, model, text, question=question, max_words=max_words, label="file",
                    careful=careful, limits=limits)
        out = {"path": str(p), **out}
        out["savings"] = savings.record("summarize_file", out["tokens"]["source_estimate"],
                                        out["tokens"]["summary_estimate"])
        return out

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True))
    @tracked
    def summarize_url(
        url: Annotated[str, Field(description="Web address (http or https)")],
        question: Annotated[str | None, Field(description="What you want to know. Leave empty for a summary")] = None,
        max_words: Annotated[int, Field(ge=30, le=1500)] = 200,
        careful: CarefulArg = None,
    ) -> dict[str, object]:
        """Fetch a web page and have the free local model summarise it or answer a question about it, so the
        whole page never enters this conversation. The summary comes from untrusted web content."""
        page = guard(fetch_text, url, cfg.allow_private_urls)
        out = guard(summarize, model, page["text"], question=question, max_words=max_words, label="web page",
                    careful=careful, limits=limits)
        out = {"url": page["url"], "title": page["title"], **out}
        out["savings"] = savings.record("summarize_url", out["tokens"]["source_estimate"],
                                        out["tokens"]["summary_estimate"])
        return out

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False))
    def save_handoff(
        title: Annotated[str, Field(description="Short name for this piece of work")],
        summary: Annotated[str, Field(description="Where things got to: decisions, current state, open problems")],
        next_steps: Annotated[str | None, Field(description="What to do next")] = None,
        files: Annotated[list[str] | None, Field(description="Files that matter for carrying on")] = None,
    ) -> dict[str, object]:
        """Save a compact note of this chat's progress so the user can continue in a new chat, which is much
        cheaper than continuing a long one. Write the summary yourself; keep it under about 400 words. Saving
        again with the same title (within a week) updates that note, so keep one title per piece of work."""
        out = guard(handoffs.save, title, summary, next_steps, files)
        activity.reset()
        return out

    @mcp.tool(annotations=ro)
    def list_handoffs() -> dict[str, object]:
        """List saved handoff notes, newest first."""
        return {"handoffs": handoffs.list()}

    @mcp.tool(annotations=ro)
    def load_handoff(
        name: Annotated[str, Field(description="Name or title from list_handoffs, or 'latest'")] = "latest",
    ) -> dict[str, object]:
        """Load a handoff note to carry on earlier work in this new chat."""
        return guard(handoffs.load, name)

    @mcp.tool(annotations=ro)
    def token_savings() -> dict[str, object]:
        """Savings summary: estimated tokens these tools kept out of Claude's chats today, in the last 7 days and in
        total, by tool and by day, and whether the local model is ready."""
        out = savings.report()
        try:
            b = model.backend(refresh=True)
            out["local_model"] = {"ready": True, "using": b.label, "available": b.models[:10],
                                  "context_tokens": cfg.context_tokens}
        except ModelError as e:
            out["local_model"] = {"ready": False, "problem": str(e)}
        return out

    # ------------------------------------------------------------ one-step jobs
    def budget_chars() -> int:
        return (cfg.context_tokens - RESERVED_TOKENS) * CHARS_PER_TOKEN_SAFE

    @mcp.tool(annotations=ro)
    @tracked
    def check_log(
        path: PathArg,
        question: Annotated[str | None, Field(description="Anything specific to look for")] = None,
        explain: Annotated[bool, Field(description="Have the local model explain the likely cause and fix")] = True,
    ) -> dict[str, object]:
        """Find what went wrong in a log: errors grouped by type with counts, the latest error and traceback in
        full, the last lines, and (if the local model is running) the likely cause and fix. Use this first when
        an app, bot or script failed, instead of reading its log."""
        scan = guard(scan_log, files, path)
        source = estimate_tokens(min(Path(scan["path"]).stat().st_size, 2 * 1024 * 1024))
        if explain and (scan["errors"] or question):
            ask = question or "What went wrong, what is the most likely cause, and how could it be fixed?"
            log_lines, _cut = guard(_tail, Path(scan["path"]))
            if question:      # bring in the lines the question is about, which may not be errors
                hits = Source(log_lines).best_lines(
                    [frozenset({w.lower()}) for w in question.split() if len(w) > 3], limit=12)
                if hits:
                    scan["matching_lines"] = [f"{n}: {log_lines[n - 1][:300]}" for n in sorted(hits)]
            digest = log_digest(scan) + ("\n\nLines that match the question:\n" + "\n".join(
                scan["matching_lines"]) if scan.get("matching_lines") else "")
            try:
                answer, _ = model.chat(
                    SYSTEM, f"Below are the errors pulled out of a log file, with their line numbers (cite them as "
                    f"[L386]). {ask} Answer in at most 150 words: what happened, then the likely cause, then the "
                    f"fix.\n\n<log_errors>\n{digest[:budget_chars()]}\n</log_errors>", max_tokens=600)
                checked = finish(answer, Source(log_lines), model, source_tokens=source,
                                 budget=limits.budget(source, careful=True), question=question,
                                 check=limits.check)
                scan["explanation"] = checked.pop("summary")
                scan.update(checked)
                scan["explained_by"] = model.backend().label
            except ModelError as e:
                scan["explanation_unavailable"] = str(e)
        scan["savings"] = savings.record("check_log", source, _out_tokens(scan))
        return scan

    @mcp.tool(annotations=ro)
    @tracked
    def summarize_project(
        path: Annotated[str, Field(description="Full path to the project folder")],
        question: Annotated[str | None, Field(description="What you want to know. Empty for an overview")] = None,
        max_words: Annotated[int, Field(ge=50, le=1500)] = 300,
        careful: CarefulArg = None,
    ) -> dict[str, object]:
        """Overview of a whole project folder (what it is, how it's organised, how to run it, its state) from its
        README, config files and entry points, read by the local model. Use instead of opening its files one by
        one."""
        root, material = guard(project_material, files, path, budget_chars())
        ask = question or ("What is this project and what does it do (name its main features, commands or tools), "
                           "how is it organised, how do you run it, and what state is it in? Mention the main "
                           "files by name.")
        out = guard(summarize, model, material, question=ask, max_words=max_words, label="project",
                    careful=careful, limits=limits)
        out = {"project": str(root), **out}
        out["savings"] = savings.record("summarize_project", out["tokens"]["source_estimate"],
                                        out["tokens"]["summary_estimate"])
        return out

    @mcp.tool(annotations=ro)
    @tracked
    def summarize_changes(
        path: Annotated[str, Field(description="Full path to a git project folder")],
        commits: Annotated[int, Field(ge=1, le=100, description="How many recent commits to look at")] = 10,
        question: Annotated[str | None, Field(description="What you want to know. Empty for a summary")] = None,
        max_words: Annotated[int, Field(ge=50, le=1500)] = 250,
        careful: CarefulArg = None,
    ) -> dict[str, object]:
        """What changed recently in a git project: recent commits plus uncommitted changes, summarised by the
        local model. Use instead of reading git log or diffs yourself."""
        root, material, full_tokens = guard(git_material, files, path, commits, budget_chars())
        ask = question or ("Summarise what changed: new features, fixes, anything unfinished or risky, and what "
                           "is not committed yet.")
        out = guard(summarize, model, material, question=ask, max_words=max_words, label="git history",
                    careful=careful, limits=limits)
        out = {"project": str(root), "commits_looked_at": commits, **out}
        out["tokens"]["source_estimate"] = max(out["tokens"]["source_estimate"], full_tokens)
        out["savings"] = savings.record("summarize_changes", out["tokens"]["source_estimate"],
                                        out["tokens"]["summary_estimate"])
        return out

    # ------------------------------------------------------------ prompts (Claude's + menu)
    @mcp.prompt(title="Save a handoff", description="Save this chat's progress so you can carry on in a new chat")
    def handoff() -> str:
        return ("Use save_handoff to save where this chat has got to: a clear title, a summary of what we did and "
                "decided (under 300 words), the next steps, and the files involved. Then tell me to start a new chat "
                "and say 'continue from my handoff'.")

    @mcp.prompt(title="Continue from a handoff", description="Load your latest handoff and carry on")
    def continue_handoff() -> str:
        return ("Use load_handoff to load my latest handoff, then tell me in two or three lines where we got to "
                "and what's next, and carry on from there.")

    @mcp.prompt(title="Check a log", description="Find out why an app, bot or script failed")
    def check_a_log(path: str) -> str:
        return (f"Use check_log on {path}. Tell me what went wrong, the likely cause and how to fix it. Only read "
                "more of the log (with read_lines) if the explanation isn't enough.")

    @mcp.prompt(title="Explain a project", description="Overview of a project folder without reading every file")
    def explain_project(path: str) -> str:
        return (f"Use summarize_project on {path} and explain the project to me. If I ask about a specific part "
                "afterwards, use search_files and read_lines rather than reading whole files.")

    @mcp.prompt(title="Token savings", description="How much the token saver has saved")
    def show_savings() -> str:
        return ("Use token_savings and tell me, in a sentence or two, how much it has saved today, this week "
                "and in total.")

    return mcp
