"""AI 응답 해석 + 실무 규칙 검증 + 후처리(다듬기).

AI 는 지시를 대체로 따르지만 항상 지키지는 않는다. (제목이 너무 길거나,
type 을 빼먹거나, 섹션 하나를 비우는 등) 그래서 응답을 그대로 출력하지 않고:

  1. 해석(parse)   JSON 을 꺼낸다. JSON 이 깨졌으면 일반 텍스트로라도 해석한다.
  2. 검증(check)   길이/형식 규칙 위반을 violations 목록으로 모은다.
  3. 후처리(fix)   위반 사항을 코드로 고친다. (긴 제목 자르기, 누락 섹션 채우기 등)

규칙
  - 커밋 제목: 50자 이내 권장, 최대 72자
  - PR 제목: 최대 80자
  - PR 본문: ## Why / ## What / ## How to Test 헤더 필수, 섹션마다 불릿 1개 이상
"""

from __future__ import annotations

import json
import re
import textwrap
from collections import Counter
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from .config import REQUIRED_PR_SECTIONS, Convention
from .errors import ResponseFormatError

BODY_WRAP = 72
_BULLET_PREFIX = re.compile(r"^\s*(?:[-*•·+]\s+|\d+[.)]\s+|\[[ xX]\]\s+)")
_TYPE_PREFIX = re.compile(r"^\s*([A-Za-z]+)(?:\(([^)]*)\))?!?\s*:\s*(.+)$")
_CODE_FENCE = re.compile(r"^```[a-zA-Z]*\s*|\s*```$")
PLACEHOLDER = "(작성 필요) AI 가 이 섹션을 채우지 못했습니다. 직접 보완해 주세요."


# ---------------------------------------------------------------------------
# 공통 도우미
# ---------------------------------------------------------------------------

def extract_json(text: str) -> dict | None:
    """응답 텍스트에서 JSON 객체를 꺼낸다. 앞뒤 설명이나 ``` 가 붙어 있어도 처리한다."""
    cleaned = _CODE_FENCE.sub("", text.strip())
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        data = json.loads(cleaned[start:end + 1])
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def clean_line(text: object) -> str:
    """한 줄 텍스트 정리: 줄바꿈/중복 공백 제거, 감싼 따옴표·백틱 제거, 끝 마침표 제거."""
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    s = s.lstrip("#").strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'`":
        s = s[1:-1].strip()
    return s.rstrip(" .。")


def normalize_bullets(items: object) -> list[str]:
    """리스트/문자열 어느 쪽이 와도 '불릿 기호 없는 문장' 리스트로 정리한다."""
    if items is None:
        return []
    if isinstance(items, str):
        items = items.splitlines()
    if not isinstance(items, (list, tuple)):
        items = [items]
    result: list[str] = []
    for item in items:
        s = str(item or "").strip()
        while _BULLET_PREFIX.match(s):
            s = _BULLET_PREFIX.sub("", s, count=1)
        s = re.sub(r"\s+", " ", s).strip()
        if s and s not in result:
            result.append(s)
    return result


def shorten(text: str, limit: int) -> str:
    """limit 글자 이하로 자른다. 가능하면 단어 경계에서 자르고 말줄임표는 붙이지 않는다."""
    if len(text) <= limit:
        return text
    cut = text[:limit]
    space = cut.rfind(" ")
    if space >= limit * 0.6:
        cut = cut[:space]
    return cut.rstrip(" ,.;:-·/(")


def wrap_bullet(text: str, width: int = BODY_WRAP) -> list[str]:
    return textwrap.wrap(text, width=width, initial_indent="- ", subsequent_indent="  ",
                         break_long_words=False, break_on_hyphens=False) or ["- " + text]


def render_title(fmt: str, **values: str) -> str:
    title = fmt.format(**values)
    title = re.sub(r"\(\s*\)", "", title)  # scope 가 비었을 때 남는 "()" 제거
    return re.sub(r"\s+", " ", title).strip()


