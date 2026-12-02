"""Ollama HTTP 규약(/api/tags, /api/chat)을 흉내 내는 가짜 서버로 llm_client를 점검한다. (실제 모델 품질은 검증하지 않음)"""
import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

import llm_client
from errors import AppError


def fake_ollama(models=("qwen2.5:3b",), chat_status=200, reply="안녕하세요 [1]"):
    seen = {}

    class H(BaseHTTPRequestHandler):
        def _send(self, code, obj):
            data = json.dumps(obj).encode()
            self.send_response(code); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)

        def do_GET(self):
            self._send(200, {"models": [{"name": m} for m in models]})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen["body"] = body
            self._send(chat_status, {"message": {"role": "assistant", "content": f"  {reply}  "}} if chat_status == 200 else {})

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_port}", seen


def test_ready_and_chat_payload():
    srv, url, seen = fake_ollama()
    try:
        c = llm_client.OllamaClient(url=url, model="qwen2.5:3b")
        c.ensure_ready()
        out = c.chat([{"role": "user", "content": "hi"}])
        assert out == "안녕하세요 [1]"
        assert seen["body"]["model"] == "qwen2.5:3b" and seen["body"]["stream"] is False
        assert seen["body"]["options"]["temperature"] == 0.2
    finally:
        srv.shutdown()


def test_model_not_installed():
    srv, url, _ = fake_ollama(models=("llama3:8b",))
    try:
        with pytest.raises(AppError) as e:
            llm_client.OllamaClient(url=url, model="qwen2.5:3b").ensure_ready()
        assert e.value.code == "E-QA-03"
    finally:
        srv.shutdown()


def test_ollama_not_running():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
    c = llm_client.OllamaClient(url=f"http://127.0.0.1:{port}")
    with pytest.raises(AppError) as e:
        c.ensure_ready()
    assert e.value.code == "E-QA-02"
    with pytest.raises(AppError) as e:
        c.chat([{"role": "user", "content": "hi"}])
    assert e.value.code == "E-QA-02"


def test_chat_http_error():
    srv, url, _ = fake_ollama(chat_status=500)
    try:
        with pytest.raises(AppError) as e:
            llm_client.OllamaClient(url=url).chat([{"role": "user", "content": "hi"}])
        assert e.value.code == "E-QA-06"
    finally:
        srv.shutdown()


def test_prompt_contains_numbered_sources_and_rules():
    hits = [{"text": "본문A", "doc_name": "m.txt", "page": 3}, {"text": "본문B", "doc_name": "m.txt", "page": -1}]
    msgs = llm_client.build_messages("질문?", hits)
    assert "[1] 출처: m.txt (p.3)" in msgs[-1]["content"] and "[2] 출처: m.txt\n본문B" in msgs[-1]["content"]
    assert "모른다고" in msgs[0]["content"] and "[1]" in msgs[0]["content"]
