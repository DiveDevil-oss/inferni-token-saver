import os

import httpx
import pytest

from inferni_token_saver.config import ConfigError, load_config
from inferni_token_saver.notes import Handoffs, NoteError, Savings
from inferni_token_saver.web import WebError, fetch_text, html_to_text


# ---------------------------------------------------------------- web
def test_html_becomes_readable_text():
    title, text = html_to_text("<html><head><title>Docs</title><style>p{}</style></head><body><nav>menu</nav>"
                               "<h1>Install</h1><p>Run <b>pip</b> install.</p><script>evil()</script></body></html>")
    assert title == "Docs"
    assert text == "Install\n\nRun pip install."


@pytest.mark.parametrize("url", ["http://127.0.0.1:8080/", "http://localhost/", "http://192.168.1.1/admin"])
def test_own_network_addresses_are_refused(url):
    with pytest.raises(WebError, match="your own network"):
        fetch_text(url)


def test_only_web_addresses_are_fetched():
    with pytest.raises(WebError, match="Only http"):
        fetch_text("file:///C:/Windows/win.ini")


def test_fetch_follows_redirects_and_converts(monkeypatch):
    monkeypatch.setattr("inferni_token_saver.web._check_host", lambda url, allow: None)

    def handler(request):
        if request.url.path == "/old":
            return httpx.Response(301, headers={"location": "/new"})
        return httpx.Response(200, headers={"content-type": "text/html"}, text="<p>Hello <i>there</i></p>")
    page = fetch_text("https://example.test/old", client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert page["url"] == "https://example.test/new" and page["text"] == "Hello there"


def test_binary_downloads_are_refused(monkeypatch):
    monkeypatch.setattr("inferni_token_saver.web._check_host", lambda url, allow: None)
    client = httpx.Client(transport=httpx.MockTransport(
        lambda r: httpx.Response(200, headers={"content-type": "application/zip"}, content=b"PK")))
    with pytest.raises(WebError, match="isn't a web page"):
        fetch_text("https://example.test/a.zip", client=client)


# ---------------------------------------------------------------- handoffs and savings
def test_handoffs_save_list_and_load(tmp_path):
    h = Handoffs(tmp_path / "h")
    with pytest.raises(NoteError, match="No handoffs"):
        h.load()
    h.save("Discord bot rewrite", "Moved to slash commands.", "Add tests", ["bot.py"])
    saved = h.save("Website fixes", "Fixed the footer.")
    assert h.list()[0]["title"] == "Website fixes"
    assert h.load("latest")["name"] == saved["saved"]
    text = h.load("discord bot")["handoff"]
    assert "Moved to slash commands." in text and "## Next steps" in text and "- bot.py" in text
    with pytest.raises(NoteError, match="No handoff matches"):
        h.load("nope")


def test_savings_add_up_by_tool_and_day(tmp_path):
    s = Savings(tmp_path / "s.json")
    assert s.report()["headline"].startswith("Nothing saved yet")
    s.record("summarize_file", 10000, 200, today="2026-11-20")      # more than a week ago
    running = s.record("search_files", 3000, 100, today="2026-12-04")
    assert running == {"this_call": 2900, "today": 2900, "all_time": 12700}
    s.record("summarize_file", 5000, 100, today="2026-12-05")
    r = s.report(today="2026-12-05")
    assert r["today"] == {"saved": 4900, "uses": 1}
    assert r["last_7_days"] == {"saved": 7800, "uses": 2}
    assert r["all_time"]["saved"] == 17600 and r["all_time"]["percent_saved"] == 98
    assert list(r["by_tool"]) == ["summarize_file", "search_files"]          # biggest saver first
    assert r["by_day"] == {"2026-11-20": 9800, "2026-12-04": 2900, "2026-12-05": 4900}
    assert "17,600 tokens over 3 uses" in r["headline"]


def test_savings_terminal_report(tmp_path):
    from inferni_token_saver.__main__ import format_savings
    s = Savings(tmp_path / "s.json")
    s.record("check_log", 20000, 400, today="2026-12-05")
    text = format_savings(s.report(today="2026-12-05"))
    assert "Today" in text and "19,600" in text and "check_log" in text and "#" in text


# ---------------------------------------------------------------- config
def test_config_defaults_and_file(tmp_path, monkeypatch):
    monkeypatch.delenv("INFERNI_TS_CONFIG", raising=False)
    monkeypatch.delenv("INFERNI_TS_ROOTS", raising=False)
    cfg_file = tmp_path / "c.toml"
    cfg_file.write_text('roots = ["proj", "D:/logs"]\nmodel = "qwen3:14b"\ncontext_tokens = 16384\n')
    cfg = load_config(cfg_file)
    assert cfg.roots[0] == (tmp_path / "proj").resolve() and cfg.model == "qwen3:14b"
    assert cfg.context_tokens == 16384


def test_env_and_cli_override(tmp_path, monkeypatch):
    monkeypatch.setenv("INFERNI_TS_ROOTS", os.pathsep.join([str(tmp_path / "a"), str(tmp_path / "b")]))
    monkeypatch.setenv("INFERNI_TS_MODEL", "x")
    cfg = load_config(tmp_path / "none.toml" if False else None, model="y")
    assert [r.name for r in cfg.roots] == ["a", "b"] and cfg.model == "y"


@pytest.mark.parametrize("body,msg", [("colour = 1", "unknown setting"), ("context_tokens = 5", "between"),
                                      ("roots = 3", "list of folders"), ("allow_private_urls = 1", "true or false")])
def test_bad_config_is_explained(tmp_path, body, msg):
    f = tmp_path / "c.toml"
    f.write_text(body)
    with pytest.raises(ConfigError, match=msg):
        load_config(f)


def test_savings_concurrent_records_all_count(tmp_path):
    import threading
    path = tmp_path / "s.json"
    # separate Savings objects, like separate servers sharing one file
    def work():
        s = Savings(path)
        for _ in range(10):
            s.record("search_files", 100, 10, today="2026-12-06")
    threads = [threading.Thread(target=work) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    r = Savings(path).report(today="2026-12-06")
    assert r["today"] == {"saved": 80 * 90, "uses": 80}
    assert not list(tmp_path.glob("*.lock"))


def test_savings_ignores_a_stale_lock_file(tmp_path):
    path = tmp_path / "s.json"
    lock = path.with_suffix(".lock")
    lock.write_text("")
    os.utime(lock, (0, 0))      # left behind long ago by a crashed process
    assert Savings(path).record("x", 100, 10, today="2026-12-06")["this_call"] == 90


def test_savings_repeat_of_same_source_counts_the_use_but_saves_nothing(tmp_path):
    s = Savings(tmp_path / "s.json")
    first = s.record("summarize_file", 3000, 400, today="2026-12-06", key="a.py|3000", now=1000)
    again = s.record("summarize_file", 3000, 400, today="2026-12-06", key="a.py|3000", now=1100)
    other = s.record("summarize_file", 3000, 400, today="2026-12-06", key="b.py|3000", now=1200)
    later = s.record("summarize_file", 3000, 400, today="2026-12-06", key="a.py|3000", now=1100 + 3601)
    assert first["this_call"] == 2600 and "repeat" not in first
    assert again["this_call"] == 0 and again["repeat"] is True
    assert other["this_call"] == 2600          # a different source is a new saving
    assert later["this_call"] == 2600          # after an hour it may no longer be in the chat
    r = s.report(today="2026-12-06")
    assert r["today"] == {"saved": 2600 * 3, "uses": 4}


def test_workspace_that_lives_elsewhere_is_readable(tmp_path, monkeypatch):
    """A workspace that is a junction to another drive: its real folder is allowed when the link's folder is."""
    from pathlib import Path

    from inferni_token_saver.config import load_config
    home, real = tmp_path / "home", tmp_path / "drive" / "projects"
    home.mkdir()
    real.mkdir(parents=True)
    link, plain = home / "projects", Path.resolve
    monkeypatch.setattr(Path, "resolve", lambda self, *a, **k: real if self == link else plain(self, *a, **k))
    conf = tmp_path / "config.toml"
    conf.write_text(f'roots = ["{home.as_posix()}"]\nworkspace = "{link.as_posix()}"\n', encoding="utf-8")
    assert load_config(conf).roots == [home, real]
    conf.write_text(f'roots = ["{real.parent.as_posix()}"]\nworkspace = "{link.as_posix()}"\n', encoding="utf-8")
    assert load_config(conf).roots == [real.parent]      # the link itself isn't in an allowed folder
