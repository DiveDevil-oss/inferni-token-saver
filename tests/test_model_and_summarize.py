import httpx
import pytest
from conftest import FakeOllama

from inferni_token_saver.config import Config
from inferni_token_saver.model import LocalModel, ModelError
from inferni_token_saver.summarize import Limits, number, split_parts, summarize

OFF = Limits(check=False)


def _model(cfg, fake):
    return LocalModel(cfg, client=httpx.Client(transport=httpx.MockTransport(fake.handler)))


def test_ollama_is_found_and_embedding_models_are_skipped(cfg):
    fake = FakeOllama(models=["nomic-embed-text:latest", "gemma4:12b"])
    b = _model(cfg, fake).backend()
    assert (b.kind, b.model) == ("ollama", "gemma4:12b")


def test_lm_studio_is_used_when_ollama_is_absent(cfg):
    fake = FakeOllama(models=["qwen3-14b"], lmstudio=True)
    m = _model(cfg, fake)
    assert m.backend().kind == "openai"
    assert m.chat("sys", "hi")[0] == "SHORT SUMMARY"


def test_a_named_model_must_exist(root, tmp_path):
    cfg = Config(roots=[root], data_dir=tmp_path, model="llama9")
    with pytest.raises(ModelError, match="ollama pull llama9"):
        _model(cfg, FakeOllama()).backend()


def test_nothing_running_gives_a_clear_message(cfg):
    def down(request):
        raise httpx.ConnectError("refused")
    m = LocalModel(cfg, client=httpx.Client(transport=httpx.MockTransport(down)))
    with pytest.raises(ModelError, match="No local model app is running"):
        m.backend()


def test_ollama_gets_the_context_size_and_thinking_is_stripped(cfg):
    fake = FakeOllama(reply="<think>pondering</think>The answer")
    m = _model(cfg, fake)
    assert m.chat("sys", "q")[0] == "The answer"
    assert fake.bodies[0]["options"]["num_ctx"] == cfg.context_tokens
    assert fake.bodies[0]["think"] is False


def test_small_text_is_summarised_in_one_call(model, fake):
    out = summarize(model, "short text " * 2000, question="what is it?", limits=OFF)
    assert len(fake.prompts) == 1 and "what is it?" in fake.prompts[0]
    assert out["summary"] == "SHORT SUMMARY" and out["parts_read"] == 1
    assert out["tokens"]["source_estimate"] > out["tokens"]["summary_estimate"]


def test_long_text_is_read_in_parts_then_combined(root, tmp_path):
    cfg = Config(roots=[root], data_dir=tmp_path, context_tokens=4096)
    fake = FakeOllama(reply=lambda body: "nothing relevant" if "part 2 of" in body["messages"][-1]["content"]
                      else "a note")
    m = _model(cfg, fake)
    text = "\n".join(f"line {i} " + "x" * 60 for i in range(1000))
    out = summarize(m, text, limits=OFF)
    parts = len(split_parts(number(text.splitlines()), 4096))   # read with line numbers
    assert parts > 2 and out["parts_read"] == parts
    assert len(fake.prompts) == parts + 1                      # one per part, plus combining
    combine = fake.prompts[-1]
    assert "[part 1/" in combine and "[part 2/" not in combine   # irrelevant parts are dropped


def test_secrets_never_reach_the_local_model(model, fake):
    summarize(model, "filler " * 3000 + "config: token = ghp_" + "b" * 36, limits=OFF)
    assert "ghp_" not in fake.prompts[0]


def test_parts_break_on_line_ends():
    text = "\n".join("y" * 50 for _ in range(1000))
    parts = split_parts(text, 2048)
    assert "".join(parts) == text and all(p.endswith("\n") for p in parts[:-1])


def test_huge_text_is_capped_and_says_so(root, tmp_path, monkeypatch):
    monkeypatch.setattr("inferni_token_saver.summarize.MAX_PARTS", 3)
    cfg = Config(roots=[root], data_dir=tmp_path, context_tokens=4096)
    fake = FakeOllama()
    out = summarize(_model(cfg, fake), "word " * 20000, limits=OFF)
    assert out["parts_read"] == 3 and "only about the first" in out["note"]
    assert len(fake.prompts) == 4


def test_short_text_comes_back_whole_without_asking_the_model(model, fake):
    out = summarize(model, "Terminate batch job (Y/N)?\n" * 3)
    assert out["whole_text"] and out["summary"].startswith("Terminate") and fake.prompts == []


def test_ollama_keeps_the_model_loaded(model, fake):
    model.chat("s", "q")
    assert fake.bodies[0]["keep_alive"] == "15m"
