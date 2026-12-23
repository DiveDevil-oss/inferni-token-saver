"""Local-model helpers: gist on cut output, answer cache, ask_output, find_code, review_diff, draft, file maps,
handoff writer, fast model."""
import json
import shutil
import subprocess

import httpx
import pytest
from conftest import FakeOllama
from test_server import call, data

from inferni_token_saver.cache import AnswerCache
from inferni_token_saver.config import Config, load_config
from inferni_token_saver.guard import make_mapper, read_guard
from inferni_token_saver.lifecycle import auto_handoff, make_writer
from inferni_token_saver.model import LocalModel, ModelError, fast_model
from inferni_token_saver.squash import make_gist, post_tool


def bash(stdout):
    return {"session_id": "s1", "tool_name": "Bash", "tool_input": {"command": "pytest"},
            "tool_response": {"stdout": stdout, "stderr": "", "interrupted": False, "isImage": False}}


def big_output():
    return "\n".join([f"test_{i} PASSED" for i in range(3000)] + ["E   AssertionError: 1 != 2", "1 failed"])


# ------------------------------------------------------------------ smart squash (gist)

def test_gist_goes_on_top_and_exact_lines_stay(tmp_path):
    asked = []
    out, _b, _a = post_tool(bash(big_output()), tmp_path, 6000,
                            gist=lambda t: asked.append(t) or "1 test failed: assert 1 != 2.")
    text = out["hookSpecificOutput"]["updatedToolOutput"]["stdout"]
    assert text.startswith("[Local model's gist (may be wrong")
    assert "1 test failed" in text and "E   AssertionError: 1 != 2" in text and "lines cut" in text
    assert len(asked) == 1 and len(asked[0]) < 8000


def test_no_gist_when_model_gives_nothing_or_output_not_cut(tmp_path):
    out, _b, _a = post_tool(bash(big_output()), tmp_path, 6000, gist=lambda t: None)
    assert "Local model's gist" not in out["hookSpecificOutput"]["updatedToolOutput"]["stdout"]
    called = []
    small = "\n".join(["x"] * 400 + ["done"])           # folded by clean(), never cut
    post_tool(bash(small), tmp_path, 6000, gist=lambda t: called.append(t))
    assert not called


def test_make_gist_uses_short_timeout_and_survives_errors(model, fake):
    fake.reply = "Ran pytest.\nOne failure."
    assert make_gist(model, 5)("some output") == "Ran pytest. One failure."

    class Broken:
        def chat(self, *a, **k):
            raise ModelError("down")
    assert make_gist(Broken(), 5)("x") is None


def test_gist_model_never_sees_the_squashers_own_notes(tmp_path):
    seen = []

    class Spy:
        def chat(self, system, user, **k):
            seen.append(user)
            return "ok", None
    post_tool(bash(big_output()), tmp_path, 6000, gist=make_gist(Spy(), 5))
    assert len(seen) == 1
    assert "Inferni Token Saver" not in seen[0] and "Whole output" not in seen[0]
    assert "\n...\n" in seen[0] and "E   AssertionError: 1 != 2" in seen[0]


# ------------------------------------------------------------------ fast model (routing)

def test_fast_model_is_used_when_set(tmp_path):
    cfg = Config(roots=[tmp_path], data_dir=tmp_path / "d", fast_model="tiny:1b")
    fake = FakeOllama(models=("gemma4:12b", "tiny:1b"))
    m = fast_model(cfg, client=httpx.Client(transport=httpx.MockTransport(fake.handler)))
    m.chat("s", "u")
    assert fake.bodies[-1]["model"] == "tiny:1b"
    cfg.fast_model = ""
    m = fast_model(cfg, client=httpx.Client(transport=httpx.MockTransport(fake.handler)))
    m.chat("s", "u")
    assert fake.bodies[-1]["model"] == "gemma4:12b"


def test_auto_main_model_skips_the_fast_model(tmp_path):
    cfg = Config(roots=[tmp_path], data_dir=tmp_path / "d", fast_model="tiny:1b")
    fake = FakeOllama(models=("tiny:1b", "gemma4:12b"))  # Ollama lists the newest pull first
    LocalModel(cfg, client=httpx.Client(transport=httpx.MockTransport(fake.handler))).chat("s", "u")
    assert fake.bodies[-1]["model"] == "gemma4:12b"


