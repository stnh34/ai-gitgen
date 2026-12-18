import json

import pytest

from gitgen.config import Convention, PRExtraSection
from gitgen.errors import ResponseFormatError
from gitgen.validator import (
    PLACEHOLDER, check_commit_message, check_pr, extract_json, finalize_commit, finalize_pr,
    normalize_bullets, parse_commit_response, parse_pr_response, shorten,
)


def commit(data: dict | str, conv: Convention | None = None, paths=("gitgen/cli.py",)):
    text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)
    return finalize_commit(parse_commit_response(text), conv or Convention(), list(paths))


def pr(data: dict | str, conv: Convention | None = None, paths=("gitgen/cli.py",)):
    text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)
    return finalize_pr(parse_pr_response(text), conv or Convention(), list(paths))


# --- 공통 --------------------------------------------------------------------

def test_extract_json_with_code_fence_and_noise():
    assert extract_json('설명입니다\n```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json("not json") is None


def test_normalize_bullets():
    assert normalize_bullets(["- a", "* b", "1. c", "- [ ] d", "", "a"]) == ["a", "b", "c", "d"]
    assert normalize_bullets("- x\n- y") == ["x", "y"]
    assert normalize_bullets(None) == []


def test_shorten_cuts_at_word_boundary():
    assert shorten("hello world again", 13) == "hello world"
    assert len(shorten("가" * 100, 50)) == 50


# --- 커밋 --------------------------------------------------------------------

def test_commit_normal():
    r = commit({"type": "feat", "scope": "cli", "subject": "커밋 메시지 자동 생성 기능 추가.",
                "body": ["- git diff 수집 로직 추가 (git_collector.py)", "AI 응답 검증 추가"]})
    assert r.title == "feat(cli): 커밋 메시지 자동 생성 기능 추가"
    assert r.body == ["- git diff 수집 로직 추가 (git_collector.py)", "- AI 응답 검증 추가"]
    assert r.violations == []
    assert r.text.splitlines()[1] == ""


def test_commit_without_scope_has_no_empty_parentheses():
    r = commit({"type": "fix", "scope": "", "subject": "버그 수정", "body": []})
    assert r.title == "fix: 버그 수정"
    assert r.body == []


def test_commit_title_over_72_is_shortened():
    long_subject = "아주 긴 제목 " * 20
    r = commit({"type": "feat", "scope": "", "subject": long_subject, "body": ["a"]})
    assert len(r.title) <= 72
    assert any("최대 72자" in v for v in r.violations)
    assert r.fixes


def test_commit_title_over_50_only_warns():
    subject = "가" * 52
    r = commit({"type": "feat", "subject": subject, "body": []})
    assert len(r.title) == 58
    assert r.violations == []
    assert any("권장 길이" in w for w in r.warnings)


def test_commit_invalid_type_is_guessed_from_paths():
    r = commit({"type": "update", "subject": "README 정리", "body": []}, paths=["README.md", "docs/a.md"])
    assert r.title.startswith("docs: ")
    assert r.violations


def test_commit_type_inside_subject_is_split():
    r = commit({"subject": "fix(api): 타임아웃 처리 수정", "body": []})
    assert r.title == "fix(api): 타임아웃 처리 수정"
    assert r.violations == []


def test_commit_scope_required_by_convention():
    conv = Convention()
    conv.commit.scope = "required"
    r = commit({"type": "feat", "scope": "", "subject": "기능 추가", "body": []}, conv,
               paths=["gitgen/a.py", "gitgen/b.py", "README.md"])
    assert r.title == "feat(gitgen): 기능 추가"


def test_commit_body_bullets_are_capped_and_wrapped():
    long = "단어 " * 40
    r = commit({"type": "feat", "subject": "x", "body": ["a", "b", "c", "d", long]})
    assert len(r.bullets) == 3
    r2 = commit({"type": "feat", "subject": "x", "body": [long]})
    assert all(len(line) <= 72 for line in r2.body)
    assert r2.body[0].startswith("- ") and r2.body[1].startswith("  ")


def test_commit_plain_text_fallback():
    r = commit("feat: 로그인 기능 추가\n\n- 로그인 API 추가\n- 테스트 추가")
    assert r.title == "feat: 로그인 기능 추가"
    assert r.bullets == ["로그인 API 추가", "테스트 추가"]
    assert "응답이 JSON 형식이 아닙니다." in r.violations


def test_commit_empty_response():
    with pytest.raises(ResponseFormatError):
        commit("   ")


def test_check_commit_message():
    checks = check_commit_message("feat: a\n\n- b")
    assert all(ok for ok, _ in checks)
    checks = check_commit_message("x" * 80)
    assert not all(ok for ok, _ in checks)


# --- PR ----------------------------------------------------------------------

def test_pr_normal():
    r = pr({"type": "feat", "title": "커밋/PR 자동 생성 기능 추가",
            "why": ["작성 시간 단축"], "what": ["git diff 수집", "PR 템플릿 적용"], "how_to_test": ["pytest 실행"]})
    assert r.title == "feat: 커밋/PR 자동 생성 기능 추가"
    assert r.body == ("## Why\n- 작성 시간 단축\n\n## What\n- git diff 수집\n- PR 템플릿 적용\n\n"
                      "## How to Test\n- pytest 실행")
    assert all(ok for ok, _ in check_pr(r.title, r.body))


def test_pr_missing_section_gets_placeholder():
    r = pr({"type": "fix", "title": "버그 수정", "why": [], "what": ["x"]})
    assert any("Why" in v for v in r.violations)
    assert any("How to Test" in v for v in r.violations)
    assert f"## Why\n- {PLACEHOLDER}" in r.body
    assert all(ok for ok, _ in check_pr(r.title, r.body))


def test_pr_title_over_80_is_shortened():
    r = pr({"type": "feat", "title": "매우 긴 PR 제목 " * 15, "why": ["a"], "what": ["b"], "how_to_test": ["c"]})
    assert len(r.title) <= 80
    assert r.fixes


def test_pr_markdown_fallback():
    text = "# feat: 로그인 추가\n\n## Why\n- 필요해서\n\n## What\n- 로그인 API\n\n## How to Test\n- pytest"
    r = pr(text)
    assert r.title == "feat: 로그인 추가"
    assert [s[1] for s in r.sections] == [["필요해서"], ["로그인 API"], ["pytest"]]


def test_pr_extra_sections_from_convention():
    conv = Convention()
    conv.pr.extra_sections = [
        PRExtraSection("Checklist", style="checkbox", items=["테스트 통과", "문서 수정"]),
        PRExtraSection("Notes", guide="리뷰 포인트"),
    ]
    r = pr({"type": "feat", "title": "t", "why": ["a"], "what": ["b"], "how_to_test": ["c"],
            "extra": {"Notes": ["cli.py 중점 리뷰"]}}, conv)
    assert "## Checklist\n- [ ] 테스트 통과\n- [ ] 문서 수정" in r.body
    assert "## Notes\n- cli.py 중점 리뷰" in r.body


def test_check_pr_detects_missing_header():
    checks = check_pr("t", "## Why\n- a\n\n## What\n- b")
    assert not checks[-1][0]
