"""Automatic savers: output squasher, change-only re-reads, outlines, session start/end hooks, real usage."""
import io
import json
import os

from inferni_token_saver.__main__ import main
from inferni_token_saver.guard import read_guard
from inferni_token_saver.lifecycle import (
    READ_RULES,
    TERSE_RULES,
    auto_handoff,
    log_usage,
    map_warning,
    size_warnings,
    start_notes,
    transcript_digest,
    usage_report,
)
from inferni_token_saver.outline import outline
from inferni_token_saver.squash import clean, post_tool, shrink


def bash(command, stdout, stderr="", session="s1"):
    return {"session_id": session, "tool_name": "Bash", "tool_input": {"command": command},
            "tool_response": {"stdout": stdout, "stderr": stderr, "interrupted": False, "isImage": False}}


# ------------------------------------------------------------------ squasher

def test_clean_drops_noise_and_folds_repeats():
    text = ("\x1b[32mok\x1b[0m\n" + "Requirement already satisfied: x in y\n" * 5 + "same\n" * 6
            + "50% done\rdone\n\n\n\nend")
    out = clean(text)
    assert "\x1b" not in out and "Requirement" not in out
    assert "same  [x6]" in out and "50%" not in out and "done" in out
    assert "\n\n\n" not in out and "5 progress/noise lines dropped" in out


def test_clean_keeps_pytest_separators_and_short_repeats():
    text = "===== 3 passed in 0.1s =====\na\na\nb"
    assert clean(text) == text


def test_shrink_parks_big_output_and_keeps_errors(tmp_path):
    lines = [f"step {i} fine" for i in range(3000)]
    lines[1500] = "Traceback: ValueError boom"
    out = shrink("\n".join(lines), 4000, tmp_path, "pytest")
    assert len(out) < 5000 and "step 0 fine" in out and "step 2999 fine" in out
    assert "ValueError boom" in out
    parked = list(tmp_path.glob("*.log"))
    assert len(parked) == 1 and "step 1777 fine" in parked[0].read_text(encoding="utf-8")
    assert str(parked[0]) in out


def test_post_tool_keeps_the_bash_shape_and_repeat_gets_plain(tmp_path):
    big = "\n".join(f"line {i}" for i in range(5000))
    out, before, after = post_tool(bash("pytest -q", big), tmp_path, 3000, now=1000)
    new = out["hookSpecificOutput"]["updatedToolOutput"]
    assert set(new) == {"stdout", "stderr", "interrupted", "isImage"} and new["interrupted"] is False
    assert after < before and len(new["stdout"]) < 4000
    # The same command again soon: plain output
    assert post_tool(bash("pytest -q", big), tmp_path, 3000, now=1100)[0] is None
    # ...and later it is squashed again
    assert post_tool(bash("pytest -q", big), tmp_path, 3000, now=5000)[0] is not None


def test_post_tool_leaves_small_and_other_tools_alone(tmp_path):
    assert post_tool(bash("ls", "a\nb\n"), tmp_path, 3000)[0] is None
    edit = {"tool_name": "Edit", "tool_input": {}, "tool_response": "x" * 50_000}
    assert post_tool(edit, tmp_path, 3000)[0] is None


def test_post_tool_shrinks_browser_text_blocks_but_not_images(tmp_path):
    blocks = [{"type": "text", "text": "\n".join(f"row {i}" for i in range(4000))},
              {"type": "image", "data": "abc"}]
    data = {"tool_name": "mcp__Claude_Browser__read_page", "tool_input": {}, "tool_response": blocks}
    new = post_tool(data, tmp_path, 3000)[0]["hookSpecificOutput"]["updatedToolOutput"]
    assert new[1] == blocks[1] and len(new[0]["text"]) < 4000


def test_post_tool_hook_command(tmp_path, monkeypatch):
    monkeypatch.setenv("INFERNI_TS_DATA_DIR", str(tmp_path))
    big = "\n".join(f"line {i}" for i in range(5000))
    monkeypatch.delenv("INFERNI_TS_CONFIG", raising=False)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(bash("git log", big))))
    buf = io.StringIO()
    monkeypatch.setattr("sys.stdout", buf)
    (tmp_path / "cfg.toml").write_text("smart_squash = false\n", encoding="utf-8")   # no real model in tests
    monkeypatch.setattr("inferni_token_saver.config.default_config_path", lambda: tmp_path / "cfg.toml")
    assert main(["--post-tool"]) == 0
    assert "updatedToolOutput" in buf.getvalue()
    assert json.loads((tmp_path / "savings.json").read_text())["tools"]["output_squash"]["uses"] == 1


# ------------------------------------------------------------------ read guard: diffs and outlines

def call(path, session="s1"):
    return {"session_id": session, "tool_name": "Read", "tool_input": {"file_path": str(path)}, "cwd": "."}


def test_reread_after_small_change_gets_only_the_diff(tmp_path):
    f = tmp_path / "a.py"
    f.write_text("".join(f"x{i} = {i}\n" for i in range(100)), encoding="utf-8")
    assert read_guard(call(f), tmp_path / "g", 200, 8000) is None
    f.write_text(f.read_text(encoding="utf-8").replace("x50 = 50", "x50 = 'changed'"), encoding="utf-8")
    later = f.stat().st_mtime + 1  # a fast disk writes both within the same millisecond
    os.utime(f, (later, later))
    out = read_guard(call(f), tmp_path / "g", 200, 8000)
    reason = out["hookSpecificOutput"]["permissionDecisionReason"]
    assert "only the changes" in reason and "+x50 = 'changed'" in reason and "-x50 = 50" in reason
    # repeating goes through
    assert read_guard(call(f), tmp_path / "g", 200, 8000) is None


