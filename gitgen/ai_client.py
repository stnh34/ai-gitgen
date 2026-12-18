"""AI API REST 클라이언트.

SDK 를 쓰지 않고 requests 로 직접 HTTP POST 요청을 보낸다.
그래야 '요청 구성 → 전송 → 응답 파싱 → 예외 처리' 흐름이 코드에 그대로 드러난다.

  1. 요청 구성   URL, 헤더(인증), JSON 본문(model, messages, temperature, max_tokens)
  2. 전송        requests.post(..., timeout=...)
  3. 상태 코드   2xx 면 성공, 4xx/5xx 면 원인별 오류 메시지로 변환
  4. 응답 파싱   provider 마다 다른 JSON 구조에서 생성된 텍스트와 토큰 사용량을 꺼냄

지원 provider: openai(기본, OpenAI 호환 API 포함), anthropic, gemini
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any

import requests

from .errors import AIAPIError, APIKeyMissingError

API_KEY_ENV = "AI_API_KEY"
PROVIDER_KEY_ENV = {
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "gemini": "GEMINI_API_KEY",
}
DEFAULT_MODELS = {
    "openai": "gpt-4o-mini",
    "anthropic": "claude-haiku-4-5",
    "gemini": "gemini-2.5-flash",
}
DEFAULT_BASE_URLS = {
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta",
}
PROVIDERS = tuple(DEFAULT_MODELS)
# OpenAI 추론(reasoning) 모델은 temperature 를 지원하지 않고 max_tokens 대신 max_completion_tokens 를 쓴다.
OPENAI_REASONING_MODEL = re.compile(r"^(o\d|gpt-5)")


@dataclass
class AIResponse:
    text: str
    model: str
    finish_reason: str | None = None
    truncated: bool = False  # max_tokens 에 걸려 응답이 잘렸는지
    input_tokens: int | None = None
    output_tokens: int | None = None


def resolve_api_key(provider: str) -> str:
    """AI_API_KEY 를 먼저 보고, 없으면 provider 전용 환경변수(OPENAI_API_KEY 등)를 본다."""
    key = os.environ.get(API_KEY_ENV, "").strip()
    if not key:
        key = os.environ.get(PROVIDER_KEY_ENV.get(provider, ""), "").strip()
    if not key:
        raise APIKeyMissingError(
            f"{API_KEY_ENV} 환경변수가 설정되지 않았습니다.",
            hint=(
                f'예) export {API_KEY_ENV}="YOUR_KEY"            # macOS / Linux / Git Bash\n'
                f'    $env:{API_KEY_ENV}="YOUR_KEY"             # Windows PowerShell'
            ),
        )
    return key


class AIClient:
    def __init__(self, provider: str, api_key: str, model: str | None = None,
                 temperature: float = 0.3, max_tokens: int = 1024, timeout: float = 30.0,
                 base_url: str | None = None, session: requests.Session | None = None):
        if provider not in PROVIDERS:
            raise ValueError(f"지원하지 않는 provider: {provider}")
        self.provider = provider
        self.api_key = api_key
        self.model = model or DEFAULT_MODELS[provider]
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout = timeout
        self.base_url = (base_url or DEFAULT_BASE_URLS[provider]).rstrip("/")
        self.session = session or requests.Session()
        self.call_count = 0  # 이번 실행에서 API 를 몇 번 호출했는지 (비용 관리)
        self.total_input_tokens = 0
        self.total_output_tokens = 0

    @property
    def ignores_temperature(self) -> bool:
        return self.provider == "openai" and bool(OPENAI_REASONING_MODEL.match(self.model))

    # -- 1. 요청 구성 ---------------------------------------------------------
    def build_request(self, system: str, user: str) -> tuple[str, dict, dict]:
        """(URL, 헤더, JSON 본문)을 만든다. 실제 전송은 하지 않는다."""
        if self.provider == "openai":
            url = f"{self.base_url}/chat/completions"
            headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
            body = {
                "model": self.model,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                "temperature": self.temperature,
                "max_tokens": self.max_tokens,
                "response_format": {"type": "json_object"},  # JSON 으로만 답하도록 강제
            }
            if self.ignores_temperature:
                del body["temperature"]
                body["max_completion_tokens"] = body.pop("max_tokens")
        elif self.provider == "anthropic":
            url = f"{self.base_url}/messages"
            headers = {
                "x-api-key": self.api_key,
                "anthropic-version": "2023-06-01",
                "Content-Type": "application/json",
            }
            body = {
                "model": self.model,
                "system": system,
                "messages": [{"role": "user", "content": user}],
                "temperature": self.temperature,
                "max_tokens": self.max_tokens,
            }
        else:  # gemini
            url = f"{self.base_url}/models/{self.model}:generateContent"
            headers = {"x-goog-api-key": self.api_key, "Content-Type": "application/json"}
            generation: dict[str, Any] = {
                "temperature": self.temperature,
                "maxOutputTokens": self.max_tokens,
                "responseMimeType": "application/json",
            }
            if self.model.startswith("gemini-2.5-flash"):
                # 2.5 flash 는 '생각' 토큰도 max_tokens 를 소모하므로 꺼서 답변이 잘리지 않게 한다.
                generation["thinkingConfig"] = {"thinkingBudget": 0}
            body = {
                "systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": user}]}],
                "generationConfig": generation,
            }
        return url, headers, body

    # -- 2. 전송 + 3. 상태 코드 처리 -------------------------------------------
    def generate(self, system: str, user: str) -> AIResponse:
        url, headers, body = self.build_request(system, user)
        self.call_count += 1
        try:
            resp = self.session.post(url, headers=headers, json=body, timeout=self.timeout)
        except requests.exceptions.Timeout as exc:
            raise AIAPIError(
                "timeout", f"AI API 응답 시간 초과 ({self.timeout:g}초).",
                hint="네트워크 상태를 확인하거나 --timeout 값을 늘려 다시 시도하세요.",
            ) from exc
        except requests.exceptions.SSLError as exc:
            raise AIAPIError(
                "network", f"SSL 인증서 확인 실패: {self._safe(exc)}",
                hint="회사/학교 네트워크의 프록시나 보안 프로그램이 HTTPS 를 가로채는지 확인하세요.",
            ) from exc
        except requests.exceptions.ConnectionError as exc:
            raise AIAPIError(
                "network", f"네트워크 오류: AI API 서버({self.base_url})에 연결할 수 없습니다.",
                hint="인터넷 연결, 프록시/방화벽 설정, AI_BASE_URL 값을 확인하세요.",
            ) from exc
        except requests.exceptions.RequestException as exc:
            raise AIAPIError("unknown", f"AI API 요청 실패: {self._safe(exc)}") from exc

        if resp.status_code >= 400:
            raise self._http_error(resp)

        try:
            data = resp.json()
        except ValueError as exc:
            raise AIAPIError("invalid_response", "AI API 응답이 JSON 형식이 아닙니다.") from exc

        result = self.parse_response(data)
        self.total_input_tokens += result.input_tokens or 0
        self.total_output_tokens += result.output_tokens or 0
        return result

    # -- 4. 응답 파싱 ---------------------------------------------------------
    def parse_response(self, data: dict) -> AIResponse:
        try:
            if self.provider == "openai":
                choice = data["choices"][0]
                text = choice["message"].get("content") or ""
                reason = choice.get("finish_reason")
                usage = data.get("usage") or {}
                return AIResponse(text, data.get("model", self.model), reason, reason == "length",
                                  usage.get("prompt_tokens"), usage.get("completion_tokens"))
            if self.provider == "anthropic":
                text = "".join(b.get("text", "") for b in data["content"] if b.get("type") == "text")
                reason = data.get("stop_reason")
                usage = data.get("usage") or {}
                return AIResponse(text, data.get("model", self.model), reason, reason == "max_tokens",
                                  usage.get("input_tokens"), usage.get("output_tokens"))
            # gemini
            if not data.get("candidates"):
                block = (data.get("promptFeedback") or {}).get("blockReason", "알 수 없음")
                raise AIAPIError("invalid_response", f"AI 가 응답을 생성하지 않았습니다. (사유: {block})")
            cand = data["candidates"][0]
            parts = (cand.get("content") or {}).get("parts") or []
            text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
            reason = cand.get("finishReason")
            usage = data.get("usageMetadata") or {}
            return AIResponse(text, data.get("modelVersion", self.model), reason, reason == "MAX_TOKENS",
                              usage.get("promptTokenCount"), usage.get("candidatesTokenCount"))
        except (KeyError, IndexError, TypeError, AttributeError) as exc:
            raise AIAPIError(
                "invalid_response", f"AI API 응답 구조를 해석할 수 없습니다: {exc!r}",
                hint="--provider 값이 실제 사용하는 API 와 맞는지 확인하세요.",
            ) from exc

    # -- 오류 메시지 변환 ------------------------------------------------------
    def _http_error(self, resp: requests.Response) -> AIAPIError:
        code = resp.status_code
        api_msg = self._extract_error_message(resp)
        detail = f" - {api_msg}" if api_msg else ""

        if code == 401 or (code == 400 and "api key" in api_msg.lower()):
            return AIAPIError(
                "auth", f"인증 실패({code}): API Key 가 올바르지 않거나 만료되었습니다.{detail}",
                hint=f"{API_KEY_ENV} 값과 --provider(현재: {self.provider})가 같은 서비스의 것인지 확인하세요.",
                status_code=code)
        if code == 403:
            return AIAPIError(
                "permission", f"권한 없음(403): 이 API Key 로 요청한 모델/기능을 사용할 수 없습니다.{detail}",
                hint="계정의 모델 접근 권한이나 결제 상태를 확인하세요.", status_code=code)
        if code == 404:
            return AIAPIError(
                "not_found", f"요청 대상을 찾을 수 없습니다(404): 모델 '{self.model}' 또는 API 주소를 확인하세요.{detail}",
                hint="--model 값을 확인하세요.", status_code=code)
        if code == 429:
            return AIAPIError(
                "rate_limit", f"요청 한도 초과(429): 잠시 후 다시 시도하세요.{detail}",
                hint="짧은 시간에 반복 실행하지 말고, 크레딧/요금제 한도를 확인하세요.", status_code=code)
        if code >= 500:
            return AIAPIError(
                "server", f"AI 서버 오류({code}): 서비스 측 일시적 문제일 수 있습니다.{detail}",
                hint="잠시 후 다시 시도하세요.", status_code=code)
        return AIAPIError(
            "bad_request", f"잘못된 요청({code}){detail}",
            hint="--model, --temperature, --max-tokens 값이 해당 모델에서 허용되는지 확인하세요.",
            status_code=code)

    def _extract_error_message(self, resp: requests.Response) -> str:
        try:
            data = resp.json()
            err = data.get("error", data)
            msg = err.get("message") if isinstance(err, dict) else str(err)
        except (ValueError, AttributeError):
            msg = resp.text[:300]
        return self._safe(msg or "")

    def _safe(self, value: Any) -> str:
        """오류 메시지에 API Key 가 섞여 출력되지 않도록 가린다."""
        text = str(value)
        if self.api_key and len(self.api_key) >= 4:
            text = text.replace(self.api_key, "***")
        return text.strip()
