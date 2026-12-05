"""The tools as an AI app sees them, through a real MCP client (in memory)."""
import anyio
from mcp.client import Client

from inferni_token_saver.server import build_server


def call(cfg, model, tool, args=None):
    async def run():
        async with Client(build_server(cfg, model)) as c:
            return await c.call_tool(tool, args or {})
    return anyio.run(run)


def data(result):
    assert not result.is_error, result.content[0].text
    sc = result.structured_content
    return sc["result"] if set(sc) == {"result"} else sc


def test_tools_and_annotations(cfg, model):
    async def run():
        async with Client(build_server(cfg, model)) as c:
            return {t.name: t for t in (await c.list_tools()).tools}
    tools = anyio.run(run)
    assert set(tools) == {"file_info", "search_files", "read_lines", "list_folder", "summarize_file",
                          "summarize_url", "save_handoff", "list_handoffs", "load_handoff", "token_savings"}
    assert all(t.annotations.read_only_hint for n, t in tools.items() if n != "save_handoff")
    assert not tools["save_handoff"].annotations.destructive_hint


def test_search_then_read(cfg, model, root):
    (root / "bot.log").write_text("ok\nok\nERROR: lost connection\nok\n" + "filler\n" * 5000)
    hits = data(call(cfg, model, "search_files", {"path": str(root), "query": "error"}))
    assert hits["matches"][0]["line"] == 3
    part = data(call(cfg, model, "read_lines", {"path": str(root / "bot.log"), "start": 2, "count": 3}))
    assert part["lines"][1] == "3: ERROR: lost connection"
    saved = data(call(cfg, model, "token_savings"))
    assert saved["tokens_saved_estimate"] > 8000 and saved["local_model"]["ready"]


def test_summarize_file_reports_savings(cfg, model, fake, root):
    (root / "notes.md").write_text("# Plan\n" + "detail " * 8000)
    out = data(call(cfg, model, "summarize_file", {"path": str(root / "notes.md"), "question": "what's the plan?"}))
    assert out["summary"] == "SHORT SUMMARY" and out["tokens"]["saved_percent"] >= 99
    assert "what's the plan?" in fake.prompts[0]


def test_errors_are_explained_not_crashes(cfg, model, root, tmp_path):
    r = call(cfg, model, "read_lines", {"path": str(tmp_path / "elsewhere.txt")})
    assert r.is_error and "outside the folders" in r.content[0].text
    r = call(cfg, model, "summarize_url", {"url": "http://127.0.0.1/"})
    assert r.is_error and "own network" in r.content[0].text


def test_handoff_round_trip(cfg, model):
    data(call(cfg, model, "save_handoff", {"title": "Token saver build", "summary": "Tools written.",
                                           "next_steps": "Write README"}))
    assert data(call(cfg, model, "list_handoffs"))["handoffs"][0]["title"] == "Token saver build"
    assert "Write README" in data(call(cfg, model, "load_handoff"))["handoff"]
