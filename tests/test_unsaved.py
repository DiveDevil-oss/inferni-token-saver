import io
import json

import pytest

from inferni_token_saver.__main__ import main
from inferni_token_saver.config import ConfigError, load_config
from inferni_token_saver.unsaved import unsaved_check


@pytest.fixture
def work(tmp_path):
    ws = tmp_path / "projects"
    (ws / "app").mkdir(parents=True)
    return ws


class Chat:
    def __init__(self, tmp_path):
        self.path, self.state, self.n = tmp_path / "chat.jsonl", tmp_path / "state", 0

    def use(self, tool, failed=False, sidechain=False, **given):
        self.n += 1
        call = f"toolu_{self.n}"
        rows = [{"type": "assistant", "isSidechain": sidechain, "message": {"content": [
                    {"type": "tool_use", "id": call, "name": tool, "input": given}]}},
                {"type": "user", "isSidechain": sidechain, "message": {"content": [
                    {"type": "tool_result", "tool_use_id": call, "is_error": failed, "content": "x"}]}}]
        with self.path.open("a", encoding="utf-8") as f:
            f.writelines(json.dumps(r) + "\n" for r in rows)
        return self

    def edit(self, path, **kw):
        return self.use("Edit", file_path=str(path), **kw)

    def stop(self, ws, notes=(), **extra):
        return unsaved_check({"transcript_path": str(self.path), "session_id": "s1", **extra}, ws, list(notes),
                             self.state)


@pytest.fixture
def chat(tmp_path):
    return Chat(tmp_path)


def test_an_unsaved_edit_is_flagged_once(chat, work):
    chat.edit(work / "app" / "a.py")
    out = chat.stop(work)
    assert out["decision"] == "block" and "app: a.py" in out["reason"]
    assert chat.stop(work) is None
    chat.edit(work / "app" / "b.py")
    assert "app: b.py" in chat.stop(work)["reason"]


def test_it_never_loops(chat, work):
    chat.edit(work / "app" / "a.py")
    assert chat.stop(work, stop_hook_active=True) is None


@pytest.mark.parametrize("tool", ["mcp__inferni-token-saver__update_project", "mcp__other-name__save_handoff"])
def test_saving_after_the_edit_is_enough(chat, work, tool):
    chat.edit(work / "app" / "a.py").use(tool, name="app")
    assert chat.stop(work) is None


def test_saving_before_the_edit_or_a_failed_save_is_not(chat, work):
    chat.use("mcp__x__update_project", name="app").edit(work / "app" / "a.py")
    chat.use("mcp__x__update_project", name="app", failed=True)
    assert chat.stop(work)


def test_notes_count_as_saved(chat, work, tmp_path):
    own = work / "MAP.md"
    for note in (tmp_path / ".claude" / "projects" / "p" / "memory" / "fact.md", work / "PROJECTS.md", own):
        chat.edit(work / "app" / "a.py").edit(note)
        assert chat.stop(work, [own]) is None
    chat.edit(own)
    assert chat.stop(work), "without notes_files it is a file like any other"


def test_failed_subagent_and_scratch_edits_do_not_count(chat, work, tmp_path):
    chat.edit(work / "app" / "a.py", failed=True).edit(work / "app" / "a.py", sidechain=True)
    chat.edit(tmp_path / "scratch" / "x.py").use("Bash", command="ls")
    assert chat.stop(work) is None


def test_a_git_checkout_outside_the_workspace_counts(chat, work, tmp_path):
    (tmp_path / "copy" / ".git").mkdir(parents=True)
    chat.edit(tmp_path / "copy" / "src" / "a.py")
    assert "copy: a.py" in chat.stop(work)["reason"]
    chat.edit(tmp_path / "copy" / "src" / "b.py")
    assert chat.stop(None)


def test_long_lists_are_cut(chat, work):
    for i in range(9):
        chat.edit(work / "app" / f"f{i}.py")
    assert "and 3 more" in chat.stop(work)["reason"]


def test_no_or_broken_transcript(chat, work):
    assert chat.stop(work) is None
    chat.path.write_text('{"tool_use" broken\n["tool_use"]\n', encoding="utf-8")
    assert chat.stop(work) is None


def run(monkeypatch, capsys, config, text):
    monkeypatch.setattr("sys.stdin", io.StringIO(text))
    assert main(["--config", str(config), "--stop-hook"]) == 0
    return capsys.readouterr().out


def test_the_command(chat, work, tmp_path, monkeypatch, capsys):
    config = tmp_path / "config.toml"
    base = f'workspace = "{work.as_posix()}"\ndata_dir = "{(tmp_path / "data").as_posix()}"\n'
    chat.edit(work / "app" / "a.py")
    text = json.dumps({"transcript_path": str(chat.path), "session_id": "s1"})
    config.write_text(base + "unsaved_check = false\n", encoding="utf-8")
    assert run(monkeypatch, capsys, config, text) == ""
    config.write_text(base, encoding="utf-8")
    assert run(monkeypatch, capsys, config, "not json") == ""
    assert json.loads(run(monkeypatch, capsys, config, text))["decision"] == "block"
    config.write_text("notes_files = 3\n", encoding="utf-8")
    assert run(monkeypatch, capsys, config, text) == "", "a broken config never blocks Claude"


def test_notes_files_setting(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text('notes_files = ["map.md"]\n', encoding="utf-8")
    assert load_config(config).notes_files[0].name == "map.md"
    config.write_text('notes_files = "map.md"\n', encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(config)