def guess_type(paths: list[str], allowed: dict[str, str]) -> str:
    """AI 가 허용되지 않은 type 을 줬을 때 파일 경로로 추정한다."""
    def all_match(pred) -> bool:
        return bool(paths) and all(pred(p) for p in paths)

    is_doc = lambda p: p.lower().endswith((".md", ".rst", ".txt")) or p.lower().startswith("docs/")
    is_test = lambda p: "test" in PurePosixPath(p).name.lower() or p.lower().startswith("tests/")
    for candidate, ok in (("docs", all_match(is_doc)), ("test", all_match(is_test))):
        if ok and candidate in allowed:
            return candidate
    for fallback in ("chore", "feat"):
        if fallback in allowed:
            return fallback
    return next(iter(allowed))


def guess_scope(paths: list[str]) -> str:
    """가장 많이 바뀐 최상위 디렉토리(없으면 파일 이름)를 scope 로 쓴다."""
    names = []
    for p in paths:
        parts = PurePosixPath(p).parts
        names.append(parts[0] if len(parts) > 1 else PurePosixPath(p).stem)
    if not names:
        return ""
    scope = Counter(names).most_common(1)[0][0].lower()
    return re.sub(r"[^a-z0-9_-]", "", scope.lstrip("."))


def _normalize_scope(scope: object) -> str:
    return re.sub(r"[^a-z0-9_./-]", "", str(scope or "").strip().lower())[:20]


# ---------------------------------------------------------------------------
# 커밋 메시지
# ---------------------------------------------------------------------------

@dataclass
class CommitResult:
    title: str
    body: list[str]  # 출력용 줄 (불릿 + 줄바꿈 적용 완료)
    bullets: list[str]  # 원본 불릿 문장
    violations: list[str] = field(default_factory=list)  # 후처리 전에 발견한 규칙 위반
    fixes: list[str] = field(default_factory=list)  # 코드가 고친 내용
    warnings: list[str] = field(default_factory=list)  # 권장 사항 미달 (자동 수정 안 함)

    @property
    def text(self) -> str:
        return self.title + ("\n\n" + "\n".join(self.body) if self.body else "")


def parse_commit_response(text: str) -> dict:
    data = extract_json(text)
    if data is not None:
        return {
            "type": data.get("type"),
            "scope": data.get("scope"),
            "subject": data.get("subject") or data.get("title") or data.get("summary"),
            "body": data.get("body") or data.get("bullets"),
            "_json": True,
        }
    # JSON 이 아니면: 첫 줄 = 제목, 나머지 불릿 줄 = 본문
    lines = [l for l in _CODE_FENCE.sub("", text.strip()).splitlines() if l.strip()]
    if not lines:
        raise ResponseFormatError("AI 응답이 비어 있습니다.", hint="--max-tokens 값을 늘리거나 다시 실행해 보세요.")
    return {"type": None, "scope": None, "subject": lines[0], "body": lines[1:], "_json": False}