def test_new_settings_load(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('fast_model = "tiny:1b"\nsmart_squash = false\nsmart_squash_seconds = 4\ncache_days = 0\n',
                 encoding="utf-8")
    cfg = load_config(p)
    assert (cfg.fast_model, cfg.smart_squash, cfg.smart_squash_seconds, cfg.cache_days) == ("tiny:1b", False, 4, 0)


# ------------------------------------------------------------------ answer cache

def test_same_question_twice_is_answered_from_cache(cfg, model, fake, root):
    (root / "big.txt").write_text("\n".join(f"row {i} value {i * 3}" for i in range(3000)), encoding="utf-8")
    first = data(call(cfg, model, "summarize_file", {"path": str(root / "big.txt")}))
    asked = len(fake.prompts)
    second = data(call(cfg, model, "summarize_file", {"path": str(root / "big.txt")}))
    assert len(fake.prompts) == asked and second.get("cached") and second["summary"] == first["summary"]
    (root / "big.txt").write_text("\n".join(f"row {i} value {i * 7}" for i in range(3000)), encoding="utf-8")
    data(call(cfg, model, "summarize_file", {"path": str(root / "big.txt")}))
    assert len(fake.prompts) > asked          # changed file: asked again


def test_cache_off_and_expiry(tmp_path):
    off = AnswerCache(tmp_path, 0)
    off.put("k", {"a": 1})
    assert off.get("k") is None
    on = AnswerCache(tmp_path, 1)
    on.put("k", {"a": 1})
    assert on.get("k") == {"a": 1}
    import time
    assert on.get("k", now=time.time() + 2 * 86400) is None


# ------------------------------------------------------------------ ask_output

def test_ask_output_only_reads_parked_files(cfg, model, root):
    parked = cfg.data_dir / "parked"
    parked.mkdir(parents=True)
    log = parked / "x.log"
    log.write_text(big_output(), encoding="utf-8")
    out = data(call(cfg, model, "ask_output", {"path": str(log), "question": "which test failed?"}))
    assert out["summary"] == "SHORT SUMMARY"
    (root / "other.txt").write_text("secret-ish", encoding="utf-8")
    bad = call(cfg, model, "ask_output", {"path": str(root / "other.txt")})
    assert bad.is_error and "parked" in bad.content[0].text


# ------------------------------------------------------------------ find_code

def test_find_code_ranks_by_meaning_and_reindexes_only_changes(cfg, model, fake, root):
    (root / "a.py").write_text("def spike():\n    # spike spike spike\n    return 1\n", encoding="utf-8")
    (root / "b.py").write_text("def login():\n    # login login\n    return 2\n", encoding="utf-8")
    out = data(call(cfg, model, "find_code", {"path": str(root), "query": "login"}))
    assert out["results"][0]["file"] == "b.py" and out["results"][0]["lines"] == "1-3"
    assert out["indexed"]["updated_now"] == 2
    again = data(call(cfg, model, "find_code", {"path": str(root), "query": "spike"}))
    assert again["results"][0]["file"] == "a.py" and again["indexed"]["updated_now"] == 0


def test_embedding_models_get_their_own_prefixes(cfg):
    sent = []

    def handler(request):
        if str(request.url).endswith("/api/tags"):
            return httpx.Response(200, json={"models": [{"name": "gemma4:12b"}]})
        if str(request.url).endswith("/api/embed"):
            sent.extend(json.loads(request.content)["input"])
            return httpx.Response(200, json={"embeddings": [[1.0]]})
        raise httpx.ConnectError("closed")
    m = LocalModel(cfg, client=httpx.Client(transport=httpx.MockTransport(handler)))
    m.embed(["a"], "embeddinggemma:latest", query=True)
    m.embed(["a"], "embeddinggemma")
    m.embed(["a"], "some-other-model", query=True)
    assert sent == ["task: search result | query: a", "title: none | text: a", "a"]


def test_lessons_are_embedded_again_after_a_change_of_model(tmp_path):
    from inferni_token_saver.lessons import Lessons
    path = tmp_path / "lessons.jsonl"
    Lessons(path, lambda texts, query=False: [[1.0, 0.0] for _ in texts], "old").add("wrong", "right")
    calls = []

    def new(texts, query=False):
        calls.append(query)
        return [[0.0, 1.0] for _ in texts]
    lessons = Lessons(path, new, "new")
    found = lessons.closest("task")
    assert found[0]["fix"] == "right" and "vector" not in found[0] and "embed_model" not in found[0]
    assert calls == [False, True] and lessons.all()[0]["embed_model"] == "new"
    lessons.closest("task")
    assert calls == [False, True, True]     # only once


def test_find_anything_looks_in_projects_and_handoffs(cfg, model, fake, root, tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".claude" / "projects" / "x" / "memory").mkdir(parents=True)
    (home / ".claude" / "projects" / "x" / "memory" / "m.md").write_text("a memory note about nothing much")
    monkeypatch.setattr("pathlib.Path.home", lambda: home)
    cfg.workspace = root
    (root / "app").mkdir()
    (root / "app" / "a.py").write_text("def spike():\n    # spike spike spike\n    return 1\n")
    (root / "app" / ".env").write_text("login login login login login")
    (cfg.data_dir / "handoffs").mkdir(parents=True)
    (cfg.data_dir / "handoffs" / "h.md").write_text("login login, and password = hunter2hunter2")
    out = data(call(cfg, model, "find_anything", {"query": "login"}))
    first = out["results"][0]
    assert first["from"] == "handoff" and "hunter2" not in first["text"]
    assert not any(r["path"].endswith(".env") for r in out["results"])
    assert any(r["from"] == "memory and rules" for r in out["results"])
    out = data(call(cfg, model, "find_anything", {"query": "spike"}))
    assert out["results"][0]["path"].endswith("a.py") and out["indexed"]["updated_now"] == 0


def test_index_forgets_deleted_files_and_leaves_out_ignored_ones(cfg, model, fake, root):
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root / ".gitignore").write_text("login.json\n")
    (root / "login.json").write_text('{"login": "login login login"}')
    (root / "b.py").write_text("def login():\n    # login login\n    return 2\n")
    names = [r["file"] for r in data(call(cfg, model, "find_code", {"path": str(root), "query": "login"}))["results"]]
    assert "b.py" in names and "login.json" not in names
    (root / "b.py").unlink()
    names = [r["file"] for r in data(call(cfg, model, "find_code", {"path": str(root), "query": "login"}))["results"]]
    assert "b.py" not in names