def test_big_python_file_denial_includes_outline(tmp_path):
    f = tmp_path / "big.py"
    body = "class Thing:\n    def go(self):\n" + "        pass\n" * 300 + "\n\ndef helper():\n    return 1\n"
    f.write_text(body, encoding="utf-8")
    reason = read_guard(call(f), tmp_path / "g", 200, 8000)["hookSpecificOutput"]["permissionDecisionReason"]
    assert "Outline" in reason and "class Thing" in reason and "def go" in reason and "def helper" in reason


def test_outline_for_js_and_markdown(tmp_path):
    js = tmp_path / "a.js"
    js.write_text("function one() {}\nconst two = (a) => a\nexport class Three {}\n", encoding="utf-8")
    o = outline(js)
    assert "1  function one" in o and "2  const two" in o and "3  export class Three" in o
    md = tmp_path / "a.md"
    md.write_text("# Top\ntext\n## Sub\n", encoding="utf-8")
    assert "1  # Top" in outline(md) and "3  ## Sub" in outline(md)


# ------------------------------------------------------------------ session start / end

def write_transcript(path):
    rows = [
        {"type": "user", "message": {"content": "please fix the spike timer"}},
        {"type": "assistant", "message": {"id": "m1", "usage": {"input_tokens": 10, "cache_read_input_tokens": 1000,
                                                               "output_tokens": 50},
                                          "content": [{"type": "tool_use", "id": "t1", "name": "Edit",
                                                       "input": {"file_path": "C:/p/spike.py"}}]}},
        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}]}},
        {"type": "assistant", "message": {"id": "m2", "usage": {"input_tokens": 5, "cache_read_input_tokens": 1200,
                                                               "output_tokens": 20},
                                          "content": [{"type": "text", "text": "Fixed the timer."}]}},
    ]
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return path


def test_digest_and_auto_handoff(tmp_path):
    t = write_transcript(tmp_path / "abc.jsonl")
    d = transcript_digest(t)
    assert d["asks"] == ["please fix the spike timer"] and d["files"] == ["C:/p/spike.py"]
    assert d["last"] == "Fixed the timer."
    saved = auto_handoff({"transcript_path": str(t), "cwd": "C:/p/Lab", "session_id": "12345678abc"},
                         tmp_path / "h", "test")
    text = (tmp_path / "h" / (saved["saved"] + ".md")).read_text(encoding="utf-8")
    assert "please fix the spike timer" in text and "C:/p/spike.py" in text and "auto Lab 12345678" in text
    # Saving again updates the same note
    again = auto_handoff({"transcript_path": str(t), "cwd": "C:/p/Lab", "session_id": "12345678abc"},
                         tmp_path / "h", "test")
    assert again["updated"] and len(list((tmp_path / "h").glob("*.md"))) == 1


def test_usage_log_and_report(tmp_path):
    t = write_transcript(tmp_path / "abc.jsonl")
    hook = {"transcript_path": str(t), "session_id": "abc", "cwd": "C:/p"}
    row = log_usage(hook, tmp_path, now=0)
    assert row["replies"] == 2 and row["processed"] == 2215
    log_usage(hook, tmp_path, now=0)  # same chat again replaces its line
    r = usage_report(tmp_path / "usage_log.jsonl", today=row["date"])
    assert r["chats"] == 1 and r["tokens_processed"] == 2215


def test_start_notes_terse_and_big_claude_md(tmp_path):
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "CLAUDE.md").write_text("rule\n" * 300, encoding="utf-8")
    notes = start_notes({"cwd": ""}, True, home=tmp_path)
    assert notes[0] == TERSE_RULES and "re-read with every reply" in notes[2]
    assert start_notes({"cwd": ""}, False, home=tmp_path) == notes[1:]
    (tmp_path / ".claude" / "CLAUDE.md").write_text("short\n", encoding="utf-8")
    assert size_warnings("", home=tmp_path) == []


def test_start_notes_skips_rules_already_in_claude_md(tmp_path):
    assert start_notes({"cwd": ""}, True, home=tmp_path) == [TERSE_RULES, READ_RULES]
    (tmp_path / ".claude").mkdir()
    own = tmp_path / ".claude" / "CLAUDE.md"
    own.write_text("Short answers, Result first.\n", encoding="utf-8")
    assert start_notes({"cwd": ""}, True, home=tmp_path) == [READ_RULES]
    own.write_text("Result first. Questions: use `ask_ai`.\n", encoding="utf-8")
    assert start_notes({"cwd": ""}, True, home=tmp_path) == []


def test_a_map_that_gets_too_long_is_reported(tmp_path):
    own = tmp_path / "map.md"
    assert map_warning(None) == map_warning(own) == []
    own.write_text("x" * 10_800, encoding="utf-8")
    assert map_warning(own) == []
    own.write_text("x" * 10_801, encoding="utf-8")
    assert "cut off now" not in map_warning(own)[0]
    own.write_text("x" * 12_001, encoding="utf-8")
    assert "cut off now" in start_notes({"cwd": ""}, True, home=tmp_path, ai_map=own)[-1]
