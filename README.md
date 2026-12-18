# ai-gitgen

**Git 변경 사항으로 커밋 메시지와 Pull Request 초안을 만들어 주는 Python CLI 도구**

`git status` 와 `git diff` 결과를 모아 AI API 에 보내고, 실무 규칙(길이·템플릿)에 맞게 검증·후처리한 커밋 메시지와 PR 초안을 터미널에 출력합니다.

```bash
python main.py commit   # 커밋 메시지 생성
python main.py pr       # PR 제목 + 본문(Why / What / How to Test) 생성
```

---

## 목차
1. [주요 기능](#1-주요-기능)
2. [동작 흐름과 프로젝트 구조](#2-동작-흐름과-프로젝트-구조)
3. [설치](#3-설치)
4. [환경변수(API Key) 설정](#4-환경변수api-key-설정)
5. [사용법](#5-사용법)
6. [출력 예시](#6-출력-예시)
7. [출력 형식 검증 규칙](#7-출력-형식-검증-규칙)
8. [민감정보 보호 (safe-mode)](#8-민감정보-보호-safe-mode)
9. [비용과 요청 횟수 제한, 권장 사용법](#9-비용과-요청-횟수-제한-권장-사용법)
10. [팀 컨벤션 커스터마이징](#10-팀-컨벤션-커스터마이징)
11. [테스트](#11-테스트)
12. [문제 해결](#12-문제-해결)
13. [주의사항과 한계](#13-주의사항과-한계)

---

## 1. 주요 기능

| 기능 | 설명 |
|---|---|
| Git 변경 수집 | `git status`(파일 목록) + `git diff`(내용). staged 우선, 새 파일 포함, PR 은 `main...HEAD` 비교 |
| 커밋 메시지 생성 | `type(scope): 제목` 1줄 + 핵심 변경 불릿 1~3개 (변경 파일 이름 포함) |
| PR 초안 생성 | 제목 1줄 + `## Why` / `## What` / `## How to Test` 템플릿 본문 |
| 형식 검증·후처리 | 커밋 제목 72자, PR 제목 80자, 필수 섹션/불릿 검사 후 자동 보정. `--regenerate` 로 재생성도 가능 |
| AI API 연동 | REST 직접 호출. OpenAI(기본) / Anthropic / Gemini. 모델·temperature·max_tokens 를 CLI 옵션으로 변경 |
| 오류 처리 | API Key 없음, 네트워크 오류, 타임아웃, 401/403/404/429/5xx 를 원인별 메시지로 안내 |
| safe-mode (기본 ON) | API Key·토큰·이메일·전화번호 등 마스킹, `.env` 등 민감 파일 제외, 최대 10개 파일·200줄 전송 |
| 비용 관리 | 명령당 API 1회 호출(재생성 시 최대 2회), 호출 횟수·토큰 사용량 로그, `--dry-run`(호출 0회) |
| 팀 컨벤션 | `.ai-gitgen.yml` 또는 `--convention` 으로 type·scope·제목 형식·PR 추가 섹션 변경 |

## 2. 동작 흐름과 프로젝트 구조

```
python main.py commit
  │
  ├─ 1. 실행 위치 확인      git rev-parse --show-toplevel  (Git 프로젝트 루트인지)
  ├─ 2. API Key 확인        환경변수 AI_API_KEY
  ├─ 3. 변경 수집           git status / git diff   ─ 변경 없음 → "변경 사항이 없습니다" 후 종료
  ├─ 4. safe-mode           민감정보 마스킹, 민감 파일 제외, 파일/줄 수 제한
  ├─ 5. 프롬프트 조립       역할 + 규칙 + JSON 형식 + 파일 목록 + 변경 이유 + 팀 컨벤션 + diff
  ├─ 6. AI API 호출 (1회)   POST /chat/completions  (model, temperature, max_tokens)
  ├─ 7. 검증·후처리         길이/형식 규칙 검사 → 자동 보정 (또는 --regenerate 로 1회 재생성)
  └─ 8. 출력                변경 요약 / 커밋 메시지 / PR 초안 + [CHECK] 결과
```

```
ai-gitgen/
├── main.py                  # 실행 진입점
├── gitgen/
│   ├── cli.py               # CLI 옵션, 전체 실행 흐름
│   ├── git_collector.py     # git status / git diff 수집과 파싱
│   ├── safe_mode.py         # 민감정보 마스킹, 전송량 제한
│   ├── prompts.py           # 프롬프트 설계
│   ├── ai_client.py         # AI API REST 클라이언트 (요청/응답/예외)
│   ├── validator.py         # 응답 해석, 규칙 검증, 후처리
│   ├── formatter.py         # 터미널 출력 (구분선/헤더)
│   ├── config.py            # 설정 파일, 팀 컨벤션
│   ├── logger.py            # [INFO] [DONE] [WARN] [ERROR] 로그
│   └── errors.py            # 예외 클래스
├── tests/                   # pytest 105개 (실제 API 호출 없음)
├── examples/
│   ├── ai-gitgen.example.yml   # 전체 설정 예시
│   └── team-convention.yml     # 팀 컨벤션 예시
└── docs/
    ├── LEARNING.md          # 개념 정리 (REST 흐름, 파라미터, 프롬프트 설계, 검증)
    ├── SAFE_MODE.md         # safe-mode 정책 + ON/OFF 비교
    ├── CONVENTION.md        # 컨벤션 설정 + 적용 전/후 비교
    └── BONUS_PR_GUIDE.md    # 실제 리포지토리에 적용하기 가이드
```

## 3. 설치

**요구 사항**: Python 3.10 이상, Git

```bash
git clone https://github.com/<your-id>/ai-gitgen.git
cd ai-gitgen

# (권장) 가상환경
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate

pip install -r requirements.txt    # requests, PyYAML
```

설치 확인:
```bash
python main.py --help
```

## 4. 환경변수(API Key) 설정

API Key 는 **환경변수로만** 관리합니다. 코드나 설정 파일에 적지 마세요.

| 환경변수 | 필수 | 설명 |
|---|---|---|
| `AI_API_KEY` | ✅ | AI 서비스 API Key |
| `AI_PROVIDER` | | `openai`(기본) / `anthropic` / `gemini` |
| `AI_MODEL` | | 사용할 모델 (기본: openai `gpt-4o-mini`, anthropic `claude-haiku-4-5`, gemini `gemini-2.5-flash`) |
| `AI_BASE_URL` | | OpenAI 호환 API 주소를 쓸 때만 |

**macOS / Linux / Git Bash**
```bash
export AI_API_KEY="YOUR_KEY"
export AI_PROVIDER="openai"        # 선택
```

**Windows PowerShell**
```powershell
$env:AI_API_KEY="YOUR_KEY"
```

**Windows CMD**
```cmd
set AI_API_KEY=YOUR_KEY
```

터미널을 닫으면 사라집니다. 계속 쓰려면 `~/.zshrc` 나 `~/.bashrc` 에 `export` 줄을 추가하거나, Windows 는 "시스템 환경 변수 편집"에서 등록하세요.
`AI_API_KEY` 가 없으면 `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` / `GEMINI_API_KEY` 를 provider 에 맞게 찾습니다.

## 5. 사용법

> **Git 프로젝트의 루트 디렉토리에서 실행해야 합니다.** 하위 폴더에서 실행하면 루트로 이동하라는 오류가 납니다.

### 커밋 메시지 생성
```bash
git add .                                   # 커밋할 변경을 staged 로
python main.py commit
```
- staged 변경이 있으면 **그것만** 사용합니다. (= 실제로 커밋될 내용)
- staged 가 없으면 수정된 파일 + 새 파일 전체를 사용합니다.

### PR 제목/본문 생성
```bash
git checkout -b feature/login
# ... 작업 후 커밋 ...
python main.py pr                 # main(또는 master) 대비 변경
python main.py pr --base develop  # 기준 브랜치 지정
```
- 기준 브랜치 대비 **이 브랜치에서 커밋된 변경**(`git diff main...HEAD`)으로 작성합니다.
- 커밋된 차이가 없으면 아직 커밋하지 않은 변경으로 작성합니다.

### 다른 프로젝트에서 사용
이 도구는 **현재 터미널 위치의 Git 저장소**를 읽습니다. 다른 프로젝트 루트에서 경로로 실행하면 됩니다.
```bash
cd ~/projects/my-mission
python ~/tools/ai-gitgen/main.py commit
```

### 생성 결과를 실제 커밋/PR 에 적용
```bash
# 커밋: 파일로 저장 → 에디터에서 검토·수정 후 커밋 (-e)
python main.py commit -o msg.txt
git commit -e -F msg.txt

# 또는 로그 없이 결과만 출력해서 복사
python main.py commit --raw

# PR: 결과를 파일로 저장해 GitHub PR 작성 화면에 붙여넣기 (첫 줄 = 제목)
python main.py pr -o pr.md
```

### 옵션

| 옵션 | 기본값 | 설명 |
|---|---|---|
| `--provider` | `openai` | `openai` / `anthropic` / `gemini` |
| `-m`, `--model` | provider 별 기본 | 모델 이름 |
| `-t`, `--temperature` | `0.3` | 0~2 (anthropic 은 0~1). 낮을수록 일관된 결과 |
| `--max-tokens` | `1024` | 응답 최대 토큰 (64~32000) |
| `--timeout` | `30` | API 응답 대기 시간(초) |
| `--base-url` | | API 주소 변경 |
| `-c`, `--context` | | 변경 이유/요구사항. AI 입력에 추가되어 Why 품질이 좋아짐 |
| `--lang` | `ko` | `ko` / `en` |
| `--base` (pr) | 자동 감지 | PR 기준 브랜치 |
| `--safe-mode` / `--no-safe-mode` | ON | 민감정보 마스킹 + 전송량 제한 |
| `--max-files` | `10` | safe-mode 최대 전송 파일 수 |
| `--max-lines` | `200` | safe-mode 최대 전송 diff 줄 수 |
| `--mask-pattern NAME=REGEX` | | 추가 마스킹 정규표현식 (반복 가능) |
| `--config` / `--no-config` | `.ai-gitgen.yml` | 설정 파일 지정 / 무시 |
| `--convention` | | 컨벤션 파일 경로 또는 `default` |
| `--dry-run` | | API 호출 없이 전송될 프롬프트만 출력 |
| `--raw` | | 로그/구분선 없이 결과 텍스트만 출력 |
| `-o`, `--output` | | 결과를 UTF-8 파일로 저장 |
| `--regenerate` | | 형식 위반 시 1회 재생성 (최대 2회 호출) |
| `-v`, `--verbose` | | 디버그 로그 |

예시:
```bash
python main.py commit -m gpt-4o -t 0 --max-tokens 500
python main.py commit -c "로그인 실패 시 무한 로딩되던 문제 수정"
python main.py pr --provider anthropic --lang en
```

## 6. 출력 예시

> 아래 문구는 예시입니다. 실제 문구와 토큰 수는 변경 내용과 모델에 따라 매번 달라집니다.
> 진행 로그(`[INFO]` 등)는 stderr, 결과는 stdout 으로 출력되어 `--raw > 파일` 로 결과만 받을 수 있습니다.

### 커밋 메시지
```text
$ python main.py commit
[INFO] Git status 수집 완료: 3개 파일 변경 감지
[INFO] Git diff 수집 완료: 41줄 (기준: staged 변경 (git add 된 파일))
[INFO] safe-mode ON: 마스킹 1건, 전송 파일 3/3개, 전송 diff 41/41줄
[INFO] 마스킹 내역: EMAIL 1건
[INFO] AI API 요청 중... (provider=openai, model=gpt-4o-mini, temperature=0.3, max_tokens=1024)
[DONE] 커밋 메시지 생성 완료
[INFO] AI API 호출 횟수: 1회 | 토큰 사용량: 입력 1,184 / 출력 97
=== Changes (변경 요약) ================================
기준: staged 변경 (git add 된 파일) | 브랜치: feature/notify-retry
  수정     README.md        (+2 / -0)
  수정     app/notify.py    (+9 / -2)
  추가     tests_notify.py  (+8 / -0)
합계: 파일 3개, +19 / -2줄

=== Commit Message =====================================
feat(notify): 알림 전송 실패 시 재시도 기능 추가

- app/notify.py 의 send 에 retry 횟수만큼 재시도하는 로직 추가
- requests.post 에 timeout=5 를 지정해 무한 대기 방지
- tests_notify.py 에 재시도 횟수 검증 테스트 추가
========================================================
[CHECK] OK   커밋 제목 1줄 존재
[CHECK] OK   커밋 제목 길이 34자 (권장 50자 / 최대 72자)
[CHECK] OK   제목과 본문 사이 빈 줄
[CHECK] OK   본문 불릿 3개 (최소 1개)
[INFO] 생성된 문구는 초안입니다. 내용을 검토하고 필요한 부분을 다듬은 뒤 적용하세요.
```

### PR 제목/본문
```text
$ python main.py pr
[INFO] 현재 브랜치: feature/notify-retry (기준 브랜치: main)
[INFO] Git status/diff 수집 완료: 3개 파일, 41줄 (기준: 브랜치 비교 (main...HEAD))
[INFO] safe-mode ON: 마스킹 1건, 전송 파일 3/3개, 전송 diff 41/41줄
[INFO] 마스킹 내역: EMAIL 1건
[INFO] AI API 요청 중... (provider=openai, model=gpt-4o-mini, temperature=0.3, max_tokens=1024)
[DONE] PR 초안 생성 완료
[INFO] AI API 호출 횟수: 1회 | 토큰 사용량: 입력 1,402 / 출력 231
=== Changes (변경 요약) ================================
기준: 브랜치 비교 (main...HEAD) | 브랜치: feature/notify-retry
  수정     README.md        (+2 / -0)
  수정     app/notify.py    (+9 / -2)
  추가     tests_notify.py  (+8 / -0)
합계: 파일 3개, +19 / -2줄

=== PR Title ===========================================
feat: 알림 전송 재시도 및 타임아웃 추가

=== PR Body ============================================
## Why
- 네트워크 오류로 알림 전송이 한 번 실패하면 재시도 없이 유실되었습니다.
- 응답이 없는 경우 requests.post 가 무기한 대기할 수 있었습니다.

## What
- app/notify.py 의 send 에 retry 인자(기본 3회)와 재시도 반복문 추가
- requests.post 에 timeout=5 를 지정하고 성공 여부(True/False)를 반환
- tests_notify.py 에 실패 시 3회 호출되는지 검증하는 테스트 추가
- README.md 에 send 의 재시도 동작 설명 추가

## How to Test
- pytest tests_notify.py 실행 후 test_retry 통과 확인
- 잘못된 URL 로 send('test') 를 호출해 False 가 반환되는지 확인
========================================================
[CHECK] OK   PR 제목 1줄 존재
[CHECK] OK   PR 제목 길이 25자 (최대 80자)
[CHECK] OK   ## Why 섹션 (불릿 2개, 최소 1개)
[CHECK] OK   ## What 섹션 (불릿 4개, 최소 1개)
[CHECK] OK   ## How to Test 섹션 (불릿 2개, 최소 1개)
[INFO] 생성된 문구는 초안입니다. 내용을 검토하고 필요한 부분을 다듬은 뒤 적용하세요.
```

### 오류/예외 상황

```text
$ python main.py commit                       # API Key 미설정
[ERROR] AI_API_KEY 환경변수가 설정되지 않았습니다.
예) export AI_API_KEY="YOUR_KEY"            # macOS / Linux / Git Bash
    $env:AI_API_KEY="YOUR_KEY"             # Windows PowerShell

$ python main.py commit                       # 변경 사항 없음 (API 호출 안 함)
[INFO] 변경 사항이 없습니다. 커밋 메시지를 생성하지 않고 종료합니다.

$ python main.py commit                       # 잘못된 API Key
[ERROR] 인증 실패(401): API Key 가 올바르지 않거나 만료되었습니다. - Incorrect API key provided: ***
AI_API_KEY 값과 --provider(현재: openai)가 같은 서비스의 것인지 확인하세요.

$ python main.py commit                       # 인터넷 연결 없음
[ERROR] 네트워크 오류: AI API 서버(https://api.openai.com/v1)에 연결할 수 없습니다.
인터넷 연결, 프록시/방화벽 설정, AI_BASE_URL 값을 확인하세요.

$ cd src && python ../main.py commit          # 루트가 아닌 위치
[ERROR] 프로젝트 루트 디렉토리에서 실행해야 합니다. (현재 위치: /home/me/project/src)
cd "/home/me/project" 로 이동한 뒤 다시 실행하세요.
```

그 밖에 `429 요청 한도 초과`, `5xx AI 서버 오류`, `응답 시간 초과`, `404 모델 없음` 도 원인과 해결 방법을 함께 출력합니다.
종료 코드: `0` 성공/변경 없음, `3` Git 오류, `4` 설정 오류, `5` API Key/API 오류, `6` 응답 해석 실패.

## 7. 출력 형식 검증 규칙

AI 응답은 항상 규칙을 지키지는 않으므로, 결과를 그대로 출력하지 않고 **검증 → 후처리** 합니다.

| 대상 | 규칙 | 위반 시 |
|---|---|---|
| 커밋 제목 | 50자 이내 권장 | `[WARN]` 경고 |
| 커밋 제목 | **최대 72자** | 단어 경계에서 자동으로 줄임 |
| 커밋 type | 허용 목록 안 (feat, fix, docs ...) | 변경 파일로 추정 (예: `.md` 만 변경 → `docs`) |
| 커밋 본문 | 불릿 최대 3개, 한 줄 72자 | 개수 제한, 자동 줄바꿈 |
| PR 제목 | **최대 80자**, 1줄 | 자동으로 줄임 |
| PR 본문 | `## Why` / `## What` / `## How to Test` + 섹션별 불릿 1개 이상 | 빈 섹션에 `(작성 필요)` 안내 불릿 추가 |

- **기본은 후처리** (API 추가 호출 없음). `--regenerate` 를 주면 위반 내용을 AI 에 알려 주고 **1회 재생성**합니다. (최대 2회 호출)
- 템플릿 헤더는 AI 가 아니라 **코드가 조립**하므로 구조가 깨지지 않습니다.
- 최종 텍스트를 다시 검사해 `[CHECK] OK / FAIL` 로 보여 줍니다.

## 8. 민감정보 보호 (safe-mode)

`git diff` 는 외부 AI 서비스로 전송되므로, **기본으로 켜진 safe-mode** 가 전송 전에 다음을 처리합니다.

| 처리 | 기본 정책 |
|---|---|
| **(A) 마스킹** | API Key(`sk-...`, AWS, GitHub, Google, Slack), JWT, Bearer 토큰, 개인키 블록, `password = "..."` 형태의 비밀값, `.env` 형식 값, 이메일, 휴대폰 번호, 주민등록번호, 카드 번호 → `[MASKED:종류]` |
| **민감 파일 제외** | `.env*`, `*.pem`, `*.key`, `id_rsa*`, `credentials*.json` 등은 **내용 전송 안 함** |
| **(B) 일부만 전송** | **최대 10개 파일, 최대 200줄** (큰 파일이 예산을 독차지하지 않게 파일별로 공평 분배) |
| 항상 적용 | safe-mode 를 꺼도 전체 60,000자 상한 |

```bash
python main.py commit --dry-run          # 무엇이 전송되는지 먼저 확인 (API 호출 0회)
python main.py commit --max-files 5 --max-lines 100
python main.py commit --mask-pattern 'EMPLOYEE_ID=EMP-\d{6}'
python main.py commit --no-safe-mode     # 끄기 (경고 출력, 권장하지 않음)
```

정책 상세와 **ON/OFF 실제 비교 결과**는 [docs/SAFE_MODE.md](docs/SAFE_MODE.md) 를 참고하세요.
(예: ON 일 때 토큰·이메일·전화번호 252건 마스킹, 전송량 18,942자 → 9,998자)

> 마스킹은 알려진 형식만 찾습니다. **비밀정보는 애초에 커밋하지 않는 것**이 가장 중요합니다. `.env` 는 `.gitignore` 에 넣으세요.

## 9. 비용과 요청 횟수 제한, 권장 사용법

- **1회 실행 = API 1회 호출**이 기본입니다. `--regenerate` 를 줘도 **최대 2회**를 넘지 않습니다.
- 변경 사항이 없으면 API 를 **호출하지 않고** 종료합니다.
- 실행할 때마다 `AI API 호출 횟수` 와 `토큰 사용량(입력/출력)` 을 로그로 보여 줍니다.
- 자동 재시도는 하지 않습니다. 실패 원인을 보여 주고 사용자가 다시 실행하도록 해서 의도치 않은 반복 과금을 막습니다.

**권장 사용법**
1. 처음에는 `--dry-run` 으로 전송 내용을 확인합니다. (비용 0)
2. 커밋은 작게 나누세요. diff 가 작을수록 비용이 적고 메시지도 정확합니다.
3. 저렴한 기본 모델(`gpt-4o-mini` 등)로 충분합니다. 품질이 아쉬울 때만 `--model` 로 상위 모델을 쓰세요.
4. `-c "변경 이유"` 를 주면 같은 비용으로 Why 품질이 크게 좋아집니다.
5. 생성된 문구는 **최종 정답이 아닙니다.** 반드시 검토하고 `git commit -e` 로 다듬어 적용하세요.

## 10. 팀 컨벤션 커스터마이징

프로젝트 루트에 `.ai-gitgen.yml` 을 두거나 `--convention 파일` 로 지정하면 팀 규칙이 **프롬프트(내용)** 와 **후처리(형식)** 에 함께 반영됩니다.

```yaml
convention:
  name: codyssey-team
  commit:
    types: {feat: 새로운 기능, fix: 버그 수정, docs: 문서, refactor: 구조 개선, test: 테스트, chore: 기타}
    scope: required                          # required | optional | none
    title_format: "{type}({scope}): {subject}"
    rules: ["제목은 '~ 추가', '~ 수정' 처럼 명사형으로 끝낸다."]
    examples: ["feat(css): 카드 레이아웃을 grid 로 변경"]
  pr:
    title_format: "[{type}] {title}"
    tone: "존댓말로 간결하게"
    extra_sections:
      - title: Checklist
        style: checkbox
        items: ["로컬에서 실행해 동작을 확인했습니다"]
```

```bash
python main.py commit --convention examples/team-convention.yml
python main.py commit --convention default      # 기본 컨벤션으로 비교
```

| 컨벤션 항목 | default | 예시 팀 컨벤션 |
|---|---|---|
| PR 제목 | `feat: 제목` | `[feat] 제목` |
| scope | 선택 | 필수 (비면 변경 폴더명으로 자동 지정) |
| PR 추가 섹션 | 없음 | Review Point, Checklist |

전체 항목, 적용 전/후 비교 결과는 [docs/CONVENTION.md](docs/CONVENTION.md), 예시 파일은 [examples/team-convention.yml](examples/team-convention.yml) 을 참고하세요.

## 11. 테스트

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```

- **실제 AI API 를 호출하지 않습니다.** 로컬에 가짜 AI 서버를 띄워 HTTP 요청/응답 전체 과정을 검증합니다.
- 임시 Git 저장소를 만들어 staged/unstaged/새 파일/브랜치 비교/첫 커밋 등 실제 git 동작을 테스트합니다.
- 401·403·404·429·500, 타임아웃, 네트워크 오류, 잘못된 JSON, API Key 누출 방지, safe-mode 마스킹, 길이 후처리, 재생성(최대 2회), 컨벤션 적용 등 **105개 테스트**.
- GitHub Actions 에서 Python 3.10 ~ 3.13 으로 자동 실행됩니다.

## 12. 문제 해결

| 증상 | 해결 |
|---|---|
| `AI_API_KEY 환경변수가 설정되지 않았습니다` | [4. 환경변수 설정](#4-환경변수api-key-설정). 새 터미널을 열었다면 다시 설정 |
| `인증 실패(401)` | 키 오타, 만료 확인. Anthropic/Gemini 키라면 `--provider` 도 맞춰야 함 |
| `요청 한도 초과(429)` | 잠시 후 재실행. 크레딧/결제 상태 확인 |
| `요청 대상을 찾을 수 없습니다(404)` | `--model` 이름 확인 |
| `프로젝트 루트 디렉토리에서 실행해야 합니다` | 안내된 경로로 `cd` |
| `응답이 max_tokens 한도에서 잘렸을 수 있습니다` | `--max-tokens 2048` |
| 결과가 매번 너무 다름 | `-t 0` |
| 결과 파일 한글이 깨짐 | `> 파일` 대신 `-o 파일` 사용 (항상 UTF-8) |

## 13. 주의사항과 한계

- 생성된 커밋/PR 문구는 **초안**입니다. 사용자가 검토한 뒤 적용합니다.
- 미션 범위에 따라 변경 수집은 `git status`, `git diff` 로 제한하며, `git push` 나 GitHub PR 생성 같은 **원격 저장소 반영은 하지 않습니다.**
- safe-mode 의 마스킹은 정규표현식 기반이라 형식이 없는 비밀정보는 놓칠 수 있습니다. 민감한 저장소에서는 `--dry-run` 으로 먼저 확인하세요.
- 줄 수 제한으로 diff 일부가 생략되면 AI 가 전체 맥락을 모를 수 있습니다. 큰 변경은 커밋을 나누는 것이 좋습니다.
- 기본 모델 이름은 서비스 사정으로 바뀔 수 있습니다. 404 오류가 나면 `--model` 로 현재 제공되는 모델을 지정하세요.
- OpenAI 추론 모델(`o` 시리즈, `gpt-5` 계열)은 temperature 를 지원하지 않아 자동으로 제외하고 `max_completion_tokens` 로 보냅니다. (경고 로그 출력)

---

📚 더 읽기: [개념 정리](docs/LEARNING.md) · [safe-mode](docs/SAFE_MODE.md) · [팀 컨벤션](docs/CONVENTION.md) · [실제 리포지토리 적용 가이드](docs/BONUS_PR_GUIDE.md)
