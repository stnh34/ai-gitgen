"""설정과 팀 컨벤션.

설정 값이 정해지는 우선순위 (아래로 갈수록 우선)
  1. 코드에 정의된 기본값 (이 파일)
  2. 프로젝트 루트의 .ai-gitgen.yml  (또는 --config 로 지정한 파일)
  3. --convention 으로 지정한 컨벤션 파일 (convention 항목만 덮어씀)
  4. 환경변수 AI_PROVIDER, AI_MODEL, AI_BASE_URL
  5. CLI 옵션 (--model, --temperature, --max-tokens ...)
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import ConfigError
from .safe_mode import SafeModePolicy

CONFIG_FILENAMES = (".ai-gitgen.yml", ".ai-gitgen.yaml")

DEFAULT_COMMIT_TYPES: dict[str, str] = {
    "feat": "새로운 기능 추가",
    "fix": "버그 수정",
    "docs": "문서만 변경",
    "style": "코드 동작에 영향 없는 포맷/스타일 변경",
    "refactor": "동작 변화 없는 코드 구조 개선",
    "test": "테스트 추가/수정",
    "perf": "성능 개선",
    "build": "빌드 시스템/의존성 변경",
    "ci": "CI 설정 변경",
    "chore": "그 밖의 설정, 스크립트 등 기타 작업",
}

REQUIRED_PR_SECTIONS = [
    ("why", "Why", "변경 배경: 왜 이 변경이 필요한가"),
    ("what", "What", "핵심 변경 사항: 무엇을 바꿨는가"),
    ("how_to_test", "How to Test", "테스트 방법: 리뷰어가 어떻게 확인할 수 있는가"),
]


@dataclass
class CommitConvention:
    types: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_COMMIT_TYPES))
    scope: str = "optional"  # required | optional | none
    title_format: str = "{type}({scope}): {subject}"
    body: bool = True
    max_bullets: int = 3
    subject_recommended: int = 50
    subject_max: int = 72
    rules: list[str] = field(default_factory=list)
    examples: list[str] = field(default_factory=list)


@dataclass
class PRExtraSection:
    title: str
    style: str = "bullet"  # bullet | checkbox
    items: list[str] = field(default_factory=list)  # 고정 항목 (있으면 AI 대신 이 항목 사용)
    guide: str = ""  # AI 에게 줄 작성 안내


@dataclass
class PRConvention:
    title_format: str = "{type}: {title}"
    title_max: int = 80
    tone: str = "간결하고 사실 중심의 문장. 과장 표현과 이모지 사용 금지."
    extra_sections: list[PRExtraSection] = field(default_factory=list)
    rules: list[str] = field(default_factory=list)
    examples: list[str] = field(default_factory=list)


@dataclass
class Convention:
    name: str = "default (Conventional Commits)"
    description: str = ""
    commit: CommitConvention = field(default_factory=CommitConvention)
    pr: PRConvention = field(default_factory=PRConvention)


@dataclass
class AIConfig:
    provider: str = "openai"
    model: str | None = None  # None 이면 provider 별 기본 모델
    temperature: float = 0.3
    max_tokens: int = 1024
    timeout: float = 30.0
    base_url: str | None = None


@dataclass
class AppConfig:
    ai: AIConfig = field(default_factory=AIConfig)
    language: str = "ko"
    safe_mode: SafeModePolicy = field(default_factory=SafeModePolicy)
    convention: Convention = field(default_factory=Convention)
    sources: list[str] = field(default_factory=list)  # 적용된 설정 파일 경로


# ---------------------------------------------------------------------------
# YAML 읽기
# ---------------------------------------------------------------------------

def load_yaml(path: Path) -> dict[str, Any]:
    try:
        import yaml  # PyYAML. 설정 파일을 쓸 때만 필요하므로 여기서 불러온다.
    except ImportError as exc:
        raise ConfigError(
            "설정 파일을 읽으려면 PyYAML 이 필요합니다.",
            hint="pip install -r requirements.txt",
        ) from exc
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except FileNotFoundError as exc:
        raise ConfigError(f"설정 파일을 찾을 수 없습니다: {path}") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"설정 파일 YAML 문법 오류 ({path}): {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"설정 파일의 최상위는 key: value 형태여야 합니다: {path}")
    return data


def find_config_file(root: Path) -> Path | None:
    for name in CONFIG_FILENAMES:
        candidate = root / name
        if candidate.is_file():
            return candidate
    return None


# ---------------------------------------------------------------------------
# dict -> dataclass 변환 (값 검증 포함)
# ---------------------------------------------------------------------------

def _get(data: dict, key: str, typ: type | tuple, where: str, default: Any = None) -> Any:
    if key not in data or data[key] is None:
        return default
    value = data[key]
    if typ is float and isinstance(value, int) and not isinstance(value, bool):
        value = float(value)
    if not isinstance(value, typ) or (typ is int and isinstance(value, bool)):
        type_name = typ.__name__ if isinstance(typ, type) else "/".join(t.__name__ for t in typ)
        raise ConfigError(f"설정 '{where}.{key}' 값의 형식이 올바르지 않습니다. ({type_name} 필요)")
    return value


def _str_list(data: dict, key: str, where: str) -> list[str] | None:
    value = _get(data, key, list, where)
    if value is None:
        return None
    for v in value:
        if isinstance(v, (dict, list)):
            raise ConfigError(
                f"설정 '{where}.{key}' 의 항목이 문자열이 아닙니다: {v}",
                hint='문장 안에 ": " 가 있으면 YAML 이 다르게 해석합니다. 항목을 "따옴표"로 감싸세요.',
            )
    return [str(v) for v in value]


def _apply_ai(cfg: AIConfig, data: dict) -> None:
    w = "ai"
    cfg.provider = _get(data, "provider", str, w, cfg.provider)
    cfg.model = _get(data, "model", str, w, cfg.model)
    cfg.temperature = _get(data, "temperature", float, w, cfg.temperature)
    cfg.max_tokens = _get(data, "max_tokens", int, w, cfg.max_tokens)
    cfg.timeout = _get(data, "timeout", float, w, cfg.timeout)
    cfg.base_url = _get(data, "base_url", str, w, cfg.base_url)


def _apply_safe_mode(policy: SafeModePolicy, data: dict) -> None:
    w = "safe_mode"
    policy.enabled = _get(data, "enabled", bool, w, policy.enabled)
    policy.max_files = _get(data, "max_files", int, w, policy.max_files)
    policy.max_lines = _get(data, "max_lines", int, w, policy.max_lines)
    policy.hard_max_chars = _get(data, "hard_max_chars", int, w, policy.hard_max_chars)
    extra_excludes = _str_list(data, "exclude_files", w)
    if extra_excludes:
        policy.exclude_files = list(dict.fromkeys(policy.exclude_files + extra_excludes))
    patterns = _get(data, "extra_patterns", list, w)
    if patterns:
        for p in patterns:
            if not isinstance(p, dict):
                raise ConfigError("safe_mode.extra_patterns 의 각 항목은 {name, regex} 형태여야 합니다.")
        policy.extra_patterns = policy.extra_patterns + patterns
    disabled = _str_list(data, "disable_patterns", w)
    if disabled:
        policy.disable_patterns = disabled


def build_convention(data: dict, base: Convention | None = None) -> Convention:
    conv = copy.deepcopy(base) if base else Convention()
    conv.name = _get(data, "name", str, "convention", conv.name)
    conv.description = _get(data, "description", str, "convention", conv.description)

    c = _get(data, "commit", dict, "convention", {})
    cc = conv.commit
    w = "convention.commit"
    types = _get(c, "types", (dict, list), w)
    if types is not None:
        if isinstance(types, list):
            types = {str(t): DEFAULT_COMMIT_TYPES.get(str(t), "") for t in types}
        if not types:
            raise ConfigError("convention.commit.types 는 1개 이상이어야 합니다.")
        cc.types = {str(k).lower(): str(v or "") for k, v in types.items()}
    cc.scope = _get(c, "scope", str, w, cc.scope)
    if cc.scope not in ("required", "optional", "none"):
        raise ConfigError("convention.commit.scope 는 required / optional / none 중 하나여야 합니다.")
    cc.title_format = _get(c, "title_format", str, w, cc.title_format)
    if "{subject}" not in cc.title_format:
        raise ConfigError("convention.commit.title_format 에는 {subject} 가 포함되어야 합니다.")
    cc.body = _get(c, "body", bool, w, cc.body)
    cc.max_bullets = _get(c, "max_bullets", int, w, cc.max_bullets)
    cc.subject_recommended = _get(c, "subject_recommended", int, w, cc.subject_recommended)
    cc.subject_max = _get(c, "subject_max", int, w, cc.subject_max)
    cc.rules = _str_list(c, "rules", w) or cc.rules
    cc.examples = _str_list(c, "examples", w) or cc.examples

    p = _get(data, "pr", dict, "convention", {})
    pc = conv.pr
    w = "convention.pr"
    pc.title_format = _get(p, "title_format", str, w, pc.title_format)
    if "{title}" not in pc.title_format:
        raise ConfigError("convention.pr.title_format 에는 {title} 이 포함되어야 합니다.")
    pc.title_max = _get(p, "title_max", int, w, pc.title_max)
    pc.tone = _get(p, "tone", str, w, pc.tone)
    pc.rules = _str_list(p, "rules", w) or pc.rules
    pc.examples = _str_list(p, "examples", w) or pc.examples
    sections = _get(p, "extra_sections", list, w)
    if sections is not None:
        pc.extra_sections = []
        required_titles = {t.lower() for _, t, _ in REQUIRED_PR_SECTIONS}
        for s in sections:
            if not isinstance(s, dict) or not s.get("title"):
                raise ConfigError("convention.pr.extra_sections 의 각 항목에는 title 이 필요합니다.")
            if str(s["title"]).lower() in required_titles:
                raise ConfigError(f"'{s['title']}' 섹션은 기본 필수 섹션이라 추가할 수 없습니다.")
            style = str(s.get("style", "bullet"))
            if style not in ("bullet", "checkbox"):
                raise ConfigError("extra_sections.style 은 bullet 또는 checkbox 여야 합니다.")
            pc.extra_sections.append(PRExtraSection(
                title=str(s["title"]), style=style,
                items=[str(i) for i in s.get("items") or []],
                guide=str(s.get("guide", "")),
            ))

    # 길이 규칙은 미션 요구사항보다 느슨해질 수 없도록 상한을 둔다.
    cc.subject_max = min(cc.subject_max, 72)
    cc.subject_recommended = min(cc.subject_recommended, cc.subject_max)
    pc.title_max = min(pc.title_max, 80)
    if cc.max_bullets < 1:
        raise ConfigError("convention.commit.max_bullets 는 1 이상이어야 합니다.")
    return conv


def load_convention_file(path: Path) -> Convention:
    data = load_yaml(path)
    section = data.get("convention", data)
    if not isinstance(section, dict):
        raise ConfigError(f"컨벤션 파일 형식이 올바르지 않습니다: {path}")
    return build_convention(section)


def build_config(data: dict) -> AppConfig:
    cfg = AppConfig()
    _apply_ai(cfg.ai, _get(data, "ai", dict, "root", {}))
    cfg.language = _get(data, "language", str, "root", cfg.language)
    _apply_safe_mode(cfg.safe_mode, _get(data, "safe_mode", dict, "root", {}))
    conv = _get(data, "convention", dict, "root")
    if conv:
        cfg.convention = build_convention(conv)
    return cfg


def load_config(root: Path, config_path: str | None = None, use_file: bool = True) -> AppConfig:
    """기본값 + 설정 파일을 합친 AppConfig 를 만든다. (CLI 옵션은 cli.py 에서 덮어씀)"""
    if not use_file:
        return AppConfig()
    path = Path(config_path) if config_path else find_config_file(root)
    if path is None:
        return AppConfig()
    if not path.is_absolute():
        path = root / path
    cfg = build_config(load_yaml(path))
    cfg.sources.append(str(path))
    return cfg
