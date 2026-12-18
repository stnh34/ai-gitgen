"""CLI 전체 흐름 테스트: 임시 Git 저장소 + 로컬 가짜 AI 서버."""

import json

from conftest import commit_all, git, write
from gitgen.cli import main

COMMIT_JSON = json.dumps({
    "type": "feat", "scope": "calc",
    "subject": "뺄셈 함수 추가",
    "body": ["calc.py 에 sub 함수 추가", "설정값을 settings.py 로 분리"],
}, ensure_ascii=False)

PR_JSON = json.dumps({
    "type": "feat", "title": "계산기 뺄셈 기능 추가",
    "why": ["덧셈만 지원해 뺄셈 요구를 처리할 수 없었습니다."],
    "what": ["calc.py 에 sub 함수 추가"],
    "how_to_test": ["python -c 'from calc import sub; print(sub(3, 1))' 실행 후 2 출력 확인"],
}, ensure_ascii=False)


def setup_changes(repo):
    write(repo, "calc.py", "def add(a, b):\n    return a + b\n")
    commit_all(repo)
    write(repo, "calc.py", "def add(a, b):\n    return a + b\n\n\ndef sub(a, b):\n    return a - b\n")
    write(repo, "settings.py", 'API_KEY = "sk-proj-AbCdEfGhIjKlMnOpQrStUvWx1234"\nOWNER = "dev.kim@example.com"\n')


def test_commit_end_to_end(git_repo, fake_api, capsys):
    setup_changes(git_repo)
    fake_api.reply(COMMIT_JSON)

    code = main(["commit"])
    out, err = capsys.readouterr()

    assert code == 0
    assert "[INFO] Git status 수집 완료: 2개 파일 변경 감지" in err
    assert "[INFO] Git diff 수집 완료:" in err
    assert "[INFO] AI API 요청 중..." in err
    assert "[DONE] 커밋 메시지 생성 완료" in err
    assert "[INFO] AI API 호출 횟수: 1회" in err
    assert "=== Changes" in out and "=== Commit Message" in out
    assert "feat(calc): 뺄셈 함수 추가\n\n- calc.py 에 sub 함수 추가" in out
    assert "[CHECK] FAIL" not in err
    assert len(fake_api.requests) == 1


def test_secrets_are_not_sent_in_safe_mode(git_repo, fake_api, capsys):
    setup_changes(git_repo)
    fake_api.reply(COMMIT_JSON)
    main(["commit"])
    sent = json.dumps(fake_api.requests[0]["body"], ensure_ascii=False)
    assert "sk-proj-AbCd" not in sent and "dev.kim@example.com" not in sent
    assert "[MASKED:API_KEY]" in sent


def test_secrets_are_sent_when_safe_mode_off(git_repo, fake_api, capsys):
    setup_changes(git_repo)
    fake_api.reply(COMMIT_JSON)
    main(["commit", "--no-safe-mode"])
    sent = json.dumps(fake_api.requests[0]["body"], ensure_ascii=False)
    assert "dev.kim@example.com" in sent
    assert "safe-mode 가 꺼져 있어" in capsys.readouterr().err


def test_cli_options_change_api_parameters(git_repo, fake_api, capsys):
    setup_changes(git_repo)
    fake_api.reply(COMMIT_JSON)
    main(["commit", "--model", "custom-model", "--temperature", "0.9", "--max-tokens", "333",
          "-c", "사용자 요청으로 뺄셈 지원"])
    body = fake_api.requests[0]["body"]
    assert (body["model"], body["temperature"], body["max_tokens"]) == ("custom-model", 0.9, 333)
    assert "사용자 요청으로 뺄셈 지원" in body["messages"][1]["content"]


def test_pr_end_to_end(git_repo, fake_api, capsys):
    write(git_repo, "calc.py", "def add(a, b):\n    return a + b\n")
    commit_all(git_repo)
    git(git_repo, "checkout", "-q", "-b", "feature/sub")
    write(git_repo, "calc.py", "def add(a, b):\n    return a + b\n\n\ndef sub(a, b):\n    return a - b\n")
    commit_all(git_repo, "feat: sub")
    fake_api.reply(PR_JSON)

    code = main(["pr"])
    out, err = capsys.readouterr()

    assert code == 0
    assert "[INFO] 현재 브랜치: feature/sub (기준 브랜치: main)" in err
    assert "[DONE] PR 초안 생성 완료" in err
    assert "=== PR Title" in out and "feat: 계산기 뺄셈 기능 추가" in out
    for header in ("## Why\n- ", "## What\n- ", "## How to Test\n- "):
        assert header in out
    assert "[CHECK] FAIL" not in err


def test_no_changes(git_repo, fake_api, capsys):
    write(git_repo, "a.py", "x = 1\n")
    commit_all(git_repo)
    assert main(["commit"]) == 0
    err = capsys.readouterr().err
    assert "[INFO] 변경 사항이 없습니다. 커밋 메시지를 생성하지 않고 종료합니다." in err
    assert fake_api.requests == []


def test_missing_api_key(git_repo, capsys):
    setup_changes(git_repo)
    assert main(["commit"]) == 5
    err = capsys.readouterr().err
    assert "[ERROR] AI_API_KEY 환경변수가 설정되지 않았습니다." in err
    assert 'export AI_API_KEY="YOUR_KEY"' in err


