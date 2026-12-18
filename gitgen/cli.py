"""CLI 진입점: 옵션 해석 → Git 수집 → safe-mode → 프롬프트 → AI 호출 → 검증/후처리 → 출력."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from . import __version__, logger
from .ai_client import DEFAULT_MODELS, PROVIDERS, AIClient, resolve_api_key
from .config import AppConfig, Convention, load_config, load_convention_file
from .errors import ConfigError, GitGenError, NoChangesError, ResponseFormatError
from .formatter import render_changes, render_commit, render_pr, render_prompt
from .git_collector import GitChanges, collect_commit_changes, collect_pr_changes, ensure_repo_root
from .prompts import Prompt, build_commit_prompt, build_pr_prompt, build_retry_prompt
from .safe_mode import mask_text, sanitize_diff
from .validator import (
    check_commit_message, check_pr, finalize_commit, finalize_pr,
    parse_commit_response, parse_pr_response,
)

EPILOG = """\
사용 예시:
  python main.py commit                          커밋 메시지 생성
  python main.py commit -c "로그인 실패 시 무한 로딩 수정"   변경 이유를 함께 전달
  python main.py pr --base main                  main 대비 PR 제목/본문 생성
  python main.py commit --dry-run                API 호출 없이 전송될 프롬프트 확인
  python main.py commit -o msg.txt && git commit -e -F msg.txt   생성 결과로 커밋

환경변수:
  AI_API_KEY   (필수) AI API Key
  AI_PROVIDER  openai | anthropic | gemini   (기본: openai)
  AI_MODEL     사용할 모델 이름
  AI_BASE_URL  OpenAI 호환 API 주소 (선택)
