"""What reaches the Claude API, with the `anthropic` library that is installed.

`MagicMock` accepts any argument, so the tests that use it could not see that anthropic 1.0 removed `temperature`
from `Messages.create`. Here the real library calls a small server on this machine.
"""

from __future__ import annotations

import json
import os
import threading
from http.server import BaseHTTPRequestHandler
from socketserver import TCPServer

import pytest

from synesis_coder.debug_log import DebugRecorder
from synesis_coder.llm_client import LLMClient

ASK = [{"role": "user", "content": "x"}]
USAGE = {"input_tokens": 1, "output_tokens": 1}
REFUSED = {"type": "invalid_request_error", "message": "`temperature` is deprecated for this model."}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, kind, text):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(text)))
        self.end_headers()
        self.wfile.write(text.encode("ascii"))

    def do_GET(self):  # the Models API gives nothing: the coder uses its own table
        self.reply(404, "application/json", "{}")

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append((self.headers.get_all("anthropic-version"), body))
        if body["model"] == "claude-new" and "temperature" in body:
            return self.reply(400, "application/json", json.dumps({"type": "error", "error": REFUSED}))
        block = {"type": "text", "text": '{"a": 1}'}
        message = {"id": "m", "type": "message", "role": "assistant", "model": body["model"], "content": [block],
                   "stop_reason": "end_turn", "stop_sequence": None, "usage": USAGE}
        if not body.get("stream"):
            return self.reply(200, "application/json", json.dumps(message))
        events = [
            {"type": "message_start", "message": {**message, "content": [], "stop_reason": None}},
            {"type": "content_block_start", "index": 0, "content_block": {**block, "text": ""}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": block["text"]}},
            {"type": "content_block_stop", "index": 0},
            {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": USAGE},
            {"type": "message_stop"},
        ]
        self.reply(200, "text/event-stream",
                   "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events))


@pytest.fixture
def calls(monkeypatch):
    """The calls that reached the server: for each one, its anthropic-version headers and its body."""
    for name in list(os.environ):
        if name.startswith(("ANTHROPIC_", "SYNESIS_CODER_")):
            monkeypatch.delenv(name)
    with TCPServer(("127.0.0.1", 0), Handler) as server:
        server.calls = []
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        monkeypatch.setenv("ANTHROPIC_BASE_URL", f"http://127.0.0.1:{server.server_address[1]}")
        monkeypatch.setenv("ANTHROPIC_API_KEY", "not-a-key")
        monkeypatch.setenv("no_proxy", "127.0.0.1")
        yield server.calls
        server.shutdown()


def default_version(client):
    return [client._client.default_headers["anthropic-version"]]


@pytest.mark.parametrize("max_tokens", [1000, 30000], ids=["create", "stream"])
def test_the_default_model_gets_the_temperature(calls, max_tokens):
    assert LLMClient().call(ASK, temperature=0.2, max_tokens=max_tokens) == '{"a": 1}'
    [(version, body)] = calls
    assert (body["model"], body["temperature"]) == ("claude-opus-4-6", 0.2)
    assert version == ["2023-06-01"]  # 2026-10-21, which anthropic 2.0 asks for, refuses the field
    assert body.get("stream", False) is (max_tokens == 30000)


def test_the_json_call_gets_the_temperature(calls):
    assert LLMClient().call_json(ASK, {"type": "object"}, temperature=0.0, max_tokens=1000) == {"a": 1}
    [(version, body)] = calls
    assert (body["temperature"], version) == (0.0, ["2023-06-01"])
    assert body["output_config"]["format"]["type"] == "json_schema"


def test_with_extended_thinking_the_api_and_the_debug_log_get_1(calls, monkeypatch):
    monkeypatch.setenv("SYNESIS_CODER_THINKING_BUDGET", "2000")
    recorder = DebugRecorder()
    LLMClient(recorder=recorder).call(ASK, temperature=0.0, max_tokens=1000)
    [(version, body)] = calls
    assert (body["temperature"], version) == (1.0, ["2023-06-01"])
    assert body["thinking"] == {"type": "enabled", "budget_tokens": 2000}
    assert recorder._llm_calls[0].temperature == 1.0


def test_a_model_that_refuses_temperature_keeps_the_version_of_the_library(calls):
    client = LLMClient(model="claude-opus-5-5")
    client.call(ASK, temperature=0.0, max_tokens=1000)
    [(version, body)] = calls
    assert "temperature" not in body and version == default_version(client)


def test_a_refused_temperature_is_removed_with_its_version(calls):
    client = LLMClient(model="claude-new")  # not in the table: the coder sends temperature first
    assert client.call(ASK, temperature=0.0, max_tokens=1000) == '{"a": 1}'
    [(_, first), (version, second)] = calls
    assert first["temperature"] == 0.0
    assert "temperature" not in second and version == default_version(client)
