"""safe-mode: AI API 로 보내기 전에 diff 에서 민감정보를 지우고 양을 줄인다.

처리 순서 (safe-mode ON)
  1. 민감 파일 제외   .env, *.pem, *.key 같은 파일은 diff 내용 자체를 보내지 않는다.
  2. 패턴 마스킹     API Key, 토큰, 이메일, 전화번호 등을 [MASKED:종류] 로 바꾼다.
  3. 파일 수 제한    기본 최대 10개 파일까지만 보낸다.
  4. 줄 수 제한      기본 최대 200줄까지만 보낸다.

마스킹을 줄 수 제한보다 먼저 하는 이유: 여러 줄짜리 개인키 블록이 중간에서
잘리면 패턴이 맞지 않아 일부가 그대로 전송될 수 있기 때문이다.

safe-mode OFF 여도 비용 폭주를 막기 위해 전체 글자 수 상한(hard_max_chars)은 적용한다.
"""

from __future__ import annotations

import fnmatch
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Callable

from .errors import ConfigError

MASK = "[MASKED:{name}]"

DEFAULT_EXCLUDE_FILES = [
    ".env", ".env.*", "*.env",
    "*.pem", "*.key", "*.p12", "*.pfx", "*.jks", "*.keystore",
    "id_rsa*", "id_ed25519*", "*.ppk",
    "credentials*.json", "*secret*.json", "*secrets*.y*ml",
    # 내용이 길고 의미가 적은 자동 생성 파일 (토큰 절약)
    "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "Pipfile.lock",
]


@dataclass
class MaskRule:
    name: str
    pattern: re.Pattern
    # 일치한 부분을 무엇으로 바꿀지. None 이면 전체를 [MASKED:이름] 으로 바꾼다.
    replacer: Callable[[re.Match], str] | None = None

    def apply(self, text: str) -> tuple[str, int]:
        """마스킹을 적용하고 (결과 텍스트, 실제로 가린 개수)를 돌려준다."""
        count = 0

        def _sub(m: re.Match) -> str:
            nonlocal count
            new = MASK.format(name=self.name) if self.replacer is None else self.replacer(m)
            if new != m.group(0):
                count += 1
            return new

        return self.pattern.sub(_sub, text), count


# 대문자/숫자/_ 로만 된 값(AI_API_KEY 같은 환경변수 이름)은 대소문자를 구분해 판단하고,
# your_key / changeme 같은 자리표시자는 대소문자 구분 없이 판단한다.
_PLACEHOLDER = re.compile(
    r"^(?:\[MASKED:.*|[A-Z][A-Z0-9_]*|\$\{?\w+\}?|<[^>]*>|\*+"
    r"|(?i:x{3,}|your[_-]?\w*|changeme|none|null|true|false))$"
)


def is_placeholder(value: str) -> bool:
    """환경변수 이름(AI_API_KEY), ${VAR}, <YOUR_KEY>, xxxx 처럼 실제 비밀값이 아닌 값인지."""
    return bool(_PLACEHOLDER.match(value.strip()))


def _keep_key_mask_value(name: str, value_group: int) -> Callable[[re.Match], str]:
    """`password = "1234"` 에서 키 이름은 남기고 값만 가린다."""
    def _replace(m: re.Match) -> str:
        if is_placeholder(m.group(value_group)):
            return m.group(0)
        start, end = m.span(value_group)
        s0 = m.start()
        whole = m.group(0)
        return whole[: start - s0] + MASK.format(name=name) + whole[end - s0:]
    return _replace


SECRET_WORDS = r"(?:api[_-]?key|secret|passw(?:or)?d|pwd|token|access[_-]?key|private[_-]?key|client[_-]?secret)"

