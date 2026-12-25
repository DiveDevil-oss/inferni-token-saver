"""--cost: what the chats really cost, by week, model and part."""
import json
from datetime import UTC, datetime

import pytest

from inferni_token_saver.cost import DAY, cost_report, format_cost, price

NOW = 1_800_000_000.0


def reply(key, days_ago, model="claude-opus-5-6", read=0, write=0, out=0, tool=None):
    stamp = datetime.fromtimestamp(NOW - days_ago * DAY, UTC).isoformat().replace("+00:00", "Z")
    content = [{"type": "tool_use", "id": "t" + key, "name": tool}] if tool else []
    return {"type": "assistant", "timestamp": stamp, "message": {
        "id": key, "model": model, "content": content,
        "usage": {"input_tokens": 0, "cache_read_input_tokens": read, "cache_creation_input_tokens": write,
                  "output_tokens": out, "cache_creation": {"ephemeral_1h_input_tokens": write}}}}


def result(key, text):
    block = {"type": "tool_result", "tool_use_id": "t" + key, "content": text}
    return {"type": "user", "message": {"content": [block]}}


def save(root, name, *entries):
    path = root / "project" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(e) for e in entries), encoding="utf-8")
    import os
    os.utime(path, (NOW, NOW))


def test_cost_by_week_model_and_part(tmp_path):
    save(tmp_path, "a.jsonl",
         reply("1", 1, write=100_000, out=1000, tool="mcp__claude-in-chrome__browser_batch"),
         reply("1", 1, write=100_000, out=1000),              # the same reply on two lines counts once
         result("1", "x" * 40_000),                           # 10,000 tokens
         reply("2", 1, read=100_000, write=10_000),
         reply("3", 1, read=110_000))
    save(tmp_path, "b.jsonl", reply("9", 10, model="claude-sonnet-5-6", write=100_000))
    r = cost_report(tmp_path, now=NOW)
    # writes 110,000 x $8, output 1,000 x $20, reads 210,000 x $0.20, per million
    assert r["now"]["cost"] == pytest.approx(.88 + .02 + .042, abs=.005)
    assert (r["now"]["chats"], r["now"]["replies"], r["now"]["usual_chat_start"]) == (1, 3, 100_000)
    assert r["now"]["share_by_part"]["chat start"] == pytest.approx(100 * .84 / .942, abs=.1)
    assert r["now"]["share_by_part"]["browser"] == pytest.approx(100 * .082 / .942, abs=.1)
    assert r["before"]["cost"] == pytest.approx(.4)
    assert r["before"]["share_by_model"] == {"claude-sonnet-5-6": 100}
    assert "before that" in format_cost(r)


def test_a_forked_chat_does_not_count_twice(tmp_path):
    save(tmp_path, "a.jsonl", reply("1", 1, write=1000))
    save(tmp_path, "b.jsonl", reply("1", 1, write=1000), reply("2", 1, read=1000))
    assert cost_report(tmp_path, now=NOW)["now"]["replies"] == 2


def test_prices_and_nothing_to_report(tmp_path):
    assert price("claude-haiku-5-5", 150_000)[0][0] == .50
    assert price("claude-haiku-4-5-20251001") == ((1, .10, 5), True)
    assert price("claude-sonnet-9") == ((2, .10, 10), False)
    assert cost_report(tmp_path, now=NOW) is None
    save(tmp_path, "a.jsonl", reply("1", 1, model="claude-opus-9", write=1000))
    r = cost_report(tmp_path, now=NOW)
    assert r["before"] is None and "claude-opus-9" in format_cost(r)