def finalize_commit(raw: dict, convention: Convention, paths: list[str]) -> CommitResult:
    cc = convention.commit
    violations: list[str] = []
    fixes: list[str] = []
    warnings: list[str] = []

    if not raw.get("_json", True):
        violations.append("응답이 JSON 형식이 아닙니다.")

    subject = clean_line(raw.get("subject"))
    ctype = str(raw.get("type") or "").strip().lower()
    scope = _normalize_scope(raw.get("scope"))

    # AI 가 subject 안에 "feat(cli): ..." 를 통째로 넣은 경우 분리
    m = _TYPE_PREFIX.match(subject)
    if m and m.group(1).lower() in cc.types:
        ctype = ctype or m.group(1).lower()
        scope = scope or _normalize_scope(m.group(2))
        subject = clean_line(m.group(3))
    if not subject:
        raise ResponseFormatError("AI 응답에서 커밋 제목을 찾을 수 없습니다.",
                                  hint="다시 실행하거나 --temperature 를 낮춰 보세요.")

    if ctype not in cc.types:
        guessed = guess_type(paths, cc.types)
        violations.append(f"type '{ctype or '(없음)'}' 이(가) 허용 목록에 없습니다.")
        fixes.append(f"type 을 '{guessed}' 로 지정")
        ctype = guessed

    if cc.scope == "none" and scope:
        scope = ""
    elif cc.scope == "required" and not scope:
        scope = guess_scope(paths)
        violations.append("scope 가 비어 있습니다 (컨벤션상 필수).")
        fixes.append(f"scope 를 '{scope}' 로 지정")

    title = render_title(cc.title_format, type=ctype, scope=scope, subject=subject)
    if len(title) > cc.subject_max:
        violations.append(f"커밋 제목이 {len(title)}자로 최대 {cc.subject_max}자를 넘었습니다.")
        room = cc.subject_max - (len(title) - len(subject))
        subject = shorten(subject, max(room, 10))
        title = shorten(render_title(cc.title_format, type=ctype, scope=scope, subject=subject), cc.subject_max)
        fixes.append(f"커밋 제목을 {len(title)}자로 줄임")
    if len(title) > cc.subject_recommended:
        warnings.append(f"커밋 제목이 {len(title)}자로 권장 길이({cc.subject_recommended}자)보다 깁니다.")

    bullets = normalize_bullets(raw.get("body")) if cc.body else []
    if len(bullets) > cc.max_bullets:
        violations.append(f"본문 불릿이 {len(bullets)}개로 최대 {cc.max_bullets}개를 넘었습니다.")
        bullets = bullets[: cc.max_bullets]
        fixes.append(f"본문 불릿을 {cc.max_bullets}개로 줄임")

    body = [line for b in bullets for line in wrap_bullet(b)]
    return CommitResult(title, body, bullets, violations, fixes, warnings)


def check_commit_message(message: str, max_len: int = 72, recommended: int = 50) -> list[tuple[bool, str]]:
    """최종 커밋 메시지 텍스트를 다시 검사해 (통과 여부, 설명) 목록을 돌려준다."""
    lines = message.splitlines()
    title = lines[0] if lines else ""
    checks = [
        (bool(title.strip()), "커밋 제목 1줄 존재"),
        (len(title) <= max_len, f"커밋 제목 길이 {len(title)}자 (권장 {recommended}자 / 최대 {max_len}자)"),
    ]
    if len(lines) > 1:
        checks.append((lines[1] == "", "제목과 본문 사이 빈 줄"))
        body = lines[2:]
        has_bullet = any(l.startswith("- ") for l in body)
        checks.append((has_bullet, f"본문 불릿 {sum(l.startswith('- ') for l in body)}개 (최소 1개)"))
    return checks


# ---------------------------------------------------------------------------
# Pull Request
# ---------------------------------------------------------------------------

@dataclass
class PRResult:
    title: str
    sections: list[tuple[str, list[str], str]]  # (섹션 제목, 항목들, 스타일)
    violations: list[str] = field(default_factory=list)
    fixes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def body(self) -> str:
        blocks = []
        for title, items, style in self.sections:
            prefix = "- [ ] " if style == "checkbox" else "- "
            blocks.append(f"## {title}\n" + "\n".join(prefix + i for i in items))
        return "\n\n".join(blocks)

    @property
    def text(self) -> str:
        return f"{self.title}\n\n{self.body}"


_MD_HEADER = re.compile(r"^\s*#{1,6}\s*(.+?)\s*:?\s*$")


def _parse_markdown_pr(text: str) -> dict:
    """JSON 이 아닌 마크다운 응답에서 제목과 섹션을 최대한 찾아낸다."""
    keys = {t.lower(): k for k, t, _ in REQUIRED_PR_SECTIONS}
    result: dict = {"title": None, "_json": False}
    current = None
    for line in _CODE_FENCE.sub("", text.strip()).splitlines():
        header = _MD_HEADER.match(line)
        if header:
            name = header.group(1).split("(")[0].strip().lower()
            if name in keys:
                current = keys[name]
                result.setdefault(current, [])
                continue
            if result["title"] is None:
                result["title"] = header.group(1)
            current = None
            continue
        if current:
            result[current].append(line)
        elif result["title"] is None and line.strip():
            result["title"] = re.sub(r"^(?:pr\s*)?title\s*:\s*", "", line.strip(), flags=re.I)
    return result


