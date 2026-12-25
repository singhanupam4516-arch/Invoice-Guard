"""Runs the whole graph through the real Ollama client against a small fake Ollama server."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from app import config
from app.graph import build_graph
from app.llm import LLMBrain
from app.tools import build_tools
from tests.test_graph import CFG, add_invoice, label


@pytest.fixture
def ollama(monkeypatch):
    replies, requests = [], []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            body = json.dumps({"model": "m", "created_at": "2026-01-01T00:00:00Z", "done": True, "done_reason": "stop",
                               "message": {"role": "assistant", "content": "", **replies.pop(0)}}).encode() + b"\n"
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(config, "LLM_PROVIDER", "ollama")
    monkeypatch.setattr(config, "LLM_MODEL", "qwen2.5:7b")
    monkeypatch.setattr(config, "OLLAMA_BASE_URL", f"http://127.0.0.1:{server.server_port}")
    yield replies, requests
    server.shutdown()


def start(db, kind):
    tools = build_tools(db)
    add_invoice(db, kind)
    return build_graph(db, LLMBrain(tools), InMemorySaver()).invoke({"invoice_id": "inv"}, CFG)


def test_clean_invoice_is_posted(db, ollama):
    replies, requests = ollama
    replies.append({"content": json.dumps(label("clean")["invoice"])})
    assert start(db, "clean")["status"] == "posted"
    assert requests[0]["options"]["num_ctx"] == config.OLLAMA_NUM_CTX
    assert "invoice_number" in requests[0]["format"]["properties"]


def test_agent_can_call_tools(db, ollama):
    replies, requests = ollama
    lab = label("short_delivery")
    replies += [
        {"content": json.dumps(lab["invoice"])},
        {"tool_calls": [{"function": {"name": "get_goods_receipts", "arguments": {"po_number": lab["invoice"]["po_number"]}}}]},
        {"content": "Fewer goods arrived than were billed."},
        {"content": json.dumps({"action": "hold", "summary": "s", "reasoning": "r", "evidence_ids": []})},
    ]
    state = start(db, "short_delivery")
    assert state["proposal"]["action"] == "hold" and state["evidence"] and state["__interrupt__"]
    assert "get_goods_receipts" in [t["function"]["name"] for t in requests[1]["tools"]]