"""


# ---------------------------------------------------------------------------
# 옵션 정의
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)

    ai = common.add_argument_group("AI API 파라미터")
    ai.add_argument("--provider", choices=PROVIDERS,
                    help="AI 서비스 (기본: openai, 또는 환경변수 AI_PROVIDER)")
    ai.add_argument("-m", "--model",
                    help="모델 이름 (기본: " + ", ".join(f"{p}={m}" for p, m in DEFAULT_MODELS.items()) + ")")
    ai.add_argument("-t", "--temperature", type=float,
                    help="0~2. 낮을수록 일관되고 보수적인 문장 (기본: 0.3)")
    ai.add_argument("--max-tokens", type=int, help="AI 응답 최대 토큰 수 (기본: 1024)")
    ai.add_argument("--timeout", type=float, help="API 응답 대기 시간(초) (기본: 30)")
    ai.add_argument("--base-url", help="API 주소 변경 (OpenAI 호환 서버 등)")

    pr = common.add_argument_group("프롬프트/컨벤션")
    pr.add_argument("-c", "--context", help="변경 이유나 요구사항. AI 입력 컨텍스트에 추가됩니다.")
    pr.add_argument("--lang", choices=("ko", "en"), help="생성 언어 (기본: ko)")
    pr.add_argument("--config", help="설정 파일 경로 (기본: 프로젝트 루트의 .ai-gitgen.yml)")
    pr.add_argument("--no-config", action="store_true", help=".ai-gitgen.yml 을 무시하고 기본값 사용")
    pr.add_argument("--convention", metavar="default|PATH",
                    help="팀 컨벤션 파일 지정. default 를 주면 기본 컨벤션(Conventional Commits) 사용")

    safe = common.add_argument_group("safe-mode (민감정보 보호)")
    safe.add_argument("--safe-mode", dest="safe_mode", action=argparse.BooleanOptionalAction, default=None,
                      help="민감정보 마스킹 + 전송량 제한 (기본: 켜짐). 끄려면 --no-safe-mode")
    safe.add_argument("--max-files", type=int, help="safe-mode 에서 전송할 최대 파일 수 (기본: 10)")
    safe.add_argument("--max-lines", type=int, help="safe-mode 에서 전송할 최대 diff 줄 수 (기본: 200)")
    safe.add_argument("--mask-pattern", action="append", default=[], metavar="NAME=REGEX",
                      help="추가 마스킹 정규표현식 (여러 번 사용 가능)")

    out = common.add_argument_group("출력")
    out.add_argument("--dry-run", action="store_true",
                     help="AI API 를 호출하지 않고 전송될 프롬프트만 출력 (비용 0)")
    out.add_argument("--raw", action="store_true", help="로그/구분선 없이 결과 텍스트만 출력")
    out.add_argument("-o", "--output", help="결과를 UTF-8 파일로 저장")
    out.add_argument("--regenerate", action="store_true",
                     help="형식 규칙 위반 시 후처리 대신 1회 재생성 시도 (API 최대 2회 호출)")
    out.add_argument("-v", "--verbose", action="store_true", help="디버그 로그 출력")

    parser = argparse.ArgumentParser(
        prog="python main.py",
        description="Git 변경 사항(git status / git diff)으로 커밋 메시지와 PR 초안을 생성합니다.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"ai-gitgen {__version__}")
    sub = parser.add_subparsers(dest="command", required=True, metavar="{commit,pr}")
    sub.add_parser("commit", parents=[common], help="커밋 메시지 생성",
                   formatter_class=argparse.RawDescriptionHelpFormatter, epilog=EPILOG)
    p_pr = sub.add_parser("pr", parents=[common], help="PR 제목/본문 초안 생성",
                          formatter_class=argparse.RawDescriptionHelpFormatter, epilog=EPILOG)
    p_pr.add_argument("--base", help="PR 기준 브랜치 (기본: main/master 자동 감지)")
    return parser


# ---------------------------------------------------------------------------
# 설정 합치기 + 값 검증
# ---------------------------------------------------------------------------

def resolve_config(args: argparse.Namespace, root: Path) -> AppConfig:
    cfg = load_config(root, args.config, use_file=not args.no_config)

    if args.convention:
        if args.convention.lower() == "default":
            cfg.convention = Convention()
        else:
            path = Path(args.convention)
            path = path if path.is_absolute() else root / path
            cfg.convention = load_convention_file(path)
            cfg.sources.append(f"{path} (convention)")

    ai = cfg.ai
    ai.provider = os.environ.get("AI_PROVIDER") or ai.provider
    ai.model = os.environ.get("AI_MODEL") or ai.model
    ai.base_url = os.environ.get("AI_BASE_URL") or ai.base_url

    # CLI 옵션이 가장 우선
    for name in ("provider", "model", "temperature", "max_tokens", "timeout", "base_url"):
        value = getattr(args, name)
        if value is not None:
            setattr(ai, name, value)
    if args.lang:
        cfg.language = args.lang
    if args.safe_mode is not None:
        cfg.safe_mode.enabled = args.safe_mode
    if args.max_files is not None:
        cfg.safe_mode.max_files = args.max_files
    if args.max_lines is not None:
        cfg.safe_mode.max_lines = args.max_lines
    for item in args.mask_pattern:
        name, sep, regex = item.partition("=")
        if not sep or not name or not regex:
            raise ConfigError(f"--mask-pattern 형식이 올바르지 않습니다: {item}", hint="예) --mask-pattern INTERNAL_URL='https://intra\\.\\S+'")
        cfg.safe_mode.extra_patterns.append({"name": name, "regex": regex})

    _validate(cfg)
    return cfg


def _validate(cfg: AppConfig) -> None:
    ai = cfg.ai
    if ai.provider not in PROVIDERS:
        raise ConfigError(f"지원하지 않는 provider 입니다: {ai.provider}", hint=f"사용 가능: {', '.join(PROVIDERS)}")
    max_temp = 1.0 if ai.provider == "anthropic" else 2.0
    if not 0 <= ai.temperature <= max_temp:
        raise ConfigError(f"--temperature 는 0 ~ {max_temp:g} 사이여야 합니다. (입력: {ai.temperature})")
    if not 64 <= ai.max_tokens <= 32000:
        raise ConfigError(f"--max-tokens 는 64 ~ 32000 사이여야 합니다. (입력: {ai.max_tokens})")
    if ai.timeout <= 0:
        raise ConfigError("--timeout 은 0보다 커야 합니다.")
    if cfg.safe_mode.max_files < 1 or cfg.safe_mode.max_lines < 10:
        raise ConfigError("--max-files 는 1 이상, --max-lines 는 10 이상이어야 합니다.")
    if cfg.language not in ("ko", "en"):
        raise ConfigError(f"language 는 ko 또는 en 이어야 합니다. (입력: {cfg.language})")
    cfg.safe_mode.rules()  # 정규표현식 오류를 미리 확인


# ---------------------------------------------------------------------------
# 실행 흐름
# ---------------------------------------------------------------------------

def _collect(args: argparse.Namespace, root: Path) -> GitChanges:
    if args.command == "commit":
        changes = collect_commit_changes(root)
        logger.info(f"Git status 수집 완료: {len(changes.files)}개 파일 변경 감지")
        logger.info(f"Git diff 수집 완료: {changes.diff_line_count}줄 (기준: {changes.source})")
    else:
        changes = collect_pr_changes(root, getattr(args, "base", None))
        base = f" (기준 브랜치: {changes.base})" if changes.base else ""
        logger.info(f"현재 브랜치: {changes.branch}{base}")
        logger.info(f"Git status/diff 수집 완료: {len(changes.files)}개 파일, "
                    f"{changes.diff_line_count}줄 (기준: {changes.source})")
    for note in changes.notes:
        logger.info(note)
    return changes


def _build_prompt(args: argparse.Namespace, cfg: AppConfig, changes: GitChanges) -> Prompt:
    diff, report = sanitize_diff(changes.diff, cfg.safe_mode)
    if cfg.safe_mode.enabled:
        logger.info(report.summary())
        if report.masked:
            detail = ", ".join(f"{k} {v}건" for k, v in sorted(report.masked.items()))
            logger.info(f"마스킹 내역: {detail}")
        if report.excluded_files:
            logger.info(f"내용 전송 제외 파일: {', '.join(report.excluded_files)}")
    else:
        logger.warn(report.summary())
        logger.warn("safe-mode 가 꺼져 있어 diff 원문(민감정보 포함 가능)이 외부 AI API 로 전송됩니다.")

    context = args.context
    if context and cfg.safe_mode.enabled:
        context, _ = mask_text(context, cfg.safe_mode.rules())

    builder = build_commit_prompt if args.command == "commit" else build_pr_prompt
    return builder(changes, diff, cfg.convention, cfg.language, context)


def _finalize(kind: str, text: str, cfg: AppConfig, paths: list[str]):
    if kind == "commit":
        return finalize_commit(parse_commit_response(text), cfg.convention, paths)
    return finalize_pr(parse_pr_response(text), cfg.convention, paths)


def _generate(args: argparse.Namespace, cfg: AppConfig, prompt: Prompt,
              changes: GitChanges, client: AIClient):
    """AI 호출 → 검증. --regenerate 면 위반 시 1회만 다시 요청한다 (최대 2회 호출)."""
    response = client.generate(prompt.system, prompt.user)
    if response.truncated:
        logger.warn("응답이 max_tokens 한도에서 잘렸을 수 있습니다. --max-tokens 값을 늘려 보세요.")

    try:
        result = _finalize(args.command, response.text, cfg, changes.paths)
        violations = result.violations
    except ResponseFormatError as exc:
        if not args.regenerate:
            raise
        result, violations = None, [exc.message]

    if violations and args.regenerate:
        logger.warn(f"형식 규칙 위반 {len(violations)}건 → 위반 내용을 알려 주고 1회 재생성합니다.")
        logger.info("AI API 재요청 중...")
        retry = build_retry_prompt(prompt, response.text, violations)
        response2 = client.generate(retry.system, retry.user)
        try:
            result2 = _finalize(args.command, response2.text, cfg, changes.paths)
            if result is None or len(result2.violations) <= len(result.violations):
                result = result2
        except ResponseFormatError:
            if result is None:
                raise
    return result


def _review_hint() -> str:
    return "생성된 문구는 초안입니다. 내용을 검토하고 필요한 부분을 다듬은 뒤 적용하세요."


def run(args: argparse.Namespace) -> int:
    root = ensure_repo_root(Path.cwd())
    cfg = resolve_config(args, root)
    for src in cfg.sources:
        logger.info(f"설정 파일 적용: {src}")
    logger.debug(f"convention={cfg.convention.name}, ai={cfg.ai}")

    api_key = None if args.dry_run else resolve_api_key(cfg.ai.provider)

    changes = _collect(args, root)
    prompt = _build_prompt(args, cfg, changes)

    if args.dry_run:
        print(render_changes(changes), flush=True)
        print(flush=True)
        print(render_prompt(prompt), flush=True)
        size = len(prompt.system) + len(prompt.user)
        logger.done(f"dry-run 완료: AI API 를 호출하지 않았습니다. (호출 0회, 프롬프트 {size:,}자)")
        return 0

    client = AIClient(
        provider=cfg.ai.provider, api_key=api_key, model=cfg.ai.model,
        temperature=cfg.ai.temperature, max_tokens=cfg.ai.max_tokens,
        timeout=cfg.ai.timeout, base_url=cfg.ai.base_url,
    )
    if client.ignores_temperature:
        logger.warn(f"{client.model} 모델은 temperature 를 지원하지 않아 요청에서 제외합니다.")
    logger.info(f"AI API 요청 중... (provider={client.provider}, model={client.model}, "
                f"temperature={client.temperature:g}, max_tokens={client.max_tokens})")
    result = _generate(args, cfg, prompt, changes, client)

    label = "커밋 메시지" if args.command == "commit" else "PR 초안"
    logger.done(f"{label} 생성 완료")
    tokens = ""
    if client.total_input_tokens or client.total_output_tokens:
        tokens = f" | 토큰 사용량: 입력 {client.total_input_tokens:,} / 출력 {client.total_output_tokens:,}"
    logger.info(f"AI API 호출 횟수: {client.call_count}회{tokens}")
    for fix in result.fixes:
        logger.info(f"후처리: {fix}")
    for warning in result.warnings:
        logger.warn(warning)

    if args.command == "commit":
        text = result.text
        checks = check_commit_message(text, cfg.convention.commit.subject_max,
                                      cfg.convention.commit.subject_recommended)
        pretty = render_commit(result)
    else:
        text = result.text
        checks = check_pr(result.title, result.body, cfg.convention.pr.title_max)
        pretty = render_pr(result)

    if args.raw:
        print(text, flush=True)
    else:
        print(render_changes(changes), flush=True)
        print(flush=True)
        print(pretty, flush=True)
        for ok, message in checks:
            logger.check(ok, message)
        logger.info(_review_hint())

    if args.output:
        out = Path(args.output)
        out.write_text(text + "\n", encoding="utf-8")
        logger.info(f"결과를 파일로 저장했습니다: {out}")
    return 0


def _ensure_utf8_when_redirected() -> None:
    """결과를 파일로 리다이렉트(>)할 때 Windows 기본 인코딩 대신 UTF-8 로 저장되게 한다."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure") and not stream.isatty():
            try:
                stream.reconfigure(encoding="utf-8")
            except (ValueError, OSError):
                pass


def main(argv: list[str] | None = None) -> int:
    _ensure_utf8_when_redirected()
    args = build_parser().parse_args(argv)
    logger.set_verbose(args.verbose)
    try:
        return run(args)
    except NoChangesError as exc:
        logger.info(exc.message)
        return exc.exit_code
    except GitGenError as exc:
        logger.error(exc.message, exc.hint)
        return exc.exit_code
    except KeyboardInterrupt:
        logger.error("사용자가 실행을 중단했습니다.")
        return 130
