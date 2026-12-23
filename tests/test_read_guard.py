"""Read guard hook and the whole-chat usage report."""
import io
import json

from inferni_token_saver.__main__ import main
from inferni_token_saver.guard import _command_path, read_guard
from inferni_token_saver.usage import after_ask_report, format_usage, session_usage


def call(tool, session="s1", **tool_input):
    return {"session_id": session, "tool_name": tool, "tool_input": tool_input, "cwd": "."}


def denied(out):
    return bool(out) and out["hookSpecificOutput"]["permissionDecision"] == "deny"


def make(tmp_path, name, lines):
    p = tmp_path / name
    p.write_text("".join(f"line {i}\n" for i in range(lines)), encoding="utf-8")
    return p


def guard(tmp_path, data, lines=200, chars=8000):
    return read_guard(data, tmp_path / "guard", lines, chars)


def test_small_file_passes_once_then_reread_is_turned_down(tmp_path):
    small = make(tmp_path, "small.js", 50)
    assert guard(tmp_path, call("Read", file_path=str(small))) is None
    out = guard(tmp_path, call("Read", file_path=str(small)))
    assert denied(out) and "already in your" in out["hookSpecificOutput"]["permissionDecisionReason"]
    # Repeating the call goes through (e.g. after the chat was summarized)
    assert guard(tmp_path, call("Read", file_path=str(small))) is None


def test_changed_file_can_be_read_again(tmp_path):
    small = make(tmp_path, "small.js", 50)
    assert guard(tmp_path, call("Read", file_path=str(small))) is None
    small.write_text("changed\n", encoding="utf-8")
    import os
    os.utime(small, (1, 1))
    assert guard(tmp_path, call("Read", file_path=str(small))) is None


def test_big_file_is_turned_down_then_allowed_on_repeat(tmp_path):
    big = make(tmp_path, "big.js", 500)
    out = guard(tmp_path, call("Read", file_path=str(big)))
    reason = out["hookSpecificOutput"]["permissionDecisionReason"]
    assert denied(out) and "500 lines" in reason and "offset/limit" in reason and "summarize_file" in reason
    assert guard(tmp_path, call("Read", file_path=str(big))) is None


def test_ranged_reads_images_and_other_tools_pass(tmp_path):
    big = make(tmp_path, "big.js", 500)
    assert guard(tmp_path, call("Read", file_path=str(big), offset=10, limit=40)) is None
    assert guard(tmp_path, call("Read", file_path=str(big), limit=40)) is None
    png = tmp_path / "shot.png"
    png.write_bytes(b"\n" * 1000)
    assert guard(tmp_path, call("Read", file_path=str(png))) is None
    assert guard(tmp_path, call("Grep", pattern="x")) is None
    assert guard(tmp_path, call("Read", file_path=str(tmp_path / "missing.js"))) is None


def test_sessions_are_separate(tmp_path):
    small = make(tmp_path, "small.js", 10)
    assert guard(tmp_path, call("Read", session="a", file_path=str(small))) is None
    assert guard(tmp_path, call("Read", session="b", file_path=str(small))) is None


def test_whole_file_shell_commands(tmp_path):
    big = make(tmp_path, "big.log", 500)
    out = guard(tmp_path, call("Bash", command=f'cat "{big}"'))
    assert denied(out)
    assert guard(tmp_path, call("PowerShell", command=f"Get-Content {big}")) is None  # same file again: allowed
    # Limited or piped commands are fine
    for cmd in (f'cat "{big}" | head', f'Get-Content "{big}" -Tail 20', "git status"):
        assert guard(tmp_path, call("Bash", command=cmd)) is None


def test_big_ranges_are_turned_down_once(tmp_path):
    big = make(tmp_path, "big.js", 900)
    read = call("Read", file_path=str(big), offset=100, limit=430)
    out = guard(tmp_path, read)
    assert denied(out) and "430 lines" in out["hookSpecificOutput"]["permissionDecisionReason"]
    assert guard(tmp_path, read) is None
    assert denied(guard(tmp_path, call("Read", "s2", file_path=str(big), offset=100)))
    assert guard(tmp_path, call("Read", "s3", file_path=str(big), offset=850, limit=400)) is None   # only 51 lines left


