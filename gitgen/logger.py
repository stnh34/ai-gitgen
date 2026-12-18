"""터미널 로그 출력 도우미.

진행 로그([INFO], [DONE], [WARN], [ERROR], [CHECK])는 표준 에러(stderr)로,
생성 결과(커밋 메시지, PR 초안)는 표준 출력(stdout)으로 내보낸다.
이렇게 나누면 터미널에서는 둘 다 보이지만,
`python main.py commit --raw > msg.txt` 처럼 결과만 파일로 받을 수 있다.
"""

from __future__ import annotations

import sys

_verbose = False


def set_verbose(enabled: bool) -> None:
    global _verbose
    _verbose = enabled


def _emit(level: str, message: str) -> None:
    print(f"[{level}] {message}", file=sys.stderr, flush=True)


def info(message: str) -> None:
    _emit("INFO", message)


def done(message: str) -> None:
    _emit("DONE", message)


def warn(message: str) -> None:
    _emit("WARN", message)


def check(ok: bool, message: str) -> None:
    _emit("CHECK", f"{'OK  ' if ok else 'FAIL'} {message}")


def debug(message: str) -> None:
    if _verbose:
        _emit("DEBUG", message)


def error(message: str, hint: str | None = None) -> None:
    _emit("ERROR", message)
    if hint:
        for line in hint.splitlines():
            print(line, file=sys.stderr, flush=True)
