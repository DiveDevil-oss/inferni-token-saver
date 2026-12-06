"""Summaries with checking switched on: what Claude gets back, and what it costs."""
import httpx
from conftest import FakeOllama
from test_server import call, data

from inferni_token_saver.config import Config
from inferni_token_saver.model import LocalModel
from inferni_token_saver.summarize import Limits, focus, summarize

FILLER = [f"def helper_{i}(x):\n    return x * {i}" for i in range(1500)]
TEXT = "\n".join(["# server.py, version 4.2.1", *FILLER[:700], "PORT = 8765  # where the dashboard listens",
                  *FILLER[700:]])
PORT_LINE = TEXT.splitlines().index("PORT = 8765  # where the dashboard listens") + 1


def _model(cfg, reply):
    fake = FakeOllama(reply=reply)
    return LocalModel(cfg, client=httpx.Client(transport=httpx.MockTransport(fake.handler))), fake


def _judge_or(answer):
    """The model's answer, or 'all supported' when it's asked to judge."""
    def reply(body):
        prompt = body["messages"][-1]["content"]
        if "Statement:" in prompt:
            return "\n".join(f"{i} S" for i in range(1, prompt.count("Statement:") + 1))
        return answer
    return reply


def test_checked_points_come_with_the_real_lines(cfg):
    m, _ = _model(cfg, _judge_or(f"- The dashboard listens on PORT 8765 [L{PORT_LINE}]"))
    out = summarize(m, TEXT, question="Which port does the dashboard listen on?")
    assert out["check"] == {"points": 1, "verified": 1, "partly": 0, "unverified": 0}
    assert out["evidence"] == [f"{PORT_LINE}: PORT = 8765  # where the dashboard listens"]
    assert f"[L{PORT_LINE}]" in out["summary"]


def test_made_up_points_are_set_apart_and_exact_lines_are_given_instead(cfg):
    m, _ = _model(cfg, _judge_or("- The dashboard listens on port 9000 via start_server_async [L3]"))
    out = summarize(m, TEXT, question="Which PORT does the dashboard listen on?")
    assert "start_server_async" in out["unverified"][0] and out["check"]["fallback"] == "exact matching lines"
    assert any("PORT = 8765" in line for line in out["evidence"])


def test_a_question_about_a_long_text_reads_the_matching_parts_first(root, tmp_path):
    cfg = Config(roots=[root], data_dir=tmp_path, context_tokens=4096)
    m, fake = _model(cfg, _judge_or(f"- PORT is 8765 [L{PORT_LINE}]"))
    out = summarize(m, TEXT, question="What is the PORT for the dashboard?")
    assert out["parts_read"] == 1 and "lines that match the question" in out["note"]
    assert "PORT = 8765" in fake.prompts[0] and "version 4.2.1" in fake.prompts[0]   # the top is always read


def test_focus_gives_up_when_nothing_matches():
    assert focus(TEXT.splitlines(), "what about kubernetes?", 10_000) is None


def test_the_result_stays_within_its_share_of_the_saving(cfg):
    many = "\n".join(f"- helper_{i} multiplies x by {i} [L{2 * i + 2}]" for i in range(1, 80))
    m, _ = _model(cfg, _judge_or(many))
    limits = Limits(max_share=0.05, max_result_tokens=400)
    out = summarize(m, TEXT, limits=limits)
    shown = sum(len(x) for x in out.get("evidence", [])) // 4
    assert shown <= 400 and "evidence_note" in out


def test_small_texts_come_back_whole_under_the_limit(cfg):
    m, fake = _model(cfg, "unused")
    out = summarize(m, "x = 1\n" * 1500, limits=Limits(return_whole_below=3000))
    assert out["whole_text"] and fake.prompts == []


def test_debugging_questions_get_the_careful_mode(cfg):
    m, _ = _model(cfg, _judge_or(f"- PORT is 8765 [L{PORT_LINE}]"))
    assert summarize(m, TEXT, question="Why does it fail to start?")["mode"] == "careful"
    assert summarize(m, TEXT, question="What does it do?")["mode"] == "normal"
    assert summarize(m, TEXT, question="What does it do?", careful=True)["mode"] == "careful"


def test_check_log_sets_guesses_apart(root, tmp_path):
    cfg = Config(roots=[root], data_dir=tmp_path / "d")
    (root / "dash.log").write_text("start\n" + "ok\n" * 3000 + 'ERROR relay: handler.send_error(502, "VNC server not '
                                   'reachable")\nConnectionAbortedError: connection aborted by the host machine\n')
    answer = ("- The relay sent a 502 because the VNC server was not reachable [L3002]\n"
              "- Likely: a firewall or antivirus killed the connection [L3003]\n"
              "- Fix: whitelist Python in the firewall")

    def reply(body):
        prompt = body["messages"][-1]["content"]
        return "1 S\n2 G" if "Statement:" in prompt else answer
    m, _ = _model(cfg, reply)
    out = data(call(cfg, m, "check_log", {"path": str(root / "dash.log")}))
    assert "VNC server" in out["explanation"] and "firewall" not in out["explanation"]
    assert len(out["unverified"]) == 2 and out["check"]["verified"] == 1


def test_render_dedupes_evidence_and_fixes_space_before_period():
    from inferni_token_saver.grounded import VERIFIED, Claim, render
    c = Claim.__new__(Claim)
    c.status, c.raw, c.text = VERIFIED, "It posts embeds .", ""
    c.evidence, c.refs, c.guess, c.reason = [3, 3, 5], [], False, ""
    summary, _, evidence = render([c])
    assert evidence == [3, 5] and summary.startswith("It posts embeds.")


def test_render_tidies_space_left_by_removed_wrong_citation():
    from inferni_token_saver.grounded import VERIFIED, Claim, render
    c = Claim.__new__(Claim)
    c.status, c.raw, c.text = VERIFIED, "It posts embeds [1-2].", ""
    c.evidence, c.refs, c.guess, c.reason = [30], [(1, 2)], False, ""
    summary, _, _ = render([c])
    assert summary == "It posts embeds. [L30]"
