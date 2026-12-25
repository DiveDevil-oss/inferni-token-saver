"""Screenshots: repeats become a line of text, full-size ones get smaller, asked-for detail stays."""
import base64
import io
import json
import os
import subprocess
import sys

import pytest

from inferni_token_saver.extract import image_size
from inferni_token_saver.screens import forget, shrink_screens, trim_tabs

Image = pytest.importorskip("PIL.Image")
CHROME = "mcp__claude-in-chrome__"


def pic(color="red", size=(1568, 558), kind="JPEG"):
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, kind)
    return {"type": "image", "source": {"type": "base64", "media_type": f"image/{kind.lower()}",
                                        "data": base64.b64encode(out.getvalue()).decode()}}


def shot(*blocks, session="s", agent=None, **args):
    return {"tool_name": CHROME + "computer", "tool_input": {"action": "screenshot", **args},
            "tool_response": list(blocks), "session_id": session, "agent_id": agent}


def batch(inputs, *blocks):
    return {"tool_name": CHROME + "browser_batch", "session_id": "s", "tool_response": list(blocks),
            "tool_input": {"actions": [{"name": "computer", "input": i} for i in inputs]}}


def result(out):
    return out[0]["hookSpecificOutput"]["updatedToolOutput"]


def test_full_size_screenshot_gets_smaller_with_a_note(tmp_path):
    out = shrink_screens(shot({"type": "text", "text": "ok"}, pic()), tmp_path, 1100)
    text, small, note = result(out)
    assert text["text"] == "ok"
    assert image_size(base64.b64decode(small["source"]["data"])) == (1100, 391)
    assert "1568x558" in note["text"] and "1.43" in note["text"]
    assert out[2] < out[1]


def test_same_picture_again_is_one_line_until_the_chat_is_summarized(tmp_path):
    shrink_screens(shot(pic()), tmp_path, 1100)
    assert "same picture" in result(shrink_screens(shot(pic()), tmp_path, 1100))[0]["text"]
    assert result(shrink_screens(shot(pic(), agent="a1"), tmp_path, 1100))[0]["type"] == "image"
    forget(tmp_path, shot())
    assert result(shrink_screens(shot(pic()), tmp_path, 1100))[0]["type"] == "image"
    assert result(shrink_screens(shot(pic("blue")), tmp_path, 1100))[0]["type"] == "image"


def test_a_scale_that_was_asked_for_is_left_alone(tmp_path):
    shrink_screens(shot(pic()), tmp_path, 1100)
    assert shrink_screens(shot(pic(), scale=1), tmp_path, 1100)[0] is None


def test_small_pictures_zooms_and_other_tools_are_left_alone(tmp_path):
    assert shrink_screens(shot(pic(size=(784, 372))), tmp_path, 1100)[0] is None
    assert shrink_screens(shot(pic("blue"), action="zoom"), tmp_path, 1100)[0] is None
    assert shrink_screens(shot(pic("green")), tmp_path, 0)[0] is None
    assert shrink_screens({"tool_name": "Read", "tool_response": [pic()]}, tmp_path, 1100)[0] is None


def test_batch_matches_each_picture_to_its_call(tmp_path):
    calls = [{"action": "left_click"}, {"action": "screenshot"}, {"action": "zoom"}]
    new = result(shrink_screens(batch(calls, pic("red"), pic("blue")), tmp_path, 1100))
    sizes = [image_size(base64.b64decode(b["source"]["data"]))[0] for b in new if b["type"] == "image"]
    assert sizes == [1100, 1568]
    # One picture missing (a step failed): nothing gets smaller
    assert shrink_screens(batch(calls, pic("green")), tmp_path, 1100)[0] is None


def test_hook_reads_and_keeps_utf8(tmp_path):
    data = shot({"type": "text", "text": "• tab → page"}, pic())
    env = {**os.environ, "INFERNI_TS_DATA_DIR": str(tmp_path)}
    env.pop("PYTHONUTF8", None)
    env.pop("PYTHONIOENCODING", None)
    done = subprocess.run([sys.executable, "-m", "inferni_token_saver", "--post-tool"], env=env, timeout=60,
                          input=json.dumps(data, ensure_ascii=False).encode(), capture_output=True)
    out = json.loads(done.stdout)["hookSpecificOutput"]["updatedToolOutput"]
    assert out[0]["text"] == "• tab → page"


def test_an_unchanged_tab_list_is_one_line(tmp_path):
    tabs = 'Tab Context:\n- Available tabs:\n  tabId 1: "Page" ("http://localhost/")'
    first = {"type": "text", "text": "clicked\n\n" + tabs}
    typed = {"type": "text", "text": "typed\n\n" + tabs}
    new, saved = trim_tabs(batch([], first, typed), tmp_path)
    assert new == [first, {"type": "text", "text": "typed\n\nTab Context: unchanged."}] and saved > 0
    assert trim_tabs(batch([], typed), tmp_path)[0][0]["text"].endswith("unchanged.")
    moved = {"type": "text", "text": "clicked\n\n" + tabs.replace("Page", "Other")}
    assert trim_tabs(batch([], moved), tmp_path) == (None, 0)
    forget(tmp_path, batch([]))
    assert trim_tabs(batch([], moved), tmp_path) == (None, 0)
    assert trim_tabs({"tool_name": "Bash", "tool_response": [typed]}, tmp_path) == (None, 0)