def test_shell_reads_that_print_a_lot_are_turned_down_once(tmp_path):
    big, other = make(tmp_path, "big.js", 900), make(tmp_path, "other.js", 150)
    folder = tmp_path.as_posix()
    for cmd in (f'cd "{folder}" && sed -n 100,450p big.js', f'cat -n "{big.as_posix()}"',
                f'cd "{folder}"; cat other.js; sed -n \'1,60p;100,160p\' big.js',
                f'cd "{folder}"; head -n 300 big.js',
                f'cd "{folder}"; sed -n \'500,$p\' big.js', f'cat "{other.as_posix()}" "{big.as_posix()}"'):
        assert denied(guard(tmp_path, call("Bash", f"s{len(cmd)}", command=cmd))), cmd
        assert guard(tmp_path, call("Bash", f"s{len(cmd)}", command=cmd)) is None, cmd
    for cmd in (f'cd "{folder}"; sed -n 100,180p big.js', f'cd "{folder}"; cat big.js | grep x',
                f'cd "{folder}"; tail -50 big.js', f'cd "{folder}"; cat big.js > copy.js',
                f'cd "{folder}"; tail big.js',
                f'cd "{folder}"; sed -i s/a/b/ big.js', 'echo "cat big.js', "cat <<'EOF'\nhello\nEOF"):
        assert guard(tmp_path, call("Bash", f"t{len(cmd)}", command=cmd)) is None, cmd


def test_command_path_parsing(tmp_path):
    assert str(_command_path('cat "C:\\Users\\me\\a b.txt"', "")) .endswith("a b.txt")
    assert _command_path("cat /c/Users/me/x.txt", "").as_posix() == "C:/Users/me/x.txt"
    assert _command_path("cat C:\\a b.txt", "") is None
    assert _command_path("cat a.txt b.txt", "") is None
    assert _command_path("type notes.md", str(tmp_path)) == tmp_path / "notes.md"


def test_page_text_needs_a_limit(tmp_path):
    tool = "mcp__claude-in-chrome__get_page_text"
    assert denied(guard(tmp_path, call(tool, tabId=1)))
    assert guard(tmp_path, call(tool, tabId=1)) is None  # repeated: allowed
    assert denied(guard(tmp_path, call("mcp__Claude_Browser__get_page_text", max_chars=50_000)))
    assert guard(tmp_path, call(tool, tabId=2, max_chars=4000)) is None


def test_hook_command_never_blocks(tmp_path, monkeypatch, capsys):
    cfg = tmp_path / "config.toml"
    cfg.write_text(f'data_dir = "{(tmp_path / "data").as_posix()}"\nread_guard_lines = 100\n', encoding="utf-8")
    big = make(tmp_path, "big.js", 150)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(call("Read", file_path=str(big)))))
    assert main(["--config", str(cfg), "--read-guard"]) == 0
    assert denied(json.loads(capsys.readouterr().out))

    monkeypatch.setattr("sys.stdin", io.StringIO("rubbish"))
    assert main(["--config", str(cfg), "--read-guard"]) == 0
    assert capsys.readouterr().out == ""

    off = tmp_path / "off.toml"
    off.write_text("read_guard = false\n", encoding="utf-8")
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(call("Read", file_path=str(make(tmp_path, "b2.js", 900))))))
    assert main(["--config", str(off), "--read-guard"]) == 0
    assert capsys.readouterr().out == ""


