"""Automatic handoffs: one up-to-date note per piece of work, and reminders when a session gets busy."""
import os

import anyio
from mcp.client import Client
from test_server import call, data

from inferni_token_saver.config import Config
from inferni_token_saver.notes import KEEP_AUTO, KEEP_HANDOFFS, Activity, Handoffs
from inferni_token_saver.server import build_server

DAY = 86400


def test_saving_under_the_same_title_updates_the_note(tmp_path):
    h = Handoffs(tmp_path)
    first = h.save("Token saver 0.4", "Started.", now=1_800_000_000)
    second = h.save("Token saver 0.4", "Handoffs done.", next_steps="Docs", now=1_800_000_000 + 3600)
    assert not first["updated"] and second["updated"] and first["saved"] == second["saved"]
    assert len(h.list()) == 1
    note = h.load("latest")["handoff"]
    assert "Handoffs done." in note and "Started." not in note and ", updated " in note


def test_an_old_note_is_not_overwritten(tmp_path):
    h = Handoffs(tmp_path)
    h.save("Bot fixes", "Old work.", now=1_800_000_000)
    again = h.save("Bot fixes", "New work.", now=1_800_000_000 + 8 * DAY)
    assert not again["updated"] and len(h.list()) == 2


def test_latest_means_most_recently_updated(tmp_path):
    h = Handoffs(tmp_path)
    h.save("First job", "a", now=1_800_000_000)
    h.save("Second job", "b", now=1_800_000_000 + 60)
    h.save("First job", "a, more", now=1_800_000_000 + 120)
    assert h.load("latest")["handoff"].startswith("# First job")


def test_old_notes_are_trimmed(tmp_path):
    h = Handoffs(tmp_path)
    for i in range(KEEP_HANDOFFS + 5):
        h.save(f"Job {i}", "x", now=1_800_000_000 + i * 60)
    names = [n["title"] for n in h.list(limit=500)]
    assert len(names) == KEEP_HANDOFFS and "Job 0" not in names and f"Job {KEEP_HANDOFFS + 4}" in names


def test_auto_notes_never_push_out_saved_ones(tmp_path):
    h = Handoffs(tmp_path)
    h.save("Review findings", "keep me", now=1_800_000_000)
    for i in range(KEEP_AUTO + 30):
        h.save(f"auto Lab {i:08x}", "x", now=1_800_000_100 + i * 60)
    titles = [n["title"] for n in h.list(limit=500)]
    assert "Review findings" in titles
    assert sum(t.startswith("auto ") for t in titles) == KEEP_AUTO
    assert f"auto Lab {KEEP_AUTO + 29:08x}" in titles and "auto Lab 00000000" not in titles


def test_reminders_come_at_the_limit_and_then_at_twice_it():
    a = Activity(after_calls=3, after_tokens=10_000)
    got = [a.note(10, now=1000 + i) for i in range(7)]
    assert [g is not None for g in got] == [False, False, True, False, False, True, False]


def test_big_results_bring_the_reminder_sooner():
    a = Activity(after_calls=100, after_tokens=5000)
    assert a.note(3000, now=1) is None and "save_handoff" in a.note(3000, now=2)


def test_a_long_pause_starts_the_count_again():
    a = Activity(after_calls=2, after_tokens=10_000)
    a.note(10, now=1000)
    assert a.note(10, now=1000 + Activity.IDLE_RESET_S + 1) is None    # a new chat, most likely


def test_results_carry_the_reminder_and_saving_a_handoff_resets_it(root, tmp_path):
    cfg = Config(roots=[root], data_dir=tmp_path / "d", check_answers=False, handoff_after_calls=3)
    (root / "a.txt").write_text("hello\n")

    async def run():
        async with Client(build_server(cfg)) as c:
            results = [await c.call_tool("file_info", {"path": str(root / "a.txt")}) for _ in range(3)]
            await c.call_tool("save_handoff", {"title": "Work", "summary": "Done so far."})
            after = await c.call_tool("file_info", {"path": str(root / "a.txt")})
            return [r.structured_content for r in results], after.structured_content
    results, after = anyio.run(run)
    assert "handoff_due" not in results[0] and "handoff_due" in results[2]
    assert "handoff_due" not in after


def test_auto_handoff_can_be_switched_off(root, tmp_path, model):
    cfg = Config(roots=[root], data_dir=tmp_path / "d", auto_handoff=False, handoff_after_calls=1)
    (root / "a.txt").write_text("hello\n")
    assert "handoff_due" not in data(call(cfg, model, "file_info", {"path": str(root / "a.txt")}))

    async def instructions(c):
        async with Client(build_server(c, model)) as client:
            return client.instructions
    assert "Automatic handoffs" not in anyio.run(instructions, cfg)
    on = Config(roots=[root], data_dir=tmp_path / "d")
    assert "Automatic handoffs" in anyio.run(instructions, on)


def test_handoff_files_keep_their_save_time(tmp_path):
    h = Handoffs(tmp_path)
    out = h.save("Timed", "x", now=1_800_000_000)
    assert abs(os.stat(out["file"]).st_mtime - 1_800_000_000) < 2


def test_search_files_saving_baseline_is_capped_per_file(root, tmp_path, model):
    cfg = Config(roots=[root], data_dir=tmp_path / "d")
    (root / "big.txt").write_text("needle\n" + "filler line of text\n" * 20000)   # about 100k tokens whole
    out = data(call(cfg, model, "search_files", {"path": str(root / "big.txt"), "query": "needle"}))
    assert 0 < out["savings"]["this_call"] <= 4000
