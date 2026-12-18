"""AI 기반 Git 커밋 메시지 / PR 초안 생성기.

사용법:
    python main.py commit     커밋 메시지 생성
    python main.py pr         PR 제목/본문 초안 생성
    python main.py --help     전체 옵션 보기
"""

import sys

from gitgen.cli import main

if __name__ == "__main__":
    sys.exit(main())
