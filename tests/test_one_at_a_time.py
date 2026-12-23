"""One local AI job at a time, also between programs."""
import json
import subprocess
import sys
import threading
import time

import httpx
import pytest

from inferni_token_saver import assistant as assistant_module
from inferni_token_saver.assistant import Assistant
from inferni_token_saver.model import LocalModel, ModelError
from inferni_token_saver.oneatatime import Turn

HOLD = """
import sys, time
from pathlib import Path
from inferni_token_saver.oneatatime import Turn
t = Turn(Path(sys.argv[1]))
assert t.enter(5)
print("held", flush=True)
time.sleep(60)
"""


def test_second_turn_waits_for_the_first(tmp_path):
    first, second = Turn(tmp_path), Turn(tmp_path)
    assert first.enter(0)
    assert not second.enter(0.1)
    first.leave()
    assert second.enter(1)
    second.leave()


def test_another_program_is_waited_for_and_a_killed_one_frees_its_turn(tmp_path):
    other = subprocess.Popen([sys.executable, "-c", HOLD, str(tmp_path)], stdout=subprocess.PIPE, text=True)
    turn = Turn(tmp_path)
    try:
        assert other.stdout.readline().strip() == "held"
        assert not turn.enter(0.2)
        other.kill()
        assert turn.enter(5)
    finally:
        other.kill()
        other.wait()
        other.stdout.close()
        turn.leave()


def test_no_lock_file_possible_means_no_queue(tmp_path):
    (tmp_path / "file").write_text("x")
    turn = Turn(tmp_path / "file" / "folder")     # a folder can't be made inside a file
    assert turn.enter(0)
    turn.leave()


def test_chat_and_embed_never_overlap(cfg, fake):
    busy, most = 0, 0
    guard = threading.Lock()

    def slow(request):
        nonlocal busy, most
        if request.method == "GET":
            return fake.handler(request)
        with guard:
            busy += 1
            most = max(most, busy)
        time.sleep(0.05)
        with guard:
            busy -= 1
        return fake.handler(request)

    def client():
        return httpx.Client(transport=httpx.MockTransport(slow))

    jobs = [lambda: LocalModel(cfg, client=client()).chat("s", "u"),
            lambda: LocalModel(cfg, client=client()).embed(["guard"], "embeddinggemma-2")] * 3
    threads = [threading.Thread(target=j) for j in jobs]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(fake.prompts) == 3 and fake.embeds == 3
    assert most == 1


def test_a_hook_gives_up_in_its_own_time(cfg, model, fake):
    other = Turn(cfg.data_dir)
    assert other.enter(0)
    try:
        with pytest.raises(ModelError, match="busy with another job"):
            model.chat("s", "u", timeout=0.2)
    finally:
        other.leave()
    assert fake.prompts == []
    assert model.chat("s", "u", timeout=5)[0] == "SHORT SUMMARY"


def test_inferni_ai_says_it_is_waiting_and_then_answers(cfg, model, monkeypatch):
    monkeypatch.setattr(assistant_module, "WAIT_NOTE_S", 0.1)

    def handler(_request):
        return httpx.Response(200, text=json.dumps({"message": {"content": "Hello"}, "done": True}) + "\n")

    helper = Assistant(cfg, model, client=httpx.Client(transport=httpx.MockTransport(handler)))
    other = Turn(cfg.data_dir)
    assert other.enter(0)
    parts = helper.answer([{"role": "user", "content": "hi"}])
    assert next(parts) == {"waiting": True}
    other.leave()
    rest = list(parts)
    assert {"text": "Hello"} in rest
    free = Turn(cfg.data_dir)
    assert free.enter(0)      # the turn was given back
    free.leave()