def test_short_tail_joins_the_chunk_before_it():
    from inferni_token_saver.semantic import CHUNK_LINES, _chunks
    lines = [f"line number {i} with some text" for i in range(CHUNK_LINES + 1)]
    assert [(a, b) for a, b, _ in _chunks(lines)] == [(1, CHUNK_LINES + 1)]
    lines = [f"line number {i} with some text" for i in range(CHUNK_LINES + 15)]
    assert [(a, b) for a, b, _ in _chunks(lines)] == [(1, CHUNK_LINES), (CHUNK_LINES + 1, CHUNK_LINES + 15)]
    assert [(a, b) for a, b, _ in _chunks(["one short file line with text"])] == [(1, 1)]


def test_find_code_says_how_to_get_the_embedding_model(cfg, root):
    def handler(request):
        if str(request.url).endswith("/api/tags"):
            return httpx.Response(200, json={"models": [{"name": "gemma4:12b"}]})
        if str(request.url).endswith("/api/embed"):
            return httpx.Response(404, json={"error": "model not found"})
        raise httpx.ConnectError("closed")
    m = LocalModel(cfg, client=httpx.Client(transport=httpx.MockTransport(handler)))
    (root / "a.py").write_text("print('hello world, this is long enough')\n", encoding="utf-8")
    found = call(cfg, m, "find_code", {"path": str(root), "query": "where does it say hello"})
    assert not found.is_error and "a.py" in found.content[0].text   # found by its words
    assert "ollama pull embeddinggemma" in found.content[0].text


def test_words_and_meaning_are_searched_together(tmp_path):
    from inferni_token_saver.knowledge import KnowledgeDB
    db = KnowledgeDB(tmp_path / "s.db", "1")
    with db.open() as con:
        db.put(con, "P", "a.py", 1.0, [(1, 9, "def readGuard(): stop", [1.0, 0.0])])
        db.put(con, "P", "b.py", 1.0, [(1, 9, "colours of the page", [0.0, 1.0])])
        db.put(con, "P", "c.py", 1.0, [(1, 9, "only words, no vector: parrot", None)])
        assert db.find(con, ["P"], "where is the read guard?", None, 5)[0][2] == "a.py"
        assert db.find(con, ["P"], "xyz", [0.0, 1.0], 5)[0][2] == "b.py"
        assert [r[2] for r in db.find(con, ["P"], "parrot", [1.0, 0.0], 1)] == ["c.py"]
        assert db.find(con, ["Other"], "parrot", None, 5) == []
        assert db.find(con, ["P"], '" OR * the', None, 5) == []     # nothing to look for, and no broken search
        db.put(con, "P", "c.py", 2.0, [(1, 9, "changed", None)])
        assert db.find(con, ["P"], "parrot", None, 5) == []
        db.forget(con, "P", ["a.py"])
        assert db.find(con, ["P"], "guard", None, 5) == []


