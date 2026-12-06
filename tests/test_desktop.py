"""Claude Desktop has no hooks, so the server itself estimates how full the chat is and nudges toward cheap tools."""
import dataclasses

import anyio
from mcp.client import Client
from test_server import call, data

from inferni_token_saver.notes import Activity
from inferni_token_saver.server import build_server


def test_context_note_off_unless_asked():
    a = Activity(estimate_context=False)
    for _ in range(500):
        a.note(5000)
    assert a.context_note() is None


def test_context_note_fires_at_the_percentage_then_every_ten_percent():
    a = Activity(window=200_000, percent=85, estimate_context=True)
    notes = []
    for i in range(400):
        a.note(1000, now=1000 + i)          # stays under the 30 minute idle gap
        n = a.context_note()
        if n:
            notes.append((i, n))
    assert len(notes) >= 2
    first = a.CONTEXT_BASELINE + (notes[0][0] + 1) * (1000 + a.CONTEXT_PER_CALL)
    assert first >= 170_000 and "save_handoff" in notes[0][1] and "fresh chat" in notes[0][1]
    gap = notes[1][0] - notes[0][0]
    assert gap * (1000 + a.CONTEXT_PER_CALL) >= 19_000      # next one only after another ~10% of the window


def test_a_saved_handoff_does_not_reset_the_context_estimate_but_a_long_pause_does():
    a = Activity(estimate_context=True)
    for i in range(10):
        a.note(1000, now=1000 + i)
    before = a.estimated_context()
    a.reset()                                  # handoff saved: the chat itself carries on
    assert a.estimated_context() == before
    a.note(1000, now=1000 + 10 + Activity.IDLE_RESET_S + 5)   # long pause: probably a new chat
    assert a.estimated_context() < before


def test_server_adds_new_chat_due_outside_claude_code_but_not_inside(cfg, model, root, monkeypatch):
    (root / "a.txt").write_text("hello\n")
    small = dataclasses.replace(cfg, context_window=30_000, new_chat_at_percent=85)   # estimate passes 25k at once
    monkeypatch.delenv("CLAUDECODE", raising=False)
    out = data(call(small, model, "file_info", {"path": str(root / "a.txt")}))
    assert "new_chat_due" in out
    monkeypatch.setenv("CLAUDECODE", "1")
    out = data(call(small, model, "file_info", {"path": str(root / "a.txt")}))
    assert "new_chat_due" not in out
    monkeypatch.delenv("CLAUDECODE", raising=False)
    off = dataclasses.replace(small, approx_context_reminder=False)
    assert "new_chat_due" not in data(call(off, model, "file_info", {"path": str(root / "a.txt")}))


def test_cheaper_tool_hints(cfg, model, root):
    (root / "big.txt").write_text("".join(f"line {i} needle\n" for i in range(500)))
    part = data(call(cfg, model, "read_lines", {"path": str(root / "big.txt"), "count": 400}))
    assert "search_files" in part["hint"]
    small = data(call(cfg, model, "read_lines", {"path": str(root / "big.txt"), "count": 20}))
    assert "hint" not in small
    many = data(call(cfg, model, "search_files", {"path": str(root / "big.txt"), "query": "needle"}))
    assert "narrower" in many["hint"]
    few = data(call(cfg, model, "search_files", {"path": str(root / "big.txt"), "query": "line 7 needle"}))
    assert "hint" not in few


def test_tool_schemas_carry_no_redundant_titles_but_keep_a_parameter_called_title(cfg, model):
    async def run():
        async with Client(build_server(cfg, model)) as c:
            return {t.name: t for t in (await c.list_tools()).tools}
    tools = anyio.run(run)
    for t in tools.values():
        assert "title" not in {k for k, v in t.input_schema.items() if isinstance(v, str)}
        for prop in t.input_schema.get("properties", {}).values():
            assert not isinstance(prop.get("title"), str)
    assert "title" in tools["save_handoff"].input_schema["properties"]     # the parameter itself survives
    assert "title" in tools["save_handoff"].input_schema["required"]