def test_session_usage_report(tmp_path):
    usage = {"input_tokens": 10, "cache_creation_input_tokens": 1000, "cache_read_input_tokens": 50_000,
             "output_tokens": 200}
    lines = [
        {"type": "assistant", "message": {"id": "m1", "usage": usage, "content": [
            {"type": "tool_use", "id": "t1", "name": "Read", "input": {}}]}},
        {"type": "assistant", "message": {"id": "m1", "usage": usage, "content": [
            {"type": "tool_use", "id": "t2", "name": "mcp__claude-in-chrome__computer", "input": {}}]}},
        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": "x" * 4000}]}},
        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t2",
                                                  "content": [{"type": "image"}, {"type": "text", "text": "ok"}]}]}},
        {"type": "assistant", "isSidechain": True, "message": {"id": "m9", "usage": usage}},
        {"type": "assistant", "message": {"id": "m2", "usage": usage, "content": "done"}},
    ]
    p = tmp_path / "abc.jsonl"
    p.write_text("\n".join(json.dumps(x) for x in lines) + "\nnot json\n", encoding="utf-8")
    (tmp_path / "guard").mkdir()
    (tmp_path / "guard" / "abc.json").write_text(json.dumps({"blocked": 3, "blocked_tokens": 9000}), encoding="utf-8")

    r = session_usage(p, tmp_path / "guard")
    assert r["replies"] == 2  # m1 counted once, sidechain left out
    assert r["tokens_processed"] == 2 * 51_010 and r["cache_reads"] == 100_000 and r["output"] == 400
    assert r["by_tool"]["Read"]["tokens"] == 1000
    assert r["by_tool"]["browser computer"]["tokens"] == 1500
    assert r["read_guard"] == {"turned_down": 3, "tokens_avoided": 9000}
    text = format_usage(r)
    assert "Tokens processed" in text and "browser computer" in text and "turned down 3" in text


TS = "mcp__inferni-token-saver__"


def test_reading_by_hand_stops_until_the_local_model_is_asked(tmp_path):
    f = str(make(tmp_path, "big.py", 900))
    assert guard(tmp_path, call(TS + "read_lines", path=f, start=1, count=150)) is None
    more = call("Read", file_path=f, offset=200, limit=100)
    assert denied(guard(tmp_path, more)) and denied(guard(tmp_path, more))  # repeating doesn't help
    assert denied(guard(tmp_path, call("Bash", command=f"sed -n '1,100p' '{f}'")))
    assert guard(tmp_path, call("Read", file_path=f, offset=300, limit=40)) is None  # lines to edit
    assert guard(tmp_path, call(TS + "find_code", path=f, query="x")) is None
    assert denied(guard(tmp_path, more))
    assert guard(tmp_path, call(TS + "summarize_file", path=f)) is None
    assert guard(tmp_path, more) is None


def test_reading_after_ask_ai_is_counted(tmp_path):
    f = str(make(tmp_path, "big.py", 900))
    assert after_ask_report(tmp_path) is None
    read = call("Read", file_path=f, offset=1, limit=30)
    guard(tmp_path, read)                                   # before any question: not counted
    guard(tmp_path, call(TS + "ask_ai", question="x"))
    guard(tmp_path, read)
    guard(tmp_path, call("Read", file_path=f, offset=100, limit=10))
    guard(tmp_path, call(TS + "ask_ai", question="y"))
    guard(tmp_path, call(TS + "summarize_file", path=f))    # another reader took over
    guard(tmp_path, call("Read", file_path=f, offset=200, limit=10))
    assert after_ask_report(tmp_path) == {"days": 7, "questions": 2, "then_read_by_hand": 1, "lines_read": 40,
                                          "lines_per_question": 20,
                                          "last_questions_read_after": [{"question": "x", "then_read": f}]}


def test_read_lines_follows_the_range_rule(tmp_path):
    f = str(make(tmp_path, "big.py", 900))
    assert denied(guard(tmp_path, call(TS + "read_lines", path=f, start=1, count=400)))


def test_stuck_answers_lose_their_repeats():
    from inferni_token_saver.summarize import drop_repeats
    line = "* A Bash command that was previously turned down"
    assert drop_repeats(f"{line} [L1]\n{line} [L2]\n* other") == f"{line} [L1]\n* other"
