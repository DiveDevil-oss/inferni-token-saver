"""Inferni AI: looking things up, what it may not see, the chat for the page, ask_ai, the note at the usage limit."""
import errno
import http.client
import json
import subprocess
import threading

import httpx
import pytest
from test_server import call, data

from inferni_token_saver import chatserver, config
from inferni_token_saver.assistant import NOTES_MOST, REDACTED, Assistant, private, with_places
from inferni_token_saver.lifecycle import limit_reached

KEY = "Zx9" + "aB3dE5fG7h" * 4


def says(text, **more):
    return [{"message": {"content": text}}, {"message": {}, "done": True, "done_reason": "stop", **more}]


def wants(name, **args):
    return [{"message": {"tool_calls": [{"function": {"name": name, "arguments": args}}]}},
            {"message": {}, "done": True}]


@pytest.fixture
def ai(cfg, model, fake, root, tmp_path):
    """An assistant whose model gives the replies in ai.replies, one per round."""
    cfg.workspace = root
    project = root / "Lab"
    project.mkdir()
    (project / "a.py").write_text("# login\nport = 8765\nhost = '192.168.7.9'\n"
                                  f"DISCORD_TOKEN = 'abcdefgh1234'\nx = '{KEY}'\n")
    (project / "own.local.json").write_text('{"login": "own"}')
    (project / ".gitignore").write_text("own.local.json\n")
    (project / ".env").write_text("A=1")
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    (tmp_path / "outside.py").write_text("login = 1")
    replies, asked = [], []

    def handler(request):
        if not str(request.url).endswith("/api/chat"):
            return fake.handler(request)
        asked.append(json.loads(request.content))
        reply = replies.pop(0)
        if isinstance(reply, int):
            return httpx.Response(reply)
        return httpx.Response(200, text="\n".join(json.dumps(x) for x in reply))
    one = Assistant(cfg, model, httpx.Client(transport=httpx.MockTransport(handler)), tmp_path / "claude")
    one.replies, one.asked = replies, asked
    return one


def ask(ai, *replies, **more):
    ai.replies[:] = replies
    return list(ai.answer([{"role": "user", "content": "hi"}], **more))


def test_plain_answer_needs_no_look_up(ai):
    assert ask(ai, says("hello")) == [{"text": "hello"}, {"done": True, "cut": False}]


def test_looks_up_and_names_its_places(ai):
    parts = ask(ai, wants("search", question="login"), says("8765"))
    assert parts[0] == {"looking": "search: login"}
    assert parts[-2]["sources"][0].startswith("Lab/a.py 1-")
    told = ai.asked[1]["messages"][-1]
    assert told["role"] == "tool" and "8765" in told["content"]
    for secret in ("192.168.7.9", "abcdefgh1234", KEY, "own.local"):
        assert secret not in json.dumps(ai.asked)


def test_reads_only_what_search_covers(ai, root, tmp_path):
    lab = root / "Lab"
    assert "8765" in ai.look("read", {"path": str(lab / "a.py")}, {})
    for path in (lab / ".env", lab / "own.local.json", tmp_path / "outside.py", lab / ".." / ".." / "outside.py",
                 lab / "none.py", lab, lab / ".git" / "config"):
        assert "can't be opened" in ai.look("read", {"path": str(path)}, {}), path
    text = ai.look("read", {"path": str(lab / "a.py"), "start": "x"}, {})
    assert REDACTED in text and "192.168" not in text and KEY not in text


def test_strange_calls_do_no_harm(ai):
    for name, args in (("read", {}), ("search", {}), ("run", {"x": 1}), ("changes", {"project": "../.."}),
                       ("handoffs", {"name": "../../x"}), ("projects", {"project": "none"})):
        assert isinstance(ai.look(name, args, {}), str)
    parts = ask(ai, [{"message": {"tool_calls": [{"function": {"name": "read", "arguments": "x"}}, {}] * 3}},
                     {"message": {}, "done": True}], says("ok"))
    assert {"text": "ok"} in parts
    assert [m["role"] for m in ai.asked[1]["messages"]].count("tool") == 6


