"""New-chat reminder: Claude suggests a fresh chat only once the context is 85% full."""
import io
import json

from inferni_token_saver.__main__ import main
from inferni_token_saver.context import context_reminder, context_used
from inferni_token_saver.notes import Activity
from inferni_token_saver.server import AUTO_HANDOFF, INSTRUCTIONS


def reply(tokens: int, sidechain: bool = False) -> str:
    return json.dumps({"type": "assistant", "isSidechain": sidechain, "message": {"usage": {
        "input_tokens": 2, "cache_creation_input_tokens": 1000, "cache_read_input_tokens": tokens - 1102,
        "output_tokens": 100}}})


def transcript(tmp_path, *lines):
    p = tmp_path / "chat.jsonl"
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p


def test_reads_the_latest_main_chat_reply(tmp_path):
    p = transcript(tmp_path, reply(50_000), json.dumps({"type": "user", "message": {"content": "hi"}}),
                   reply(120_000), reply(190_000, sidechain=True), '{"type": "user"}')
    assert context_used(p) == 120_000


def test_no_reminder_below_the_threshold(tmp_path):
    p = transcript(tmp_path, reply(160_000))
    assert context_reminder({"transcript_path": str(p)}, 200_000, 85) is None


def test_reminder_at_85_percent(tmp_path):
    p = transcript(tmp_path, reply(172_000))
    out = context_reminder({"transcript_path": str(p)}, 200_000, 85)
    note = out["hookSpecificOutput"]["additionalContext"]
    assert out["hookSpecificOutput"]["hookEventName"] == "UserPromptSubmit"
    assert "86% full" in note and "save_handoff" in note


def test_reminder_describes_the_one_click_move(tmp_path):
    p = transcript(tmp_path, reply(172_000))
    note = context_reminder({"transcript_path": str(p)}, 200_000, 85)["hookSpecificOutput"]["additionalContext"]
    for part in ("start_session", "own_initiative", "Continue: <work>", 'get_session "self"', "load_handoff",
                 "archive_session", "Only one card per chat", "continue from my handoff"):
        assert part in note


def test_missing_or_empty_transcript_gives_no_reminder(tmp_path):
    assert context_reminder({}, 200_000, 85) is None
    assert context_reminder({"transcript_path": str(tmp_path / "gone.jsonl")}, 200_000, 85) is None
    assert context_reminder({"transcript_path": str(transcript(tmp_path, "not json"))}, 200_000, 85) is None


def test_hook_command_prints_the_reminder_and_never_blocks(tmp_path, monkeypatch, capsys):
    cfg = tmp_path / "config.toml"
    cfg.write_text("context_window = 100000\nnew_chat_at_percent = 85\n", encoding="utf-8")
    p = transcript(tmp_path, reply(90_000))
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"transcript_path": str(p)})))
    assert main(["--config", str(cfg), "--context-hook"]) == 0
    assert "90% full" in json.loads(capsys.readouterr().out)["hookSpecificOutput"]["additionalContext"]

    monkeypatch.setattr("sys.stdin", io.StringIO("rubbish"))
    assert main(["--config", str(cfg), "--context-hook"]) == 0
    assert capsys.readouterr().out == ""

    bad = tmp_path / "bad.toml"
    bad.write_text("new_chat_at_percent = 500\n", encoding="utf-8")
    monkeypatch.setattr("sys.stdin", io.StringIO("{}"))
    assert main(["--config", str(bad), "--context-hook"]) == 0


def test_claude_is_told_to_wait_for_85_percent():
    assert "85%" in INSTRUCTIONS and "20 messages" not in AUTO_HANDOFF
    reminder = Activity(after_calls=1).note(10)
    assert "save_handoff" in reminder and "85%" in reminder
