"""Brace / path globs in searches, and the chat-cost new-chat reminder."""
import json

from inferni_token_saver.context import chat_cost, context_reminder
from inferni_token_saver.files import expand_braces


def test_expand_braces():
    assert expand_braces("*.py") == ["*.py"]
    assert expand_braces("{a,b}.js") == ["a.js", "b.js"]
    assert sorted(expand_braces("*.{js,{ts,tsx}}")) == ["*.js", "*.ts", "*.tsx"]


def test_search_with_braces_and_folders(tmp_path):
    from inferni_token_saver.files import Files
    (tmp_path / "sim" / "public").mkdir(parents=True)
    (tmp_path / "sim" / "server.js").write_text("needle\n")
    (tmp_path / "sim" / "public" / "app.js").write_text("needle\n")
    (tmp_path / "sim" / "public" / "index.html").write_text("needle\n")
    f = Files([tmp_path])

    def hits(glob):
        found = f.search(str(tmp_path), "needle", glob=glob)["matches"]
        return sorted(m["file"].replace("\\", "/") for m in found)

    assert hits("{server.js,index.html}") == ["sim/public/index.html", "sim/server.js"]
    assert hits("sim/public/*.js") == ["sim/public/app.js"]
    assert hits("**/*.html") == ["sim/public/index.html"]


def _transcript(path, contexts):
    with path.open("w", encoding="utf-8") as f:
        for i, ctx in enumerate(contexts):
            usage = {"input_tokens": 10, "cache_creation_input_tokens": 0, "cache_read_input_tokens": ctx - 10,
                     "output_tokens": 50}
            line = {"type": "assistant", "message": {"id": f"m{i}", "usage": usage, "content": []}}
            f.write(json.dumps(line) + "\n")
            f.write(json.dumps(line) + "\n")  # the same reply logged twice (one line per content block) counts once
        side = {"id": "sub", "usage": {"cache_read_input_tokens": 10**9}}
        f.write(json.dumps({"type": "assistant", "isSidechain": True, "message": side}) + "\n")


def test_chat_cost(tmp_path):
    t = tmp_path / "chat.jsonl"
    _transcript(t, [1000, 2000, 3000])
    assert chat_cost(t) == (3, 6000)


def test_cost_reminder_once_per_budget(tmp_path):
    t = tmp_path / "chat.jsonl"
    state = tmp_path / "state"
    hook = {"transcript_path": str(t)}
    _transcript(t, [50_000] * 30)          # 1.5M processed, context 5% full
    assert context_reminder(hook, 1_000_000, 85, budget=2_000_000, state_dir=state) is None
    _transcript(t, [50_000] * 50)          # 2.5M: first reminder
    out = context_reminder(hook, 1_000_000, 85, budget=2_000_000, state_dir=state)
    assert "start_session" in out["hookSpecificOutput"]["additionalContext"]
    assert context_reminder(hook, 1_000_000, 85, budget=2_000_000, state_dir=state) is None   # not again
    _transcript(t, [50_000] * 90)          # 4.5M: next step
    assert context_reminder(hook, 1_000_000, 85, budget=2_000_000, state_dir=state) is not None
    assert context_reminder(hook, 1_000_000, 85, budget=0, state_dir=tmp_path / "s2") is None  # off
