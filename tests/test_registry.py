"""Project memory: PROJECTS.md lists projects, keeps notes, and records edits."""
import json

import pytest

from inferni_token_saver.registry import Registry, RegistryError, session_context, touched_path


@pytest.fixture
def ws(tmp_path):
    (tmp_path / "alpha").mkdir()
    (tmp_path / "alpha" / "pyproject.toml").write_text('[project]\ndescription = "Alpha tool"\n', encoding="utf-8")
    (tmp_path / "beta").mkdir()
    (tmp_path / ".hidden").mkdir()
    return Registry(tmp_path)


def test_scan_lists_projects(ws):
    ws.scan()
    doc = ws.doc_path.read_text(encoding="utf-8")
    assert "## alpha - active" in doc and "Alpha tool" in doc and "## beta" in doc and "hidden" not in doc


def test_notes_survive_a_rescan(ws):
    ws.update("alpha", status="paused", note="Parser done", next_steps="Write tests")
    ws.scan()
    doc = ws.read()
    assert "alpha - paused" in doc and "state: Parser done" in doc and "next: Write tests" in doc


def test_update_rejects_unknown_project_and_status(ws):
    with pytest.raises(RegistryError):
        ws.update("nope", note="x")
    with pytest.raises(RegistryError):
        ws.update("alpha", status="weird")


def test_touch_records_recent_files(ws, tmp_path):
    assert ws.touch(tmp_path / "alpha" / "src" / "a.py")
    assert ws.touch(tmp_path / "alpha" / "b.py")
    assert not ws.touch(tmp_path.parent / "elsewhere.py")
    assert "recently edited: b.py, src/a.py" in ws.read()


def test_session_context_and_hook_input(ws):
    out = session_context(ws)
    assert out["hookSpecificOutput"]["hookEventName"] == "SessionStart"
    assert "update_project" in out["hookSpecificOutput"]["additionalContext"]
    assert touched_path({"tool_input": {"file_path": "x.py"}}) == "x.py"
    assert json.loads(ws.state_path.read_text(encoding="utf-8"))["projects"]