def parse_pr_response(text: str) -> dict:
    data = extract_json(text)
    if data is None:
        if not text.strip():
            raise ResponseFormatError("AI 응답이 비어 있습니다.", hint="--max-tokens 값을 늘리거나 다시 실행해 보세요.")
        return _parse_markdown_pr(text)
    lowered = {str(k).lower().replace(" ", "_"): v for k, v in data.items()}
    return {
        "type": lowered.get("type"),
        "title": lowered.get("title"),
        "why": lowered.get("why"),
        "what": lowered.get("what"),
        "how_to_test": lowered.get("how_to_test") or lowered.get("test") or lowered.get("testing"),
        "extra": lowered.get("extra") if isinstance(lowered.get("extra"), dict) else {},
        "_json": True,
    }


def finalize_pr(raw: dict, convention: Convention, paths: list[str]) -> PRResult:
    pc = convention.pr
    allowed = convention.commit.types
    violations: list[str] = []
    fixes: list[str] = []
    warnings: list[str] = []

    if not raw.get("_json", True):
        violations.append("응답이 JSON 형식이 아닙니다.")

    title = clean_line(raw.get("title"))
    ptype = str(raw.get("type") or "").strip().lower()
    m = _TYPE_PREFIX.match(title)
    if m and m.group(1).lower() in allowed:
        ptype = ptype or m.group(1).lower()
        title = clean_line(m.group(3))
    if not title:
        raise ResponseFormatError("AI 응답에서 PR 제목을 찾을 수 없습니다.",
                                  hint="다시 실행하거나 --temperature 를 낮춰 보세요.")
    if ptype not in allowed:
        guessed = guess_type(paths, allowed)
        if "{type}" in pc.title_format:
            violations.append(f"PR type '{ptype or '(없음)'}' 이(가) 허용 목록에 없습니다.")
            fixes.append(f"PR type 을 '{guessed}' 로 지정")
        ptype = guessed

    full_title = render_title(pc.title_format, type=ptype, title=title)
    if len(full_title) > pc.title_max:
        violations.append(f"PR 제목이 {len(full_title)}자로 최대 {pc.title_max}자를 넘었습니다.")
        room = pc.title_max - (len(full_title) - len(title))
        full_title = shorten(render_title(pc.title_format, type=ptype, title=shorten(title, max(room, 10))),
                             pc.title_max)
        fixes.append(f"PR 제목을 {len(full_title)}자로 줄임")

    sections: list[tuple[str, list[str], str]] = []
    for key, header, _ in REQUIRED_PR_SECTIONS:
        items = normalize_bullets(raw.get(key))
        if not items:
            violations.append(f"'{header}' 섹션에 불릿이 없습니다.")
            items = [PLACEHOLDER]
            fixes.append(f"'{header}' 섹션에 직접 보완하라는 안내 불릿 추가")
        sections.append((header, items, "bullet"))

    extra = {str(k).lower(): v for k, v in (raw.get("extra") or {}).items()}
    for sec in pc.extra_sections:
        items = list(sec.items) or normalize_bullets(extra.get(sec.title.lower()))
        if not items:
            warnings.append(f"'{sec.title}' 섹션이 비어 있어 안내 문구를 넣었습니다.")
            items = [PLACEHOLDER]
        sections.append((sec.title, items, sec.style))

    return PRResult(full_title, sections, violations, fixes, warnings)


def check_pr(title: str, body: str, title_max: int = 80) -> list[tuple[bool, str]]:
    """최종 PR 제목/본문 텍스트를 다시 검사한다. (후처리가 제대로 됐는지 확인)"""
    checks = [
        (bool(title.strip()) and "\n" not in title, "PR 제목 1줄 존재"),
        (len(title) <= title_max, f"PR 제목 길이 {len(title)}자 (최대 {title_max}자)"),
    ]
    for _, header, _ in REQUIRED_PR_SECTIONS:
        match = re.search(rf"^## {re.escape(header)}\s*$(.*?)(?=^## |\Z)", body, re.M | re.S)
        bullets = len(re.findall(r"^- \S", match.group(1), re.M)) if match else 0
        checks.append((bool(match) and bullets >= 1, f"## {header} 섹션 (불릿 {bullets}개, 최소 1개)"))
    return checks