def test_api_auth_failure_message(git_repo, fake_api, capsys):
    setup_changes(git_repo)
    fake_api.reply({"error": {"message": "Incorrect API key provided"}}, status=401)
    assert main(["commit"]) == 5
    err = capsys.readouterr().err
    assert "[ERROR] 인증 실패(401)" in err and "Incorrect API key provided" in err


def test_not_repo_root(git_repo, fake_api, capsys, monkeypatch):
    (git_repo / "sub").mkdir()
    monkeypatch.chdir(git_repo / "sub")
    assert main(["commit"]) == 3
    assert "루트 디렉토리에서 실행해야 합니다" in capsys.readouterr().err


def test_dry_run_makes_no_api_call(git_repo, capsys):
    setup_changes(git_repo)
    assert main(["commit", "--dry-run"]) == 0
    out, err = capsys.readouterr()
    assert "=== System Prompt" in out and "=== User Prompt" in out
    assert "[MASKED:EMAIL]" in out
    assert "호출 0회" in err


def test_raw_and_output_file(git_repo, fake_api, capsys, tmp_path):
    setup_changes(git_repo)
    fake_api.reply(COMMIT_JSON)
    target = tmp_path / "msg.txt"
    main(["commit", "--raw", "-o", str(target)])
    out = capsys.readouterr().out
    assert out.startswith("feat(calc): 뺄셈 함수 추가\n\n- ")
    assert "===" not in out
    assert target.read_text(encoding="utf-8").startswith("feat(calc): 뺄셈 함수 추가")


def test_postprocess_fixes_invalid_response_with_single_call(git_repo, fake_api, capsys):
    setup_changes(git_repo)
    fake_api.reply(json.dumps({"type": "update", "subject": "x" * 120, "body": []}))
    assert main(["commit"]) == 0
    out, err = capsys.readouterr()
    title = out.split("=== Commit Message")[1].splitlines()[1]
    assert len(title) <= 72
    assert "[INFO] 후처리:" in err
    assert len(fake_api.requests) == 1


def test_regenerate_on_invalid_uses_at_most_two_calls(git_repo, fake_api, capsys):
    setup_changes(git_repo)
    fake_api.reply(json.dumps({"type": "feat", "title": "t", "why": [], "what": [], "how_to_test": []}))
    fake_api.reply(PR_JSON)
    assert main(["pr", "--regenerate"]) == 0
    out, err = capsys.readouterr()
    assert len(fake_api.requests) == 2
    assert "규칙 위반" in fake_api.requests[1]["body"]["messages"][1]["content"]
    assert "[INFO] AI API 호출 횟수: 2회" in err
    assert "덧셈만 지원해" in out


def test_convention_file_is_applied(git_repo, fake_api, capsys):
    setup_changes(git_repo)
    write(git_repo, ".ai-gitgen.yml", """
convention:
  name: team
  commit:
    types: [feat, fix, docs]
    scope: required
    title_format: "[{type}] {subject} ({scope})"
    rules: ["제목은 '~한다' 로 끝내지 않는다"]
  pr:
    title_format: "[{type}] {title}"
    extra_sections:
      - title: Checklist
        style: checkbox
        items: ["self review 완료"]
""")
    fake_api.reply(json.dumps({"type": "feat", "scope": "calc", "subject": "뺄셈 추가", "body": []},
                              ensure_ascii=False))
    assert main(["commit"]) == 0
    out, err = capsys.readouterr()
    assert "[feat] 뺄셈 추가 (calc)" in out
    assert "설정 파일 적용" in err
    assert "제목은 '~한다' 로 끝내지 않는다" in fake_api.requests[0]["body"]["messages"][1]["content"]

    fake_api.reply(PR_JSON)
    assert main(["pr"]) == 0
    out = capsys.readouterr().out
    assert "[feat] 계산기 뺄셈 기능 추가" in out and "## Checklist\n- [ ] self review 완료" in out

    fake_api.reply(COMMIT_JSON)
    main(["commit", "--convention", "default"])
    assert "feat(calc): 뺄셈 함수 추가" in capsys.readouterr().out


def test_invalid_option_values(git_repo, fake_api, capsys):
    setup_changes(git_repo)
    assert main(["commit", "--temperature", "5"]) == 4
    assert "--temperature" in capsys.readouterr().err
    assert main(["commit", "--max-tokens", "1"]) == 4


def test_generated_message_can_be_used_with_git_commit(git_repo, fake_api, capsys, tmp_path):
    """-o 로 저장한 결과를 그대로 git commit -F 에 넘겨 실제 커밋까지 되는지 확인."""
    setup_changes(git_repo)
    git(git_repo, "add", "-A")
    fake_api.reply(COMMIT_JSON)
    msg = tmp_path / "msg.txt"
    assert main(["commit", "-o", str(msg)]) == 0
    git(git_repo, "commit", "-q", "-F", str(msg))
    log = git(git_repo, "log", "-1", "--format=%B")
    assert log.startswith("feat(calc): 뺄셈 함수 추가\n\n- calc.py 에 sub 함수 추가")


def test_english_output_option(git_repo, fake_api, capsys):
    setup_changes(git_repo)
    fake_api.reply(json.dumps({"type": "feat", "subject": "Add subtract function", "body": []}))
    assert main(["commit", "--lang", "en"]) == 0
    system = fake_api.requests[0]["body"]["messages"][0]["content"]
    assert "출력 언어: English" in system and "imperative" in system
    assert "feat: Add subtract function" in capsys.readouterr().out