def test_long_lines_are_indexed_whole_and_number_tables_are_not():
    from inferni_token_saver.semantic import CHUNK_CHARS, _chunks
    found = _chunks(["word " * 1000 + "parrot"])
    assert "parrot" in found[-1][2] and all(len(t) <= CHUNK_CHARS and (a, b) == (1, 1) for a, b, t in found)
    assert _chunks(["0.5, 12, 7, " * 100]) == []


# ------------------------------------------------------------------ review_diff and draft

def git_repo(root):
    if not shutil.which("git"):
        pytest.skip("git not installed")
    run = lambda *a: subprocess.run(["git", "-C", str(root), *a], check=True, capture_output=True)  # noqa: E731
    run("init", "-q")
    run("config", "user.email", "t@example.com")
    run("config", "user.name", "t")
    (root / "m.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    run("add", ".")
    run("commit", "-qm", "first")
    (root / "m.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")


def test_review_diff_and_draft(cfg, model, fake, root):
    git_repo(root)
    fake.reply = "- add() now subtracts [L7]"
    out = data(call(cfg, model, "review_diff", {"path": str(root)}))
    assert "subtracts" in out["findings"] and "pre-check" in out["note"]
    assert "return a - b" in fake.prompts[-1]
    asked = len(fake.prompts)
    assert data(call(cfg, model, "review_diff", {"path": str(root)})).get("cached")
    assert len(fake.prompts) == asked
    bad = call(cfg, model, "review_diff", {"path": str(root), "against": "--output=x"})
    assert bad.is_error
    fake.reply = "Fix add() to subtract"
    d = data(call(cfg, model, "draft", {"task": "commit message", "git_folder": str(root)}))
    assert d["draft"] == "Fix add() to subtract" and "return a - b" in fake.prompts[-1]
    assert call(cfg, model, "draft", {"task": "x"}).is_error


# ------------------------------------------------------------------ read guard map

def test_guard_adds_local_map_for_files_without_outline(tmp_path, model, fake):
    f = tmp_path / "notes.txt"
    f.write_text("\n".join(f"plain line {i}" for i in range(500)), encoding="utf-8")
    fake.reply = "1-250  first half of the notes\n251-500  second half\nchatty extra line"
    mapper = make_mapper(model, AnswerCache(tmp_path / "cache", 7), 5)
    hook = {"session_id": "s", "tool_name": "Read", "tool_input": {"file_path": str(f)}, "cwd": "."}
    out = read_guard(hook, tmp_path / "g", 200, 8000, mapper=mapper)
    reason = out["hookSpecificOutput"]["permissionDecisionReason"]
    assert "1-250  first half" in reason and "chatty" not in reason
    asked = len(fake.prompts)
    assert "first half" in mapper(f) and len(fake.prompts) == asked      # cached


# ------------------------------------------------------------------ handoff writer

def test_auto_handoff_with_local_model_note(tmp_path, model, fake):
    t = tmp_path / "t.jsonl"
    t.write_text(json.dumps({"type": "user", "message": {"content": "fix the spike timer"}}) + "\n"
                 + json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "Done."}]}})
                 + "\n", encoding="utf-8")
    fake.reply = "Where we got to:\n- spike timer fixed\nNext:\n- test it"
    saved = auto_handoff({"transcript_path": str(t), "cwd": "C:/p/Lab", "session_id": "abc"}, tmp_path / "h",
                         "test", writer=make_writer(model, 5))
    text = (tmp_path / "h" / (saved["saved"] + ".md")).read_text(encoding="utf-8")
    assert "spike timer fixed" in text and "fix the spike timer" in text


def test_notes_of_chats_without_a_folder_count_and_copies_show_once(tmp_path):
    from inferni_token_saver.knowledge import all_sources
    for folder, name, text in (("E--Home", "zoom.md", "75%"), ("C--Home", "zoom.md", "75%"),
                               ("A-scratch-workspaces-1", "zoom.md", "75%"),
                               ("A-scratch-workspaces-1", "restart.md", "restart is fine")):
        memory = tmp_path / "projects" / folder / "memory"
        memory.mkdir(parents=True, exist_ok=True)
        (memory / name).write_text(text)
    notes = all_sources(None, tmp_path / "data", tmp_path)[0].only
    assert [(p.parent.parent.name, p.name) for p in notes] == [("C--Home", "zoom.md"),
                                                              ("A-scratch-workspaces-1", "restart.md")]