DEFAULT_RULES: list[MaskRule] = [
    MaskRule("PRIVATE_KEY", re.compile(
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----")),
    MaskRule("API_KEY", re.compile(r"\bsk-(?:proj-|ant-[a-z0-9]+-)?[A-Za-z0-9_\-]{20,}")),
    MaskRule("AWS_KEY", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    MaskRule("GITHUB_TOKEN", re.compile(
        r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{22,})\b")),
    MaskRule("GOOGLE_KEY", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    MaskRule("SLACK_TOKEN", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b")),
    MaskRule("JWT", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")),
    MaskRule("BEARER_TOKEN", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/\-]{20,}=*")),
    # 따옴표로 감싼 비밀값 대입: API_KEY = "abcd..." / "password": "1234"
    MaskRule("SECRET", re.compile(
        rf"(?i)[\"']?\w*{SECRET_WORDS}\w*[\"']?\s*[:=]\s*([\"'])([^\"'\n]{{4,}})\1"),
        _keep_key_mask_value("SECRET", 2)),
    # .env 형식: OPENAI_API_KEY=abcd (diff 의 +/- 접두사 포함, = 양옆 공백 없음)
    # 코드 표현식(os.environ["X"], get_key() 등)은 비밀값이 아니므로 제외한다.
    MaskRule("SECRET", re.compile(
        r"(?m)^([+\- ]?\s*(?:export\s+)?[A-Z0-9_]*(?:KEY|SECRET|PASSWORD|PASSWD|TOKEN)[A-Z0-9_]*=)"
        r"([^\s\"'#(\[{][^\s#()\[\]{}]{3,})(?=\s*(?:#.*)?$)"),
        _keep_key_mask_value("SECRET", 2)),
    MaskRule("EMAIL", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    MaskRule("RRN", re.compile(r"\b\d{6}-[1-4]\d{6}\b")),  # 주민등록번호
    MaskRule("PHONE", re.compile(r"\b01[016789]-?\d{3,4}-?\d{4}\b")),
    MaskRule("CARD_NUMBER", re.compile(r"\b(?:\d{4}[- ]){3}\d{4}\b")),
]


@dataclass
class SafeModePolicy:
    enabled: bool = True
    max_files: int = 10
    max_lines: int = 200
    exclude_files: list[str] = field(default_factory=lambda: list(DEFAULT_EXCLUDE_FILES))
    extra_patterns: list[dict] = field(default_factory=list)  # [{"name": ..., "regex": ...}]
    disable_patterns: list[str] = field(default_factory=list)  # 끌 기본 규칙 이름
    hard_max_chars: int = 60_000  # safe-mode 와 무관하게 항상 적용

    def rules(self) -> list[MaskRule]:
        disabled = {n.upper() for n in self.disable_patterns}
        rules = [r for r in DEFAULT_RULES if r.name not in disabled]
        for item in self.extra_patterns:
            name = str(item.get("name", "CUSTOM")).upper()
            regex = item.get("regex")
            if not regex:
                raise ConfigError(f"safe_mode.extra_patterns 의 '{name}' 에 regex 가 없습니다.")
            try:
                rules.append(MaskRule(name, re.compile(regex)))
            except re.error as exc:
                raise ConfigError(f"마스킹 정규표현식 '{name}' 이 올바르지 않습니다: {exc}") from exc
        return rules


@dataclass
class SanitizeReport:
    enabled: bool
    files_total: int = 0
    files_sent: int = 0
    lines_total: int = 0
    lines_sent: int = 0
    masked: Counter = field(default_factory=Counter)
    excluded_files: list[str] = field(default_factory=list)
    omitted_files: list[str] = field(default_factory=list)
    char_truncated: bool = False

    @property
    def masked_total(self) -> int:
        return sum(self.masked.values())

    def summary(self) -> str:
        if not self.enabled:
            text = f"safe-mode OFF: diff 원문 전송 ({self.lines_sent}/{self.lines_total}줄)"
            if self.char_truncated:
                text += ", 전체 글자 수 상한으로 일부 생략"
            return text
        parts = [
            f"마스킹 {self.masked_total}건",
            f"전송 파일 {self.files_sent}/{self.files_total}개",
            f"전송 diff {self.lines_sent}/{self.lines_total}줄",
        ]
        if self.excluded_files:
            parts.append(f"민감 파일 제외 {len(self.excluded_files)}개")
        return "safe-mode ON: " + ", ".join(parts)


_DIFF_HEADER = re.compile(r'^diff --git (?:"?a/)?(.*?)"? (?:"?b/)(.*?)"?$')


def split_diff_by_file(diff: str) -> list[tuple[str, str]]:
    """하나의 긴 diff 를 파일 단위 블록 [(경로, 블록 텍스트), ...] 로 나눈다."""
    blocks: list[tuple[str, list[str]]] = []
    for line in diff.splitlines(keepends=True):
        if line.startswith("diff --git "):
            m = _DIFF_HEADER.match(line.rstrip("\n"))
            path = m.group(2) if m else line.split()[-1]
            blocks.append((path, [line]))
        elif blocks:
            blocks[-1][1].append(line)
        else:
            blocks.append(("", [line]))
    return [(p, "".join(lines)) for p, lines in blocks]


def is_excluded(path: str, globs: list[str]) -> bool:
    name = path.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatch(name, g) or fnmatch.fnmatch(path, g) for g in globs)


def mask_text(text: str, rules: list[MaskRule]) -> tuple[str, Counter]:
    counts: Counter = Counter()
    for rule in rules:
        text, n = rule.apply(text)
        if n:
            counts[rule.name] += n
    return text, counts


def _limit_chars(text: str, limit: int) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    cut = text[:limit].rsplit("\n", 1)[0]
    return cut + f"\n[gitgen] 전송 글자 수 상한({limit}자)으로 이후 내용을 생략했습니다.\n", True


def sanitize_diff(diff: str, policy: SafeModePolicy) -> tuple[str, SanitizeReport]:
    """정책에 따라 diff 를 정리하고, 무엇을 했는지 보고서와 함께 돌려준다."""
    blocks = split_diff_by_file(diff)
    report = SanitizeReport(
        enabled=policy.enabled,
        files_total=len([b for b in blocks if b[0]]),
        lines_total=len(diff.splitlines()),
    )

    if not policy.enabled:
        text, report.char_truncated = _limit_chars(diff, policy.hard_max_chars)
        report.files_sent = report.files_total
        report.lines_sent = _count_diff_lines(text)
        return text, report

    rules = policy.rules()
    kept: list[str] = []
    sent_files = 0
    for path, block in blocks:
        # 1) 민감 파일 제외
        if path and is_excluded(path, policy.exclude_files):
            report.excluded_files.append(path)
            kept.append(f"diff --git a/{path} b/{path}\n"
                        "[safe-mode] 민감정보/자동 생성 파일로 분류되어 내용을 전송하지 않습니다.\n")
            continue
        # 3) 파일 수 제한
        if path and sent_files >= policy.max_files:
            report.omitted_files.append(path)
            continue
        # 2) 마스킹
        masked, counts = mask_text(block, rules)
        report.masked.update(counts)
        kept.append(masked)
        if path:
            sent_files += 1

    if report.omitted_files:
        names = ", ".join(report.omitted_files[:5]) + (" 등" if len(report.omitted_files) > 5 else "")
        kept.append(f"[safe-mode] 파일 수 제한({policy.max_files}개)으로 "
                    f"{len(report.omitted_files)}개 파일의 diff 를 생략했습니다: {names}\n")

    # 4) 줄 수 제한: 큰 파일 하나가 예산을 다 쓰지 않도록 파일별로 공평하게 나눈다.
    lines = _limit_lines(kept, policy.max_lines)

    text, report.char_truncated = _limit_chars(lines, policy.hard_max_chars)
    report.files_sent = sent_files
    report.lines_sent = _count_diff_lines(text)
    return text, report


def allocate_line_budget(sizes: list[int], budget: int) -> list[int]:
    """줄 수 예산을 파일별로 나눈다. 작은 파일은 전부 보내고, 남은 예산을 큰 파일끼리 나눈다.

    예) 예산 200줄, 파일 크기 [10, 30, 500] → [10, 30, 160]
    """
    alloc = [0] * len(sizes)
    remaining = budget
    order = sorted(range(len(sizes)), key=lambda i: sizes[i])
    for k, i in enumerate(order):
        share = remaining // (len(sizes) - k)
        alloc[i] = min(sizes[i], share)
        remaining -= alloc[i]
    return alloc


def _limit_lines(blocks: list[str], max_lines: int) -> str:
    split = [b.splitlines(keepends=True) for b in blocks]
    # 도구가 붙인 안내 줄은 예산에서 제외하고, 실제 diff 줄만 센다.
    sizes = [_count_diff_lines("".join(b)) for b in split]
    if sum(sizes) <= max_lines:
        return "".join(blocks)
    alloc = allocate_line_budget(sizes, max_lines)
    out: list[str] = []
    for block_lines, size, keep in zip(split, sizes, alloc):
        out.extend(block_lines[:keep] if keep < size else block_lines)
        if keep < size:
            out.append(f"[safe-mode] 줄 수 제한({max_lines}줄)으로 이 파일의 {size - keep}줄을 생략했습니다.\n")
    return "".join(out)


def _count_diff_lines(text: str) -> int:
    """도구가 붙인 안내 문구([safe-mode] ...)를 빼고 실제 diff 줄 수만 센다."""
    return sum(1 for line in text.splitlines() if not line.startswith(("[safe-mode]", "[gitgen]")))
