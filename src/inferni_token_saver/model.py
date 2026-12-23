"""A free local model (Ollama or LM Studio) that does the heavy reading, so Claude only sees the short result."""
from __future__ import annotations

import base64
import re
import time
from dataclasses import dataclass

import httpx

from .config import Config
from .oneatatime import Turn

TIMEOUT_S = 600.0          # a long file on a slow PC can take minutes
PROBE_TIMEOUT_S = 2.0
KEEP_ALIVE = "15m"          # keep the model on the graphics card between calls (Ollama's default is 5m)
_THINK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
# What an embedding model wants in front of a (question, text to be found). Without it, search is worse.
EMBED_PREFIX = {"embeddinggemma": ("task: search result | query: ", "title: none | text: "),
                "nomic-embed-text": ("search_query: ", "search_document: ")}
_SKIP = ("embed", "embedding", "rerank", "whisper", "clip")


class ModelError(RuntimeError):
    pass


@dataclass
class Backend:
    kind: str     # "ollama" or "openai" (LM Studio and other OpenAI-compatible servers)
    url: str
    model: str
    models: list[str]

    @property
    def label(self) -> str:
        return f"{'Ollama' if self.kind == 'ollama' else 'LM Studio'} ({self.model})"


def _usable(names: list[str]) -> list[str]:
    return [n for n in names if not any(s in n.lower() for s in _SKIP)]


