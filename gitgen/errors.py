"""프로그램 전체에서 사용하는 예외 클래스.

각 예외는 사용자에게 보여 줄 메시지(message)와 해결 방법(hint),
그리고 프로그램 종료 코드(exit_code)를 함께 가진다.
cli.py 가 이 예외들을 한 곳에서 잡아 [ERROR] 형식으로 출력한다.
"""

from __future__ import annotations


class GitGenError(Exception):
    """이 도구에서 발생하는 모든 예외의 부모 클래스."""

    exit_code = 1

    def __init__(self, message: str, hint: str | None = None):
        super().__init__(message)
        self.message = message
        self.hint = hint


class NoChangesError(GitGenError):
    """변경 사항이 없을 때. 오류가 아니라 정상 종료로 취급한다."""

    exit_code = 0


class GitError(GitGenError):
    """git 명령 실행 실패, Git 저장소가 아님, 루트 디렉토리가 아님 등."""

    exit_code = 3


class ConfigError(GitGenError):
    """설정 파일(.ai-gitgen.yml)이나 CLI 옵션 값이 잘못되었을 때."""

    exit_code = 4


class APIKeyMissingError(GitGenError):
    """AI_API_KEY 환경변수가 설정되지 않았을 때."""

    exit_code = 5


class AIAPIError(GitGenError):
    """AI API 호출 실패 (네트워크, 인증, 한도 초과, 서버 오류 등).

    kind 값으로 실패 유형을 구분한다:
    network, timeout, auth, permission, not_found, bad_request,
    rate_limit, server, invalid_response, unknown
    """

    exit_code = 5

    def __init__(self, kind: str, message: str, hint: str | None = None,
                 status_code: int | None = None):
        super().__init__(message, hint)
        self.kind = kind
        self.status_code = status_code


class ResponseFormatError(GitGenError):
    """AI 응답을 커밋/PR 형식으로 해석할 수 없을 때."""

    exit_code = 6
