"""The chat behind the owner's own Inferni AI page: the backup for when Claude's usage has run out.

    inferni-token-saver --chat                                         this PC only, http://127.0.0.1:8783
    inferni-token-saver --chat --listen ADDRESS --allow ADDRESS        for the one computer that may ask

POST /api/chat {"messages": [...], "think": false} answers with one JSON object per line. Nothing is stored or logged.
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .assistant import Assistant
from .config import log
from .model import ModelError

PORT = 8783
MOST_BYTES = 1_000_000
MOST_WAITING = 5
WAIT_NOTE_SECONDS = 10   # while waiting, say so this often: quiet connections get closed on the way


class Busy:
    """One answer at a time: the graphics card has room for one long chat."""
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.count = 0
        self.guard = threading.Lock()

    def enter(self) -> bool:
        with self.guard:
            if self.count > MOST_WAITING:
                return False
            self.count += 1
            return True

    def leave(self) -> None:
        with self.guard:
            self.count -= 1


def clean(data: object, most_chars: int) -> list[dict]:
    """The messages to send on: only text from the owner and the model, the newest that fit. Raises ValueError."""
    messages = data.get("messages") if isinstance(data, dict) else None
    if not isinstance(messages, list) or not messages:
        raise ValueError("No message.")
    kept: list[dict] = []
    for message in reversed(messages):
        if (not isinstance(message, dict) or message.get("role") not in ("user", "assistant")
                or not isinstance(message.get("content"), str)):
            raise ValueError("Not a chat message.")
        most_chars -= len(message["content"])
        if most_chars < 0:
            break
        kept.insert(0, {"role": message["role"], "content": message["content"]})
    while kept and kept[0]["role"] != "user":
        kept.pop(0)
    if not kept or kept[-1]["role"] != "user" or not kept[-1]["content"].strip():
        raise ValueError("The last message is empty or too long.")
    return kept


class Handler(BaseHTTPRequestHandler):
    allow = frozenset({"127.0.0.1"})
    busy: Busy
    assistant: Assistant
    timeout = 60

    def log_message(self, *args: object) -> None:
        pass  # what is asked stays between the owner and the model

    def reply(self, status: int, data: dict) -> None:
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def line(self, data: dict) -> None:
        self.wfile.write(json.dumps(data).encode() + b"\n")
        self.wfile.flush()

    def do_POST(self) -> None:  # noqa: N802
        self.close_connection = True
        if self.client_address[0] not in self.allow:
            return self.reply(403, {"error": "Not allowed."})
        if self.path != "/api/chat":
            return self.reply(404, {"error": "Not found."})
        if self.headers.get("Content-Type", "").split(";")[0] != "application/json":  # a web page can't send this unasked
            return self.reply(415, {"error": "Not allowed."})
        try:
            size = int(self.headers.get("Content-Length") or 0)
            if not 0 < size <= MOST_BYTES:
                return self.reply(413, {"error": "This chat is too long. Start a new one."})
            data = json.loads(self.rfile.read(size))
            messages = clean(data, self.assistant.most_chars)
        except ValueError as e:
            broken = isinstance(e, (json.JSONDecodeError, UnicodeDecodeError))
            return self.reply(400, {"error": "Not a chat message." if broken else str(e)})
        if not self.busy.enter():
            return self.reply(503, {"error": "Too many questions are waiting. Try again in a minute."})
        try:
            self.stream(messages, data.get("think") is True)
        except (ConnectionError, TimeoutError):
            pass  # the page was closed, or Stop was pressed
        finally:
            self.busy.leave()

    def stream(self, messages: list[dict], think: bool) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.end_headers()
        while not self.busy.lock.acquire(timeout=WAIT_NOTE_SECONDS):
            self.line({"waiting": True})
        parts = self.assistant.answer(messages, think)
        try:
            while True:
                try:
                    part = next(parts, None)
                except (ModelError, OSError, ValueError) as e:
                    log(f"chat: {e}")
                    return self.line({"error": "The AI is not answering. Is Ollama running on the main PC?"})
                if part is None:
                    return None
                self.line(part)
        finally:
            parts.close()   # also stops the model when the owner pressed Stop
            self.busy.lock.release()


def make_server(assistant: Assistant, host: str = "127.0.0.1", port: int = PORT,
                allow: tuple[str, ...] | list[str] = ()) -> ThreadingHTTPServer:
    handler = type("ChatHandler", (Handler,), {"allow": frozenset({"127.0.0.1", *allow}), "busy": Busy(),
                                               "assistant": assistant})
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    return server
