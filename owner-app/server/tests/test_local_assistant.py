import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from keeper import assistant
from keeper.main import create_app
from .test_assistant import CONFIG


@pytest.fixture
def local_model(monkeypatch):
    """Keep real HTTP transport; replace only the external model server."""
    state = {
        "requests": [],
        "result": {"status": "answered", "answer": "자정까지 운영하므로 늦은 저녁에도 방문하실 수 있습니다."},
        "done_reason": "stop",
        "http_status": 200,
    }

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            state["requests"].append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            self.send_response(state["http_status"])
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({
                "model": "test-local-model",
                "message": {"role": "assistant", "content": json.dumps(state["result"], ensure_ascii=False)},
                "done": True,
                "done_reason": state["done_reason"],
            }).encode())

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("KEEPER_ASSISTANT_PROVIDER", "ollama")
    monkeypatch.setenv("KEEPER_OLLAMA_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("KEEPER_OLLAMA_MODEL", "test-local-model")
    try:
        yield state
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_device_endpoint_uses_the_configured_local_model(local_model, store, db_path, clock):
    store.client.put("/api/store/assistant", json=CONFIG, headers=store.login())
    # A fresh app must select the model from runtime configuration.
    with TestClient(create_app(db_path, clock=clock)) as client:
        response = client.post("/ingest/assistant/answer", json={"question": "늦은 저녁에도 들를 수 있나요?"}, headers={"X-Device-Key": store.device_key})

    assert response.json() == {"status": "answered", "answer": "자정까지 운영하므로 늦은 저녁에도 방문하실 수 있습니다.", "source": "llm"}
    path, request = local_model["requests"][0]
    assert path == "/api/chat"
    assert request["model"] == "test-local-model"
    assert request["stream"] is False
    assert request["format"]["properties"]["status"]["enum"] == ["answered", "needs_owner"]
    assert request["messages"][0]["role"] == "system"
    assert request["messages"][1]["role"] == "user"
    assert json.loads(request["messages"][1]["content"]) == {"Store information": CONFIG, "Customer question": "늦은 저녁에도 들를 수 있나요?"}
    assert store.device_key not in json.dumps(request)


@pytest.mark.parametrize("result, done_reason", [
    ({"status": "needs_owner", "answer": ""}, "stop"),
    ({"status": "answered", "answer": ""}, "stop"),
    ({"status": "answered", "answer": "잘린 답변"}, "length"),
    ({"status": "answered", "answer": "가" * 1001}, "stop"),
    ({"status": "unexpected", "answer": "잘못된 답변"}, "stop"),
    (["not an object"], "stop"),
])
def test_unknown_or_invalid_local_output_is_not_spoken(local_model, result, done_reason):
    local_model["result"] = result
    local_model["done_reason"] = done_reason
    provider = assistant.create_answer_provider()

    response = assistant.answer_question(CONFIG, "영업시간과 오늘 날씨 알려줘", provider)

    assert response.to_dict() == {"status": "needs_owner"}


def test_local_model_http_failure_does_not_break_the_kiosk(local_model):
    local_model["http_status"] = 503

    result = assistant.answer_question(CONFIG, "늦은 저녁에도 들를 수 있나요?", assistant.create_answer_provider())

    assert result.to_dict() == {"status": "needs_owner"}


def test_explicit_missing_openai_key_is_reported_at_startup(monkeypatch):
    monkeypatch.setenv("KEEPER_ASSISTANT_PROVIDER", "openai")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        assistant.create_answer_provider()


def test_unknown_provider_is_not_silently_disabled(monkeypatch):
    monkeypatch.setenv("KEEPER_ASSISTANT_PROVIDER", "typo")

    with pytest.raises(ValueError, match="KEEPER_ASSISTANT_PROVIDER"):
        assistant.create_answer_provider()
