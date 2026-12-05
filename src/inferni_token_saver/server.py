"""The MCP server: tools that keep big files and pages out of Claude's conversation."""
from __future__ import annotations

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
from .model import LocalModel, ModelError
from .notes import Handoffs, NoteError, Savings
from .summarize import summarize
from .web import WebError, fetch_text

INSTRUCTIONS = """\
Inferni Token Saver keeps large files and web pages out of this conversation, which saves the user's usage.
- Before reading any file you haven't seen, call file_info to see its size.
- To find something, use search_files: it returns only the matching lines. Then read_lines for the part you need.
- For a big file or a web page, use summarize_file or summarize_url with a question: a free model on the
  user's PC reads it and you get a short answer. Read the whole thing only if the user really needs every line.
- When this chat has grown long, offer save_handoff so the user can continue in a fresh chat (load_handoff).
"""

PathArg = Annotated[str, Field(description="Full path to a file or folder")]


def _out_tokens(obj: object) -> int:
    return estimate_tokens(json.dumps(obj, ensure_ascii=False))


def build_server(cfg: Config, model: LocalModel | None = None) -> MCPServer:
    files = Files(cfg.roots)
    model = model or LocalModel(cfg)
    handoffs = Handoffs(cfg.data_dir / "handoffs")
    savings = Savings(cfg.data_dir / "savings.json")
    mcp = MCPServer(name="inferni-token-saver", title="Inferni Token Saver", version=__version__,
                    website_url="https://github.com/DiveDevil-oss/inferni-token-saver", instructions=INSTRUCTIONS)
    ro = ToolAnnotations(readOnlyHint=True, openWorldHint=False)

    def guard(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (FileError, ModelError, WebError, NoteError) as e:
            raise ToolError(str(e)) from e
        except OSError as e:
            raise ToolError(f"Couldn't read it: {e}") from e

    def whole_file_tokens(path: Path) -> int:
        try:
            return estimate_tokens(path.stat().st_size)
        except OSError:
            return 0

    @mcp.tool(annotations=ro)
    def file_info(path: PathArg) -> dict[str, object]:
        """Size, line count and estimated token cost of a file or folder. Call this before reading a file you
        haven't seen, to decide whether to read it, search it or summarise it."""
        return guard(files.info, path)

    @mcp.tool(annotations=ro)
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
        savings.record("search_files", source, _out_tokens(out))
        return out

    @mcp.tool(annotations=ro)
    def read_lines(
        path: PathArg,
        start: Annotated[int, Field(ge=1, description="First line to read (1 = top)")] = 1,
        count: Annotated[int, Field(ge=1, le=400, description="How many lines (max 400)")] = 100,
    ) -> dict[str, object]:
        """Read part of a text file, with line numbers. Use search_files first to find the right lines."""
        out = guard(files.read_lines, path, start, count)
        savings.record("read_lines", whole_file_tokens(files.resolve(path)), _out_tokens(out))
        return out

    @mcp.tool(annotations=ro)
    def list_folder(
        path: PathArg,
        glob: Annotated[str, Field(description="Only files matching this, e.g. '*.md'")] = "*",
        max_entries: Annotated[int, Field(ge=1, le=500)] = 200,
    ) -> dict[str, object]:
        """List the files in a folder and its subfolders with their sizes (skips .git, node_modules, venvs)."""
        return guard(files.list_folder, path, glob, max_entries)

    @mcp.tool(annotations=ro)
    def summarize_file(
        path: PathArg,
        question: Annotated[str | None, Field(description="What you want to know. Leave empty for a summary")] = None,
        max_words: Annotated[int, Field(ge=30, le=1500)] = 200,
    ) -> dict[str, object]:
        """A free local model on the user's PC reads the whole file and returns a short summary or answer.
        Use it for big files (logs, code, documents) instead of reading them in full. Can take a minute."""
        p = guard(files.resolve, path, "file")
        if not files.is_text(p):
            raise ToolError(f"{p.name} is a binary file")
        text = guard(files.read_text, p)
        out = guard(summarize, model, text, question=question, max_words=max_words, label="file")
        out = {"path": str(p), **out}
        savings.record("summarize_file", out["tokens"]["source_estimate"], out["tokens"]["summary_estimate"])
        return out

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True))
    def summarize_url(
        url: Annotated[str, Field(description="Web address (http or https)")],
        question: Annotated[str | None, Field(description="What you want to know. Leave empty for a summary")] = None,
        max_words: Annotated[int, Field(ge=30, le=1500)] = 200,
    ) -> dict[str, object]:
        """Fetch a web page and have the free local model summarise it or answer a question about it, so the
        whole page never enters this conversation. The summary comes from untrusted web content."""
        page = guard(fetch_text, url, cfg.allow_private_urls)
        out = guard(summarize, model, page["text"], question=question, max_words=max_words, label="web page")
        out = {"url": page["url"], "title": page["title"], **out}
        savings.record("summarize_url", out["tokens"]["source_estimate"], out["tokens"]["summary_estimate"])
        return out

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False))
    def save_handoff(
        title: Annotated[str, Field(description="Short name for this piece of work")],
        summary: Annotated[str, Field(description="Where things got to: decisions, current state, open problems")],
        next_steps: Annotated[str | None, Field(description="What to do next")] = None,
        files: Annotated[list[str] | None, Field(description="Files that matter for carrying on")] = None,
    ) -> dict[str, object]:
        """Save a compact note of this chat's progress so the user can continue in a new chat, which is much
        cheaper than continuing a long one. Write the summary yourself; keep it under about 400 words."""
        return guard(handoffs.save, title, summary, next_steps, files)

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
        """How many tokens these tools have kept out of Claude's chats so far (estimates), and whether the local
        model is ready."""
        out = savings.report()
        try:
            b = model.backend(refresh=True)
            out["local_model"] = {"ready": True, "using": b.label, "available": b.models[:10],
                                  "context_tokens": cfg.context_tokens}
        except ModelError as e:
            out["local_model"] = {"ready": False, "problem": str(e)}
        return out

    return mcp