class LocalModel:
    def __init__(self, cfg: Config, client: httpx.Client | None = None, name: str | None = None) -> None:
        self.cfg = cfg
        self.name = (name or cfg.model).strip() or "auto"
        self.client = client or httpx.Client(timeout=TIMEOUT_S, trust_env=False)
        self._backend: Backend | None = None
        self._checked = 0.0

    # ------------------------------------------------------------ finding a model
    def _probe_ollama(self) -> list[str] | None:
        try:
            r = self.client.get(f"{self.cfg.ollama_url}/api/tags", timeout=PROBE_TIMEOUT_S)
            r.raise_for_status()
            return [m["name"] for m in r.json().get("models", []) if isinstance(m, dict) and m.get("name")]
        except (httpx.HTTPError, ValueError, KeyError):
            return None

    def _probe_openai(self) -> list[str] | None:
        try:
            r = self.client.get(f"{self.cfg.lmstudio_url}/v1/models", timeout=PROBE_TIMEOUT_S)
            r.raise_for_status()
            return [m["id"] for m in r.json().get("data", []) if isinstance(m, dict) and m.get("id")]
        except (httpx.HTTPError, ValueError, KeyError):
            return None

    def backend(self, refresh: bool = False) -> Backend:
        """The model to use. Checked again at most every 30 s, so starting Ollama later just works."""
        if self._backend and not refresh and time.time() - self._checked < 30:
            return self._backend
        wanted = self.name
        found: list[tuple[str, str, list[str]]] = []
        names = self._probe_ollama()
        if names is not None:
            found.append(("ollama", self.cfg.ollama_url, names))
        names = self._probe_openai()
        if names is not None:
            found.append(("openai", self.cfg.lmstudio_url, names))
        if not found:
            raise ModelError("No local model app is running. Start Ollama (or LM Studio's server) and try again. "
                             "Searching and reading files still work without it.")
        for kind, url, names in found:
            usable = _usable(names)
            side = [m.strip() for m in (self.cfg.fast_model, self.cfg.code_model) if m.strip()]
            if side and wanted == "auto":  # "auto" picks the main model: the small and coding ones go last
                usable.sort(key=lambda n: any(n == m or n.split(":")[0] == m for m in side))
            if wanted != "auto":
                match = next((n for n in names if n == wanted or n.split(":")[0] == wanted), None)
                if match:
                    self._backend = Backend(kind, url, match, usable)
                    break
            elif usable:
                self._backend = Backend(kind, url, usable[0], usable)
                break
        else:
            have = ", ".join(n for _k, _u, ns in found for n in ns) or "none"
            if wanted != "auto":
                raise ModelError(f"Model {wanted!r} isn't available. Models found: {have}. "
                                 f"With Ollama: ollama pull {wanted}")
            raise ModelError("The local model app is running but has no chat model. With Ollama: "
                             "ollama pull gemma4:12b (or load a model in LM Studio).")
        self._checked = time.time()
        return self._backend

    # ------------------------------------------------------------ asking it
    def _post(self, url: str, body: dict, timeout: float) -> httpx.Response:
        """Send one job, after waiting for the other local AI jobs. The wait counts towards the timeout."""
        end = time.monotonic() + timeout
        turn = Turn(self.cfg.data_dir)
        try:
            if not turn.enter(timeout):
                raise ModelError("The local model is still busy with another job. Try again in a minute.")
            return self.client.post(url, json=body, timeout=max(1.0, end - time.monotonic()))
        finally:
            turn.leave()

    def chat(self, system: str, user: str, max_tokens: int = 1024,
             timeout: float | None = None, images: list[bytes] | None = None) -> tuple[str, dict[str, int]]:
        """Returns (answer, usage). usage has prompt/answer token counts when the backend reports them.
        ``timeout`` (seconds) is for hooks, which must answer quickly or not at all. ``images`` (PNG/JPEG bytes)
        need a model that can see (gemma3/gemma4, llava, qwen-vl...)."""
        b = self.backend()
        t = TIMEOUT_S if timeout is None else timeout
        msgs: list[dict] = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        if images:
            pics = [base64.b64encode(i).decode("ascii") for i in images]
            if b.kind == "ollama":
                msgs[-1]["images"] = pics
            else:
                msgs[-1]["content"] = [{"type": "text", "text": user}] + [
                    {"type": "image_url", "image_url": {"url": f"data:{image_mime(i)};base64,{p}"}}
                    for i, p in zip(images, pics, strict=True)]
        try:
            if b.kind == "ollama":
                body = {"model": b.model, "messages": msgs, "stream": False, "think": False, "keep_alive": KEEP_ALIVE,
                        "options": {"num_ctx": self.cfg.context_tokens, "temperature": 0,
                                    "num_predict": max_tokens}}
                r = self._post(f"{b.url}/api/chat", body, t)
                if r.status_code == 400 and "think" in r.text.lower():   # model without a thinking switch
                    body.pop("think")
                    r = self._post(f"{b.url}/api/chat", body, t)
                r.raise_for_status()
                data = r.json()
                text = data.get("message", {}).get("content", "")
                usage = {"prompt": int(data.get("prompt_eval_count") or 0), "answer": int(data.get("eval_count") or 0)}
            else:
                r = self._post(f"{b.url}/v1/chat/completions",
                               {"model": b.model, "messages": msgs, "temperature": 0,
                                "max_tokens": max_tokens, "stream": False}, t)
                r.raise_for_status()
                data = r.json()
                text = data["choices"][0]["message"]["content"] or ""
                u = data.get("usage") or {}
                usage = {"prompt": int(u.get("prompt_tokens") or 0), "answer": int(u.get("completion_tokens") or 0)}
        except httpx.TimeoutException as e:
            raise ModelError(f"{b.label} took too long to answer") from e
        except httpx.HTTPStatusError as e:
            hint = (" (this model may not be able to see pictures: set vision_model in config.toml)"
                    if images else "")
            raise ModelError(f"{b.label} returned an error: {e.response.text[:300]}{hint}") from e
        except httpx.HTTPError as e:
            self._backend = None
            raise ModelError(f"Lost contact with {b.label}: {e}") from e
        except (ValueError, KeyError, IndexError) as e:
            raise ModelError(f"{b.label} sent a reply that couldn't be read") from e
        text = _THINK.sub("", text).strip()
        if not text:
            raise ModelError(f"{b.label} returned an empty answer")
        return text, usage

    # ------------------------------------------------------------ embeddings (search by meaning)
    def embed(self, texts: list[str], model_name: str, query: bool = False) -> list[list[float]]:
        """One vector per text, from an embedding model (Ollama or LM Studio). query: the texts are questions,
        not texts to be found."""
        ask, tell = next((p for name, p in EMBED_PREFIX.items() if name in model_name.lower()), ("", ""))
        texts = [(ask if query else tell) + t for t in texts]
        b = self.backend()
        try:
            if b.kind == "ollama":
                r = self._post(f"{b.url}/api/embed", {"model": model_name, "input": texts,
                                                      "keep_alive": KEEP_ALIVE}, TIMEOUT_S)
                if r.status_code == 404:
                    raise ModelError(f"Embedding model {model_name!r} isn't installed. With Ollama: "
                                     f"ollama pull {model_name}")
                r.raise_for_status()
                vectors = r.json()["embeddings"]
            else:
                r = self._post(f"{b.url}/v1/embeddings", {"model": model_name, "input": texts}, TIMEOUT_S)
                r.raise_for_status()
                vectors = [d["embedding"] for d in r.json()["data"]]
        except httpx.TimeoutException as e:
            raise ModelError(f"{b.label} took too long to index") from e
        except httpx.HTTPStatusError as e:
            raise ModelError(f"Embedding failed: {e.response.text[:300]}") from e
        except httpx.HTTPError as e:
            self._backend = None
            raise ModelError(f"Lost contact with {b.label}: {e}") from e
        except (ValueError, KeyError, IndexError, TypeError) as e:
            raise ModelError("The embedding reply couldn't be read") from e
        if len(vectors) != len(texts):
            raise ModelError("The embedding reply had the wrong number of vectors")
        return vectors


def image_mime(data: bytes) -> str:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return "application/octet-stream"


def vision_model(cfg: Config, client: httpx.Client | None = None) -> LocalModel:
    """The model that looks at pictures: ``vision_model`` from the config, else the main one."""
    return LocalModel(cfg, client=client, name=cfg.vision_model or cfg.model)


def code_model(cfg: Config, client: httpx.Client | None = None) -> LocalModel:
    """The model that writes code: ``code_model`` from the config, else the main one."""
    return LocalModel(cfg, client=client, name=cfg.code_model or cfg.model)


def fast_model(cfg: Config, client: httpx.Client | None = None) -> LocalModel:
    """The model for quick jobs (hooks, gists): ``fast_model`` from the config, else the main one."""
    return LocalModel(cfg, client=client, name=cfg.fast_model or cfg.model)
