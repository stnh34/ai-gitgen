import socket

import pytest

from gitgen.ai_client import AIClient, resolve_api_key
from gitgen.errors import AIAPIError, APIKeyMissingError


def client(api, **kw) -> AIClient:
    return AIClient(provider="openai", api_key="secret-key-xyz", base_url=api.url, **kw)


# --- API Key -----------------------------------------------------------------

def test_missing_api_key():
    with pytest.raises(APIKeyMissingError, match="AI_API_KEY 환경변수가 설정되지 않았습니다"):
        resolve_api_key("openai")


def test_api_key_fallback_to_provider_env(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "abc")
    assert resolve_api_key("anthropic") == "abc"
    monkeypatch.setenv("AI_API_KEY", "main")
    assert resolve_api_key("anthropic") == "main"


# --- 요청 구성 ---------------------------------------------------------------

def test_build_request_openai():
    c = AIClient("openai", "k", model="m", temperature=0.5, max_tokens=300)
    url, headers, body = c.build_request("SYS", "USER")
    assert url == "https://api.openai.com/v1/chat/completions"
    assert headers["Authorization"] == "Bearer k"
    assert body["messages"] == [{"role": "system", "content": "SYS"}, {"role": "user", "content": "USER"}]
    assert (body["model"], body["temperature"], body["max_tokens"]) == ("m", 0.5, 300)


def test_build_request_anthropic():
    url, headers, body = AIClient("anthropic", "k").build_request("SYS", "USER")
    assert url.endswith("/v1/messages")
    assert headers["x-api-key"] == "k" and "anthropic-version" in headers
    assert body["system"] == "SYS" and body["messages"][0]["content"] == "USER"


def test_build_request_gemini():
    url, headers, body = AIClient("gemini", "k", model="gemini-2.5-flash", max_tokens=500).build_request("S", "U")
    assert url.endswith("/models/gemini-2.5-flash:generateContent")
    assert headers["x-goog-api-key"] == "k"
    assert body["generationConfig"]["maxOutputTokens"] == 500


# --- 응답 파싱 ---------------------------------------------------------------

def test_parse_anthropic_and_gemini_responses():
    a = AIClient("anthropic", "k").parse_response({
        "content": [{"type": "text", "text": "hi"}], "stop_reason": "max_tokens",
        "usage": {"input_tokens": 3, "output_tokens": 4}})
    assert (a.text, a.truncated, a.input_tokens) == ("hi", True, 3)
    g = AIClient("gemini", "k").parse_response({
        "candidates": [{"content": {"parts": [{"text": "yo"}]}, "finishReason": "STOP"}],
        "usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 6}})
    assert (g.text, g.truncated, g.output_tokens) == ("yo", False, 6)


def test_gemini_blocked_response():
    with pytest.raises(AIAPIError, match="SAFETY"):
        AIClient("gemini", "k").parse_response({"promptFeedback": {"blockReason": "SAFETY"}})


# --- 실제 HTTP 왕복 (로컬 가짜 서버) ------------------------------------------

def test_successful_call_counts_and_tokens(fake_api):
    fake_api.reply('{"ok": true}')
    c = client(fake_api, model="my-model", temperature=0.1, max_tokens=200)
    res = c.generate("SYS", "USER")
    assert res.text == '{"ok": true}'
    assert c.call_count == 1 and c.total_input_tokens == 120
    sent = fake_api.requests[0]
    assert sent["path"] == "/v1/chat/completions"
    assert sent["headers"]["Authorization"] == "Bearer secret-key-xyz"
    assert sent["body"]["model"] == "my-model" and sent["body"]["max_tokens"] == 200


@pytest.mark.parametrize("status, kind, text", [
    (401, "auth", "인증 실패"),
    (403, "permission", "권한 없음"),
    (404, "not_found", "찾을 수 없습니다"),
    (429, "rate_limit", "요청 한도 초과"),
    (500, "server", "AI 서버 오류"),
    (400, "bad_request", "잘못된 요청"),
])
def test_http_errors_are_explained(fake_api, status, kind, text):
    fake_api.reply({"error": {"message": "detail from server"}}, status=status)
    with pytest.raises(AIAPIError) as info:
        client(fake_api).generate("s", "u")
    assert info.value.kind == kind
    assert text in info.value.message and "detail from server" in info.value.message


def test_gemini_style_invalid_key_400_is_auth(fake_api):
    fake_api.reply({"error": {"message": "API key not valid. Please pass a valid API key."}}, status=400)
    with pytest.raises(AIAPIError) as info:
        client(fake_api).generate("s", "u")
    assert info.value.kind == "auth"


def test_api_key_never_leaks_in_error(fake_api):
    fake_api.reply({"error": {"message": "Incorrect API key provided: secret-key-xyz"}}, status=401)
    with pytest.raises(AIAPIError) as info:
        client(fake_api).generate("s", "u")
    assert "secret-key-xyz" not in info.value.message


def test_network_error():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    c = AIClient("openai", "k", base_url=f"http://127.0.0.1:{port}/v1", timeout=2)
    with pytest.raises(AIAPIError) as info:
        c.generate("s", "u")
    assert info.value.kind == "network" and "네트워크 오류" in info.value.message


def test_timeout(fake_api):
    fake_api.delay = 1.0
    fake_api.reply("{}")
    with pytest.raises(AIAPIError) as info:
        client(fake_api, timeout=0.2).generate("s", "u")
    assert info.value.kind == "timeout"


def test_non_json_response(fake_api):
    fake_api.responses.append((200, b"<html>gateway</html>"))
    with pytest.raises(AIAPIError) as info:
        client(fake_api).generate("s", "u")
    assert info.value.kind == "invalid_response"


def test_unexpected_json_structure(fake_api):
    fake_api.reply({"unexpected": True})
    with pytest.raises(AIAPIError) as info:
        client(fake_api).generate("s", "u")
    assert info.value.kind == "invalid_response"


def test_openai_reasoning_model_params():
    _, _, body = AIClient("openai", "k", model="gpt-5-mini", max_tokens=900).build_request("s", "u")
    assert "temperature" not in body and "max_tokens" not in body
    assert body["max_completion_tokens"] == 900
    _, _, body = AIClient("openai", "k", model="gpt-4o-mini").build_request("s", "u")
    assert "temperature" in body and "max_tokens" in body
