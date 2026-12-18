"""최종 결과를 터미널에 보기 좋게 출력한다. (구분선/헤더로 구획 나누기)"""

from __future__ import annotations

import unicodedata

from .git_collector import GitChanges
from .prompts import Prompt, _status_label
from .validator import CommitResult, PRResult

WIDTH = 56


def display_width(text: str) -> int:
    """터미널에서 보이는 폭. 한글 같은 전각 문자는 2칸으로 센다."""
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)


def pad(text: str, width: int) -> str:
    return text + " " * max(width - display_width(text), 0)


def header(title: str) -> str:
    """=== Title ====... 형태의 구분선. 한글이 섞여도 길이를 일정하게 맞춘다."""
    left = f"=== {title} "
    return left + "=" * max(WIDTH - display_width(left), 3)


def footer() -> str:
    return "=" * WIDTH


def render_changes(changes: GitChanges) -> str:
    """변경 요약: AI 를 거치지 않은, git 이 알려 준 사실 그대로의 요약."""
    width = min(max((display_width(f.path) for f in changes.files), default=10), 48)
    lines = [header("Changes (변경 요약)")]
    lines.append(f"기준: {changes.source} | 브랜치: {changes.branch}")
    for f in changes.files:
        stat = "binary" if f.added is None else f"+{f.added} / -{f.deleted}"
        lines.append(f"  {pad(_status_label(f.status), 8)} {pad(f.path, width)}  ({stat})")
    lines.append(f"합계: 파일 {len(changes.files)}개, +{changes.total_added} / -{changes.total_deleted}줄")
    return "\n".join(lines)


def render_commit(result: CommitResult) -> str:
    return "\n".join([header("Commit Message"), result.text, footer()])


def render_pr(result: PRResult) -> str:
    return "\n".join([
        header("PR Title"), result.title, "",
        header("PR Body"), result.body, footer(),
    ])


def render_prompt(prompt: Prompt) -> str:
    return "\n".join([
        header("System Prompt"), prompt.system, "",
        header("User Prompt"), prompt.user, footer(),
    ])
