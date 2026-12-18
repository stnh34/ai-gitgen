"""테스트 공용 도구.

- git_repo: 임시 폴더에 Git 저장소를 만들고 그 폴더로 이동한다.
- fake_api: 실제 AI 서버 대신 로컬에서 동작하는 가짜 OpenAI 호환 HTTP 서버.
  실제 네트워크/비용 없이 'HTTP 요청 → 응답 파싱 → 예외 처리' 전체 경로를 검증한다.
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True, encoding="utf-8").stdout


@pytest.fixture
def git_repo(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "tester@example.com")
    git(repo, "config", "user.name", "tester")
    git(repo, "config", "commit.gpgsign", "false")
    monkeypatch.chdir(repo)
    return repo


def write(repo: Path, path: str, content: str) -> None:
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")


def commit_all(repo: Path, message: str = "init") -> None:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)


class FakeAPI:
    """요청을 기록하고, 미리 넣어 둔 응답을 순서대로 돌려주는 가짜 AI 서버."""

    def __init__(self):
        self.requests: list[dict] = []
        self.responses: list[tuple[int, object]] = []
        self.delay = 0.0
        handler = self._make_handler()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/v1"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def reply(self, content: str | dict, status: int = 200) -> None:
        """content 가 문자열이면 OpenAI chat completion 형식으로 감싸서 돌려준다."""
        if isinstance(content, str):
            content = {
                "model": "fake-model",
                "choices": [{"message": {"role": "assistant", "content": content},
                             "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 120, "completion_tokens": 40},
            }
        self.responses.append((status, content))

    def _make_handler(self):
        api = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
                api.requests.append({"path": self.path, "headers": dict(self.headers), "body": body})
                if api.delay:
                    time.sleep(api.delay)
                status, payload = api.responses.pop(0) if api.responses else (500, {"error": {"message": "no reply"}})
                raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *args):
                pass

        return Handler

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def fake_api(monkeypatch):
    api = FakeAPI()
    monkeypatch.setenv("AI_API_KEY", "test-key-1234567890")
    monkeypatch.setenv("AI_BASE_URL", api.url)
    monkeypatch.delenv("AI_PROVIDER", raising=False)
    monkeypatch.delenv("AI_MODEL", raising=False)
    yield api
    api.close()


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in ("AI_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY",
                 "AI_PROVIDER", "AI_MODEL", "AI_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
