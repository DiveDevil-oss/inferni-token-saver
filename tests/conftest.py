import json

import httpx
import pytest

from inferni_token_saver.config import Config
from inferni_token_saver.model import LocalModel


class FakeOllama:
    """Pretends to be Ollama: lists models and answers chats with a short reply, recording each prompt."""

    def __init__(self, models=("gemma4:12b",), reply="SHORT SUMMARY", lmstudio=False):
        self.models = list(models)
        self.reply = reply
        self.lmstudio = lmstudio
        self.prompts: list[str] = []
        self.bodies: list[dict] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/api/tags"):
            if self.lmstudio:
                return httpx.Response(404)
            return httpx.Response(200, json={"models": [{"name": m} for m in self.models]})
        if url.endswith("/v1/models"):
            if not self.lmstudio:
                raise httpx.ConnectError("closed")
            return httpx.Response(200, json={"data": [{"id": m} for m in self.models]})
        body = json.loads(request.content)
        if url.endswith("/api/embed"):     # a tiny pretend embedding: counts of a few words
            self.embeds = getattr(self, "embeds", 0) + len(body["input"])
            words = ("timer", "guard", "spike", "login")
            return httpx.Response(200, json={"embeddings": [[t.lower().count(w) + 0.01 for w in words]
                                                            for t in body["input"]]})
        self.bodies.append(body)
        self.prompts.append(body["messages"][-1]["content"])
        reply = self.reply(body) if callable(self.reply) else self.reply
        if url.endswith("/api/chat"):
            return httpx.Response(200, json={"message": {"content": reply}, "prompt_eval_count": 10,
                                             "eval_count": 3})
        return httpx.Response(200, json={"choices": [{"message": {"content": reply}}],
                                         "usage": {"prompt_tokens": 10, "completion_tokens": 3}})


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "root"
    r.mkdir()
    return r


@pytest.fixture
def cfg(root, tmp_path):
    # answer checking is tested on its own (test_grounded.py, test_checked_answers.py)
    return Config(roots=[root], data_dir=tmp_path / "data", check_answers=False)


@pytest.fixture
def fake():
    return FakeOllama()


@pytest.fixture
def model(cfg, fake):
    return LocalModel(cfg, client=httpx.Client(transport=httpx.MockTransport(fake.handler)))