def test_stops_looking_after_a_while(ai):
    parts = ask(ai, *[wants("projects")] * 6, says("done"))
    assert parts[-1]["done"] and "tools" in ai.asked[5] and "tools" not in ai.asked[6]


@pytest.mark.parametrize("text", ["10.0.0.5", "http://100.101.102.103:8781", "a.b@example.com", "main.tail1234.ts.net",
                                  "00:1A:2b:3c:4d:5e", "fd7a:115c:a1e0::1", KEY, "0123456789abcdef" * 2])
def test_private_hides(text):
    assert REDACTED in private(f"see {text} here")


@pytest.mark.parametrize("text", ["version 3.6.0", "127.0.0.1:8783", "at 16:05:33", "2026-12-22 10:04", "a6dc32c",
                                  "test_find_anything_looks_in_projects_and_handoffs", "std::vector", "1-40, 41-80"])
def test_private_leaves_normal_text(text):
    assert private(text) == text


def test_chat_waits_for_an_address_that_is_not_there_yet(monkeypatch):
    tries = [OSError(errno.EADDRNOTAVAIL, "no such address yet")] * 2 + ["server"]

    def make(*args):
        one = tries.pop(0)
        if isinstance(one, OSError):
            raise one
        return one
    monkeypatch.setattr(chatserver, "make_server", make)
    assert chatserver.make_server_when_ready(None, "100.64.0.1", pause=0) == "server"
    tries[:] = [OSError(errno.EADDRINUSE, "taken")]
    with pytest.raises(OSError, match="taken"):
        chatserver.make_server_when_ready(None, "100.64.0.1", pause=0)


