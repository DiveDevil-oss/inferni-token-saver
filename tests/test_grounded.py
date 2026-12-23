import httpx
from conftest import FakeOllama

from inferni_token_saver.grounded import (
    PARTLY,
    PLAIN,
    UNVERIFIED,
    VERIFIED,
    Source,
    check_answer,
    render,
    split_claims,
    tally,
)
from inferni_token_saver.model import LocalModel

LOG = """starting dashboard on 127.0.0.1 port 8765
loaded 4 machines
GET /vnc/mini-1 relay started
handler.send_error(502, "VNC server not reachable")
ConnectionAbortedError: [WinError 10053] An established connection was aborted by the software in your host machine
security = securityTypeVNCAuth
""".splitlines()


def _model(cfg, reply):
    return LocalModel(cfg, client=httpx.Client(transport=httpx.MockTransport(FakeOllama(reply=reply).handler)))


def test_line_references_are_read():
    c = split_claims("- Serves on port 8765 [L1]\n* Relay for VNC [L3-4, L6]\nNo refs here")
    assert c[0].refs == [(1, 1)] and c[0].text == "Serves on port 8765"
    assert c[1].refs == [(3, 4), (6, 6)]
    assert c[2].refs == []


def test_a_point_found_at_its_lines_is_verified():
    (c,) = check_answer(None, "- The dashboard serves on 127.0.0.1 port 8765 [L1]", Source(LOG))
    assert c.status == VERIFIED and c.evidence == [1]


def test_wrong_line_numbers_are_corrected():
    claims = check_answer(None, "- The dashboard serves on 127.0.0.1 port 8765 [L5]", Source(LOG))
    assert claims[0].status == VERIFIED and claims[0].evidence == [1]
    assert "[L1]" in render(claims)[0]


def test_camel_case_names_match_plain_words():
    (c,) = check_answer(None, "- It supports VNC Auth security [L6]", Source(LOG))
    assert c.status == VERIFIED


def test_made_up_specifics_are_rejected():
    (c,) = check_answer(None, "- The relay uses retry_with_backoff on port 9999 [L3]", Source(LOG))
    assert c.status == UNVERIFIED and "retry_with_backoff" in c.reason


def test_absence_is_confirmed_when_the_thing_really_is_absent():
    (c,) = check_answer(None, "- No, there is no upload route.", Source(LOG))
    assert c.status == VERIFIED and c.evidence == []


def test_headings_are_kept_unchecked():
    claims = check_answer(None, "Likely cause:\n- VNC server not reachable [L4]", Source(LOG))
    assert claims[0].status == PLAIN and claims[1].status == VERIFIED
    assert tally(claims) == {"points": 1, "verified": 1, "partly": 0, "unverified": 0}


def test_the_model_judges_each_point_with_only_its_evidence(cfg):
    replies = []

    def reply(body):
        prompt = body["messages"][-1]["content"]
        replies.append(prompt)
        return "1 S\n2 G"
    answer = ("- The VNC server was not reachable, so a 502 was sent [L4]\n"
              "- Likely: a firewall on the host machine terminated the established connection [L5]")
    claims = check_answer(_model(cfg, reply), answer, Source(LOG))
    assert [c.status for c in claims] == [VERIFIED, UNVERIFIED]
    assert "guess" in claims[1].reason
    assert "4: handler.send_error" in replies[0] and "Statement:" in replies[0]


def test_advice_that_rests_on_a_rejected_point_goes_with_it(cfg):
    answer = ("- Likely: a firewall on the host machine terminated the established connection [L5]\n"
              "Fix: allow Python through the firewall")
    claims = check_answer(_model(cfg, "1 G"), answer, Source(LOG))
    assert all(c.status == UNVERIFIED for c in claims)
    kept, dropped, _ = render(claims)
    assert kept == "" and len(dropped) == 2


def test_an_unreadable_verdict_leaves_the_word_check_standing(cfg):
    (c,) = check_answer(_model(cfg, "hmm, not sure"), "- The dashboard serves on 127.0.0.1 port 8765 [L1]",
                        Source(LOG))
    assert c.status == VERIFIED


def test_partly_supported_points_are_marked():
    (c,) = check_answer(None, "- The dashboard loaded machines from the cloud inventory [L2]", Source(LOG))
    assert c.status in (PARTLY, UNVERIFIED)
    if c.status == PARTLY:
        assert "(partly checked)" in render([c])[0]


def test_a_guess_about_things_the_text_never_mentions_is_removed_even_if_the_model_approves(cfg):
    answer = "- Likely: the firewall or antivirus software aborted the connection [L5]"
    (c,) = check_answer(_model(cfg, "1 S"), answer, Source(LOG))
    assert c.status == UNVERIFIED and "never mentions" in c.reason


def test_ordinary_points_are_not_removed_for_sharing_a_word_with_a_rejected_one(cfg):
    answer = ("- The relay uses retry_with_backoff [L3]\n"
              "- A relay started for GET /vnc/mini-1 [L3]")
    claims = check_answer(None, answer, Source(LOG))
    assert [c.status for c in claims] == [UNVERIFIED, VERIFIED]


def test_a_runaway_list_of_line_numbers_is_cut_short():
    from inferni_token_saver.grounded import split_claims
    many = ", ".join(f"L{n}" for n in range(1, 400))
    for text in (f"* Check [{many}]", f"* Check [{many}, L"):
        claim = split_claims(text)[0]
        assert claim.raw == "* Check [L1, L2, L3, L4, L5]"
        assert len(claim.refs) == 5 and claim.text == "Check"
    assert split_claims("* Fine [L1, L2-L4]")[0].raw == "* Fine [L1, L2-L4]"
