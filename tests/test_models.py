"""Check what we really send to OpenAI and Anthropic, using a small pretend server."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from langchain_core.messages import HumanMessage, SystemMessage

from desk.models import model_with
from desk.settings import settings
from desk.tools import get_order


@pytest.fixture
def providers(monkeypatch):
    seen = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            seen[self.path.split("?")[0]] = body
            if "messages" not in self.path:
                self.send_response(400)  # OpenAI is broken
                self.end_headers()
                return
            tool = {"type": "tool_use", "id": "t1", "name": "get_order", "input": {"order_id": "7"}}
            reply = {
                "id": "m1",
                "type": "message",
                "role": "assistant",
                "model": body["model"],
                "content": [{"type": "text", "text": "Let me look."}, tool],
                "stop_reason": "tool_use",
                "stop_sequence": None,
                "usage": {"input_tokens": 10, "output_tokens": 5},
            }
            data = json.dumps(reply).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    monkeypatch.setenv("OPENAI_BASE_URL", url)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", url)
    monkeypatch.setattr(settings, "openai_api_key", "x")
    monkeypatch.setattr(settings, "anthropic_api_key", "x")
    yield seen
    server.shutdown()


def test_falls_back_to_the_second_provider(providers):
    messages = [SystemMessage("You look up orders."), HumanMessage("Find order 7")]
    answer = model_with([get_order]).invoke(messages)
    assert answer.tool_calls[0]["name"] == "get_order"
    assert answer.tool_calls[0]["args"] == {"order_id": "7"}
    assert answer.usage_metadata["total_tokens"] == 15

    openai, anthropic = providers["/responses"], providers["/v1/messages"]
    assert openai["tools"][0]["name"] == "get_order"
    assert "context" not in json.dumps(openai["tools"]) + json.dumps(anthropic["tools"])
    assert anthropic["system"] == "You look up orders."
    assert "temperature" not in anthropic and "temperature" not in openai