@pytest.fixture
def page(ai):
    server = chatserver.make_server(ai, port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def send(body, path="/api/chat", kind="application/json"):
        connection = http.client.HTTPConnection(*server.server_address, timeout=10)
        connection.request("POST", path, body if isinstance(body, bytes) else json.dumps(body), {"Content-Type": kind})
        answer = connection.getresponse()
        lines = [json.loads(x) for x in answer.read().splitlines()]
        connection.close()
        return answer.status, lines
    send.handler = server.RequestHandlerClass
    yield send
    server.shutdown()
    server.server_close()


HELLO = {"messages": [{"role": "user", "content": "hi"}]}


def test_page_gets_the_answer_in_parts(ai, page):
    ai.replies[:] = [says("a")]
    assert page(HELLO | {"think": True, "model": "other"}) == (200, [{"text": "a"}, {"done": True, "cut": False}])
    assert ai.asked[0]["think"] is True and ai.asked[0]["model"] == "gemma4:12b"


def test_page_refuses_wrong_requests(ai, page):
    for body in (b"no", b"\xff\xfe", [], {}, {"messages": ["x"]}, {"messages": [{"role": "system", "content": "x"}]},
                 {"messages": [{"role": "tool", "content": "x"}]}, {"messages": [{"role": "user", "content": " "}]}):
        assert page(body)[0] == 400, body
    assert page(HELLO, kind="text/plain")[0] == 415
    assert page(HELLO, path="/x")[0] == 404
    page.handler.allow = frozenset({"192.0.2.1"})
    assert page(HELLO)[0] == 403
    assert ai.asked == []


def test_page_says_when_the_model_is_off_and_recovers(ai, page):
    ai.replies[:] = [500]
    assert "error" in page(HELLO)[1][-1]
    ai.replies[:] = [says("a")[:1]]
    assert [list(x) for x in page(HELLO)[1]] == [["text"], ["error"]]
    ai.replies[:] = [says("a")]
    assert page(HELLO)[1][-1]["done"]


def test_page_waits_for_its_turn(ai, page, monkeypatch):
    monkeypatch.setattr(chatserver, "WAIT_NOTE_SECONDS", 0.05)
    page.handler.busy.lock.acquire()
    threading.Timer(0.3, page.handler.busy.lock.release).start()
    ai.replies[:] = [says("a")]
    lines = page(HELLO)[1]
    assert lines[0] == {"waiting": True} and lines[-1]["done"]
    page.handler.busy.count = chatserver.MOST_WAITING + 1
    assert page(HELLO)[0] == 503


def test_old_messages_fall_off():
    many = [{"role": r, "content": "x" * 5000} for r in ("user", "assistant") * 3]
    many.append({"role": "user", "content": "last"})
    kept = chatserver.clean({"messages": many}, 12_000)
    assert kept[0]["role"] == "user" and kept[-1]["content"] == "last" and len(kept) == 3


def test_ask_ai_gives_claude_the_answer_only(cfg, model, ai, monkeypatch):
    monkeypatch.setattr("inferni_token_saver.assistant.httpx.Client", lambda **k: ai.client)
    ai.replies[:] = [[{"message": {"content": "Let me look."}}, *wants("read", path="x")], says("Port 8765")]
    out = data(call(cfg, model, "ask_ai", {"question": "login port", "project": "Lab"}))
    assert out["answer"] == "Port 8765" and out["places"]
    assert [m["role"] for m in ai.asked[0]["messages"]] == ["system", "user", "assistant", "tool", "tool"]
    assert "a.py" in ai.asked[0]["messages"][-1]["content"]


def test_ask_ai_remembers_until_a_file_changes(cfg, model, ai, root, monkeypatch):
    monkeypatch.setattr("inferni_token_saver.assistant.httpx.Client", lambda **k: ai.client)
    question = {"question": "login port", "project": "Lab"}
    ai.replies[:] = [says("Port 8765"), says("Port 9999")]
    first = data(call(cfg, model, "ask_ai", question))
    again = data(call(cfg, model, "ask_ai", question))
    assert again["cached"] and "cached" not in first and again["answer"] == first["answer"] and len(ai.asked) == 1
    (root / "Lab" / "a.py").write_text("# login\nport = 9999\n")
    fresh = data(call(cfg, model, "ask_ai", question))
    assert "cached" not in fresh and fresh["answer"] == "Port 9999" and len(ai.asked) == 2


def test_an_answer_cut_short_is_not_remembered(cfg, model, ai, monkeypatch):
    monkeypatch.setattr("inferni_token_saver.assistant.httpx.Client", lambda **k: ai.client)
    cut = [{"message": {"content": "Port 87"}}, {"message": {}, "done": True, "done_reason": "length"}]
    ai.replies[:] = [cut, says("Port 8765")]
    data(call(cfg, model, "ask_ai", {"question": "login port", "project": "Lab"}))
    assert data(call(cfg, model, "ask_ai", {"question": "login port", "project": "Lab"}))["answer"] == "Port 8765"


def test_lines_keep_their_real_place():
    lines = with_places(["E:\\x y\\hub.py (project, changed 2026-12-22):\n12: a\n13: b", "note"])
    assert lines[1:] == ["hub.py:12: a", "hub.py:13: b", "note"]


def test_hidden_keys_do_not_move_the_lines():
    text = "a\n-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----\nb"
    assert private(text).splitlines()[4] == "b" and "abc" not in private(text)


def test_shared_config_goes_first(tmp_path, monkeypatch):
    monkeypatch.setenv(config.ENV_DATA_DIR, str(tmp_path))
    assert config.default_config_path().parent != tmp_path
    (tmp_path / "config.toml").write_text("")
    assert config.default_config_path() == tmp_path / "config.toml"


def test_limit_saves_a_handoff_and_says_it_once(cfg, tmp_path):
    cfg.llm_handoff, cfg.ai_page = False, "https://ai.example"
    chat = tmp_path / "t.jsonl"
    chat.write_text(json.dumps({"type": "user", "message": {"role": "user", "content": "fix the login page"}}) + "\n")
    hook = {"error": "rate_limit", "transcript_path": str(chat), "session_id": "s1", "cwd": str(tmp_path)}
    notes = []
    assert limit_reached(hook, cfg, lambda *a: notes.append(a), now=10_000)
    assert not limit_reached(hook, cfg, lambda *a: notes.append(a), now=10_100)
    assert not limit_reached(hook | {"error": "server_error"}, cfg, lambda *a: notes.append(a), now=99_000)
    assert len(notes) == 1 and "https://ai.example" in notes[0][1]
    saved = list((cfg.data_dir / "handoffs").glob("*.md"))
    assert len(saved) == 1 and "usage ran out" in saved[0].read_text(encoding="utf-8")


# ------------------------------------------------------------ online: the web, live status, pictures, the owner's name
FOUND = [{"title": "Shop", "url": "https://shop.example/pi", "text": "Pi 5"}]


def tools_of(asked):
    return {t["function"]["name"] for t in asked.get("tools", [])}


def test_nothing_online_without_settings_or_for_claude(ai, cfg):
    ask(ai, says("x"), online=True)
    assert not tools_of(ai.asked[0]) & {"web_search", "open_page", "live_status"}
    cfg.web_search, cfg.status_url, cfg.owner_name = "uk-en", "http://hub/api", "Sam"
    ask(ai, says("x"))
    assert not tools_of(ai.asked[1]) & {"web_search", "open_page", "live_status"}
    assert "Sam" not in ai.asked[1]["messages"][0]["content"]
    assert ai.look("web_search", {"question": "x"}, {}) == "No such tool."


def test_knows_the_owner_and_searches(ai, cfg, monkeypatch):
    cfg.web_search, cfg.owner_name = "uk-en", "Sam"
    searched = []
    monkeypatch.setattr("inferni_token_saver.assistant.search_web", lambda q, r: searched.append((q, r)) or FOUND)
    monkeypatch.setattr("inferni_token_saver.web.fetch", lambda url: {"kind": "text", "url": url})
    monkeypatch.setattr("inferni_token_saver.web.page_text", lambda *a: {"text": "a" * 7000 + "costs 300"})
    parts = ask(ai, wants("web_search", question="pi price 192.168.7.9"),
                wants("open_page", url="https://shop.example/pi/", part=2), says("300"), online=True)
    assert "Sam" in ai.asked[0]["messages"][0]["content"]
    assert "192.168" not in searched[0][0] and searched[0][1] == "uk-en"
    page = ai.asked[2]["messages"][-1]["content"]
    assert "part 2 of 2" in page and "costs 300" in page
    assert parts[-2]["sources"] == ["https://shop.example/pi/"]


def test_sums_are_worked_out_for_the_owner_only(ai):
    parts = ask(ai, wants("sum", sum="17 * 23"), wants("sum", sum="open('x')"), says("391"), online=True)
    assert parts[0] == {"looking": "sum: 17 * 23"}
    assert ai.asked[1]["messages"][-1]["content"] == "17 * 23 = 391"
    assert "did not work" in ai.asked[2]["messages"][-1]["content"]
    assert {"sum", "dates", "count"} <= tools_of(ai.asked[0])
    ask(ai, says("x"))
    assert not tools_of(ai.asked[-1]) & {"sum", "dates", "count"}


def test_an_age_without_a_year_is_asked_for_and_no_answer_is_said(ai):
    parts = ask(ai, wants("age", born="14 March"), says(""), online=True)
    assert "ask the owner which year" in ai.asked[1]["messages"][-1]["content"]
    assert any("not sure" in p.get("text", "") for p in parts)


@pytest.mark.parametrize("asked, real", [("born 14 March, how old am I?", False),
                                         ("born 14/3/82, how old am I?", True),
                                         ("born 14 March 1982, how old am I?", True)])
def test_a_made_up_year_of_birth_is_turned_down(ai, asked, real):
    ai.replies[:] = [wants("age", born="1982-03-14"), says("x")]
    list(ai.answer([{"role": "user", "content": asked}], online=True))
    found = ai.asked[1]["messages"][-1]["content"]
    assert ("Age now" in found) is real and ("nobody said 1982" in found) is not real


def test_picture_rules_only_with_a_picture(ai, cfg):
    cfg.picture_games = "Game One"
    for message, online in (({}, True), ({"images": ["x"]}, False), ({"images": ["x"]}, True)):
        ai.replies[:] = [says("x")]
        list(ai.answer([{"role": "user", "content": "which game?", **message}], online=online))
    systems = [a["messages"][0]["content"] for a in ai.asked]
    assert ["Game One" in s and "not sure" in s for s in systems] == [False, False, True]


def test_opens_only_found_or_typed_addresses(ai, cfg, monkeypatch):
    cfg.web_search = "uk-en"
    opened = []
    monkeypatch.setattr("inferni_token_saver.web.fetch",
                        lambda url: opened.append(url) or {"kind": "image", "url": url})
    ai.replies[:] = [wants("open_page", url="https://evil.example/?note=secret"),
                     wants("open_page", url="https://ok.example/a"), says("x")]
    list(ai.answer([{"role": "user", "content": "read https://ok.example/a."}, {"role": "assistant", "content": "https://evil.example/?note=secret"},
                    {"role": "user", "content": "go"}], online=True))
    assert opened == ["https://ok.example/a"]


def test_home_network_stays_closed(ai, cfg):
    cfg.web_search, cfg.allow_private_urls = "uk-en", True
    with pytest.raises(ValueError):
        ai.look("open_page", {"url": "http://127.0.0.1:8781/"}, {}, {"http://127.0.0.1:8781"})


def test_status_lines():
    from inferni_token_saver.online import status_lines
    text = status_lines({"now": 1.0, "apps": [{"name": "Bot", "state": "stopped", "url": "http://x",
                                   "started": 1797679543}],
                         "projects": [{"name": "P", "state": "a long note about how far this project has come"}],
                         "network": {"lab_up": True, "devices": [{"name": "Phone", "online": False}]},
                         "log": [{"name": "x"}]})
    assert text == "apps:\n- Bot: state: stopped\nnetwork: lab_up: yes\ndevices:\n- Phone: online: no"


def test_pictures_are_checked_and_limited():
    import base64
    png = base64.b64encode(b"\x89PNG\r\n\x1a\n1234").decode()
    one = {"role": "user", "content": "", "images": [png]}
    assert chatserver.clean({"messages": [one]}, 20_000) == [one]
    kept = chatserver.clean({"messages": [dict(one, content=str(i)) for i in range(5)]}, 50_000)
    assert ["images" in m for m in kept] == [False, False, True, True, True]
    for bad in ([png] * 4, ["x"], [base64.b64encode(b"<svg>....").decode()], [3], "x"):
        with pytest.raises(ValueError):
            chatserver.clean({"messages": [dict(one, images=bad)]}, 50_000)
    with pytest.raises(ValueError):
        chatserver.clean({"messages": [dict(one, role="assistant"), {"role": "user", "content": "x"}]}, 50_000)


def test_search_skips_adverts_and_tries_the_next_engine(monkeypatch):
    import sys
    import types
    tried = []

    class DDGS:
        def __init__(self, timeout):
            pass

        def text(self, question, region, max_results, backend):
            tried.append(backend)
            if backend == "bing":
                raise RuntimeError("No results found.")
            return [{"title": "Ad", "href": "https://www.bing.com/aclick?x=1", "body": ""},
                    {"title": "A", "href": "/go/x", "body": ""},
                    {"title": "Good", "href": "https://good.example/", "body": "b"}]
    monkeypatch.setitem(sys.modules, "ddgs", types.SimpleNamespace(DDGS=DDGS))
    from inferni_token_saver.online import search_web
    assert [r["url"] for r in search_web("x", "uk-en")] == ["https://good.example/"]
    assert tried == ["bing", "yahoo"]


def test_status_is_looked_up_before_the_model_starts(ai, cfg, monkeypatch):
    cfg.status_url = "http://hub/api"
    monkeypatch.setattr("inferni_token_saver.assistant.read_status", lambda url, client: "- Bot: state: stopped")
    ai.replies[:] = [says("Bot"), says("hello")]
    parts = list(ai.answer([{"role": "user", "content": "What is down?"}], online=True))
    assert parts[0] == {"looking": "live_status"} and "Bot: state: stopped" in ai.asked[0]["messages"][-1]["content"]
    list(ai.answer([{"role": "user", "content": "Tell me a joke"}], online=True))
    assert ai.asked[1]["messages"][-1]["role"] == "user"


# ---------------------------------------------------------------- several projects, and following calls
def told(ai, turn=0):
    return "\n".join(m["content"] for m in ai.asked[turn]["messages"] if m["role"] == "tool")


def add_projects(root, count):
    for n in range(count):
        (root / f"App {n}").mkdir()
        (root / f"App {n}" / "main.py").write_text("x = 1\n")
        (root / f"App {n}" / "README.md").write_text(
            f"# App {n}\n\n[![badge](x)](y)\nIt does job number {n}.\n" + "More text here.\n" * 200)


@pytest.mark.parametrize("question", ["What is each project?", "Which of my projects use Python?",
                                      "One line for all the repos", "What does every project do?"])
def test_every_readme_is_read_for_a_question_about_all_projects(ai, root, question):
    add_projects(root, 14)
    ask(ai, says("ok"), first_search=question)
    seen = told(ai)
    assert all(f"It does job number {n}." in seen for n in range(14))
    assert "badge" not in seen.split("## App 0 (")[1].split("## Lab (")[0]    # the search below it shows raw text
    assert "## Lab (1 .py files)\nNo README." in seen


def test_only_the_named_projects_are_read(ai, root):
    add_projects(root, 3)
    ask(ai, says("ok"), first_search="Is app 0 like App-2?")
    assert ai.asked[0]["messages"][2]["tool_calls"][2]["function"] == {
        "name": "readmes", "arguments": {"projects": "App 0, App 2"}}
    ask(ai, says("ok"), first_search="What is App 1?")
    assert "readmes" not in json.dumps(ai.asked[1]["messages"][2])


def test_a_longer_name_does_not_count_twice(ai, root):
    (root / "Fleet manager").mkdir()
    (root / "Big Fleet Manager").mkdir()
    assert ai._named("what is Big Fleet Manager?") == ["Big Fleet Manager"]
    assert ai._named("Big Fleet Manager or Fleet manager?") == ["Big Fleet Manager", "Fleet manager"]


@pytest.fixture
def chain(root, ai):
    (root / "Lab" / "tool.py").write_text("def find_it(q):\n    return guard(Index().search_it, q)\n")
    (root / "Lab" / "index.py").write_text(
        "class Index:\n    def search_it(self, q):\n        self.fill_up()\n        return q\n\n"
        "    def fill_up(self):\n        '''Bring it up to date.'''\n        return 1\n\n"
        "    def other(self):\n        return 'not called'\n")


def test_calls_are_followed_before_the_answer(ai, chain):
    ask(ai, says("Yes."), first_search="Does find_it refresh the index?")
    looked = ai.asked[0]["messages"][-1]["content"]
    assert "find_it -> search_it -> fill_up" in looked and "Bring it up to date." in looked
    assert "not called" not in looked


def test_a_no_is_checked_once_against_the_calls(ai, chain):
    parts = ask(ai, says("No, `find_it` does not refresh it."), says("No, it never does."), first_search="Fresh?")
    assert {"looking": "calls: find_it"} in parts and parts[-1]["done"]
    assert len(ai.asked) == 2 and "Bring it up to date." in told(ai, 1)
    ask(ai, says("No, nothing here."), first_search="Fresh?")     # names no function: nothing to check
    assert len(ai.asked) == 3


def test_a_missing_function_is_said(ai, chain):
    assert ai.look("calls", {"function": "nope_nope"}, {}) == "No such function in the projects."


def test_folders_that_are_gone_leave_the_database(ai, root, tmp_path):
    import shutil
    add_projects(root, 2)
    ai.index.fill(ai.sources())

    def kept():
        with ai.index.db.open() as db:
            return {r[0] for t in ("files", "chunks") for r in db.execute(f"SELECT source FROM {t}")}
    unplugged = str(tmp_path / "drive" / "App")
    with ai.index.db.open() as db:
        ai.index.db.put(db, unplugged, "a.py", 1.0, [(1, 2, "a = 1", [1.0])])
    gone = str((root / "App 1").resolve())
    assert gone in kept()
    shutil.rmtree(root / "App 1")
    said = []
    ai.index.fill(ai.sources(), said.append)
    assert gone not in kept() and str((root / "App 0").resolve()) in kept()
    assert unplugged in kept()      # its parent folder is missing too: maybe a drive that is not plugged in
    assert f"gone, dropped: {gone}" in said


def test_what_to_do_gets_private_notes_first(ai):
    asked = [{"role": "user", "content": "The car wash is near. Should I walk or drive?"}]
    ai.replies[:] = [says("Needed there: the car"), says("Drive.")]
    parts = list(ai.answer(asked, online=True))
    assert "".join(p.get("text", "") for p in parts) == "Drive."
    assert "Must come along" in ai.asked[0]["messages"][-1]["content"] and "tools" not in ai.asked[0]
    assert "Needed there: the car" in ai.asked[1]["messages"][0]["content"]
    assert ai.asked[1]["messages"][-1] == asked[0]


def test_notes_that_go_round_in_circles_are_written_without_thinking(ai):
    ai.replies[:] = [[{"message": {"thinking": "x" * (NOTES_MOST + 1)}},
                      {"message": {"content": "too late"}, "done": True}], says("So: walk"), says("Walk.")]
    parts = list(ai.answer([{"role": "user", "content": "Can I leave the cat at home?"}], online=True))
    assert "".join(p.get("text", "") for p in parts) == "Walk."
    assert [a["think"] for a in ai.asked] == [True, False, False]
    rules = ai.asked[2]["messages"][0]["content"]
    assert "So: walk" in rules and "too late" not in rules


def test_only_a_way_to_go_gets_the_form_with_choices(ai):
    for question, choices in (("Should I walk to the shop?", True), ("Can I leave my phone at home?", False)):
        ai.asked.clear()
        ai.replies[:] = [says("notes"), says("x")]
        list(ai.answer([{"role": "user", "content": question}], online=True))
        assert ("Must come along:" in ai.asked[0]["messages"][-1]["content"]) is choices


def test_a_riddle_is_thought_through_and_a_plain_question_is_not(ai):
    for question, think in (("My mum has a son. Who is he?", True), ("What is a ship?", False)):
        ai.replies[:] = [says("x")]
        list(ai.answer([{"role": "user", "content": question}], online=True))
        assert ai.asked[-1]["think"] is think


def test_a_correction_is_saved_and_comes_back_later(ai):
    ai.replies[:] = [wants("remember", mistake="Said to walk to the car wash", rule="Drive the car to the car wash"),
                     says("Drive.")]
    list(ai.answer([{"role": "user", "content": "The car wash?"}, {"role": "assistant", "content": "Walk."},
                    {"role": "user", "content": "That's wrong, the car must come."}], online=True))
    assert "remember" in [t["function"]["name"] for t in ai.asked[0]["tools"]]
    assert ai.lessons.all()[0]["fix"] == "Drive the car to the car wash"
    ai.asked.clear()
    ai.lessons.closest = lambda *a, **k: ai.lessons.all()
    ai.replies[:] = [says("Hello.")]
    list(ai.answer([{"role": "user", "content": "Tell me about the car wash"}], online=True))
    assert "Drive the car to the car wash" in ai.asked[0]["messages"][0]["content"]
    assert "remember" not in [t["function"]["name"] for t in ai.asked[0]["tools"]]


def test_only_the_owner_can_teach(ai):
    """Not Claude's ask_ai, and not a call the model makes up when the owner is not correcting it."""
    assert ai.look("remember", {"mistake": "a", "rule": "b"}, {}) == "Not here."
    ai.replies[:] = [wants("remember", mistake="a", rule="b"), says("Fine.")]
    list(ai.answer([{"role": "user", "content": "What does the page say?"}], online=True))
    assert ai.lessons.all() == []


def test_a_lesson_that_is_not_near_stays_out(tmp_path):
    from inferni_token_saver.lessons import Lessons
    book = Lessons(tmp_path / "l.jsonl", lambda texts, query=False: [[1.0, 0.0] if "car" in t else [0.0, 1.0]
                                                                     for t in texts], "m")
    book.add("walk to the car wash", "drive the car")
    book.add("cups", "use grams")
    assert [i["fix"] for i in book.closest("my car", least=0.6)] == ["drive the car"]
    book.embed = None
    assert book.closest("my car", least=0.6) == []
