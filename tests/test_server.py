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
                          "summarize_url", "save_handoff", "list_handoffs", "load_handoff", "token_savings",
                          "check_log", "summarize_project", "summarize_changes", "ask_output", "find_code",
                          "find_anything", "ask_ai", "find_docs", "check_code", "find_structure",
                          "review_diff", "draft", "describe_image", "repo_map", "delegate", "write_code",
                          "record_lesson"}
    assert all(t.annotations.read_only_hint for n, t in tools.items() if n not in ("save_handoff", "record_lesson"))
    assert not tools["save_handoff"].annotations.destructive_hint


def test_search_then_read(cfg, model, root):
    (root / "bot.log").write_text("ok\nok\nERROR: lost connection\nok\n" + "filler\n" * 5000)
    hits = data(call(cfg, model, "search_files", {"path": str(root), "query": "error"}))
    assert hits["matches"][0]["line"] == 3
    part = data(call(cfg, model, "read_lines", {"path": str(root / "bot.log"), "start": 2, "count": 3}))
    assert part["lines"][1] == "3: ERROR: lost connection"
    assert part["savings"]["this_call"] == 0       # a ranged read costs the same without the tool
    assert part["savings"]["all_time"] > 0         # the search before it did save
    saved = data(call(cfg, model, "token_savings"))
    assert saved["all_time"]["saved"] > 3000 and saved["local_model"]["ready"]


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


def test_check_log_explains_with_the_local_model(cfg, model, fake, root):
    (root / "bot.log").write_text("start\nERROR discord.errors.LoginFailure: Improper token\n" + "ok\n" * 3000)
    out = data(call(cfg, model, "check_log", {"path": str(root / "bot.log")}))
    assert out["errors"] == 1 and out["explanation"] == "SHORT SUMMARY"
    assert "LoginFailure" in fake.prompts[0] and out["savings"]["this_call"] > 0


def test_check_log_still_works_without_a_local_model(cfg, root):
    import httpx

    from inferni_token_saver.model import LocalModel

    def down(request):
        raise httpx.ConnectError("refused")
    offline = LocalModel(cfg, client=httpx.Client(transport=httpx.MockTransport(down)))
    (root / "bot.log").write_text("ERROR boom\n")
    out = data(call(cfg, offline, "check_log", {"path": str(root / "bot.log")}))
    assert out["errors"] == 1 and "No local model app" in out["explanation_unavailable"]


def test_summarize_project_reads_key_files(cfg, model, fake, root):
    (root / "README.md").write_text("# Thing\n" + "Explains the thing. " * 1200)
    (root / "main.py").write_text("print('run')\n")
    out = data(call(cfg, model, "summarize_project", {"path": str(root)}))
    assert out["summary"] == "SHORT SUMMARY" and "===== main.py" in fake.prompts[0]


def test_prompts_are_offered(cfg, model):
    async def run():
        async with Client(build_server(cfg, model)) as c:
            listed = (await c.list_prompts()).prompts
            got = await c.get_prompt("check_a_log", {"path": "C:/logs/bot.log"})
            return listed, got
    listed, got = anyio.run(run)
    assert {p.name for p in listed} == {"handoff", "continue_handoff", "check_a_log", "explain_project",
                                        "show_savings"}
    assert "check_log on C:/logs/bot.log" in got.messages[0].content.text
