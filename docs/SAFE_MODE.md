# safe-mode 정책과 ON/OFF 비교

> 관련 코드: `gitgen/safe_mode.py` · 테스트: `tests/test_safe_mode.py`

`git diff` 는 AI 서비스 회사의 서버로 전송됩니다. safe-mode 는 **보내기 전에** diff 를 정리해서
민감정보 유출과 과도한 비용을 막습니다. **기본값은 켜짐(ON)** 입니다.

## 1. 정책 (숫자 기준)

| 단계 | 기본 정책 | 조정 방법 |
|---|---|---|
| ① 민감 파일 제외 | `.env`, `.env.*`, `*.pem`, `*.key`, `*.p12`, `*.pfx`, `*.jks`, `*.keystore`, `id_rsa*`, `id_ed25519*`, `*.ppk`, `credentials*.json`, `*secret*.json`, `*secrets*.y*ml` 와 lock 파일(`package-lock.json` 등)은 **내용을 보내지 않고 파일 이름만** 알림 | `safe_mode.exclude_files` 에 추가 |
| ② 패턴 마스킹 | 아래 14개 규칙을 정규표현식으로 찾아 `[MASKED:종류]` 로 치환 | `safe_mode.extra_patterns` 추가, `disable_patterns` 로 끄기, `--mask-pattern NAME=REGEX` |
| ③ 파일 수 제한 | **최대 10개 파일** (초과분은 이름만 알림) | `--max-files N`, `safe_mode.max_files` |
| ④ 줄 수 제한 | **최대 200줄**. 큰 파일 하나가 예산을 독차지하지 않도록 **파일별로 공평 분배** (작은 파일은 전부, 남은 예산을 큰 파일끼리) | `--max-lines N`, `safe_mode.max_lines` |
| 항상 적용 | safe-mode 를 꺼도 **전체 60,000자 상한** (비용 폭주 방지) | `safe_mode.hard_max_chars` |

### 마스킹 규칙

| 이름 | 찾는 것 | 예시 → 결과 |
|---|---|---|
| `PRIVATE_KEY` | `-----BEGIN ... PRIVATE KEY-----` 블록 전체 | → `[MASKED:PRIVATE_KEY]` |
| `API_KEY` | OpenAI/Anthropic 형식 `sk-...` | `sk-proj-Ab12...` → `[MASKED:API_KEY]` |
| `AWS_KEY` | `AKIA` / `ASIA` + 16자 | |
| `GITHUB_TOKEN` | `ghp_...`, `github_pat_...` | |
| `GOOGLE_KEY` | `AIza` + 35자 | |
| `SLACK_TOKEN` | `xoxb-...` 등 | |
| `JWT` | `eyJ...` 세 부분 토큰 | |
| `BEARER_TOKEN` | `Bearer <긴 토큰>` | |
| `SECRET` | 이름에 key/secret/password/token 이 들어간 변수에 **따옴표로 넣은 값** | `password = "1234abcd"` → `password = "[MASKED:SECRET]"` |
| `SECRET` | `.env` 형식 `XXX_KEY=값` | `DB_PASSWORD=p@ss` → `DB_PASSWORD=[MASKED:SECRET]` |
| `EMAIL` | 이메일 주소 | |
| `RRN` | 주민등록번호 `000000-0000000` | |
| `PHONE` | 휴대폰 번호 `010-0000-0000` | |
| `CARD_NUMBER` | 카드 번호 `0000-0000-0000-0000` | |

**오탐(잘못 가리기) 방지**: `os.environ["AI_API_KEY"]`, `TOKEN=YOUR_KEY`, `${SECRET}` 처럼 환경변수 이름이나
자리표시자는 실제 비밀값이 아니므로 가리지 않습니다. 변수 **이름은 남기고 값만** 가려서 AI 가 "어떤 설정이 추가됐는지"는 이해할 수 있게 했습니다.

## 2. ON / OFF 결과 비교

아래는 실제로 이 도구를 실행해 얻은 결과입니다. (`--dry-run` 으로 AI 에 **전송될 내용**만 출력, API 호출 0회)

### 실험용 변경 사항 (15개 파일, diff 384줄)
- `app/notify.py`: Slack 토큰, 관리자 이메일이 하드코딩된 코드 추가
- `.env`: OpenAI 키, DB 비밀번호
- `app/fixtures.py`: 전화번호가 들어간 사용자 샘플 데이터 250줄
- `app/util_1.py` ~ `app/util_12.py`: 작은 함수 12개

### 실행
```bash
python main.py commit --dry-run                # safe-mode ON (기본)
python main.py commit --dry-run --no-safe-mode # safe-mode OFF
```

### 로그 비교
```text
# ON
[INFO] safe-mode ON: 마스킹 252건, 전송 파일 10/15개, 전송 diff 200/384줄, 민감 파일 제외 1개
[INFO] 마스킹 내역: EMAIL 1건, PHONE 250건, SLACK_TOKEN 1건
[INFO] 내용 전송 제외 파일: .env
[DONE] dry-run 완료: AI API 를 호출하지 않았습니다. (호출 0회, 프롬프트 9,998자)

# OFF
[WARN] safe-mode OFF: diff 원문 전송 (384/384줄)
[WARN] safe-mode 가 꺼져 있어 diff 원문(민감정보 포함 가능)이 외부 AI API 로 전송됩니다.
[DONE] dry-run 완료: AI API 를 호출하지 않았습니다. (호출 0회, 프롬프트 18,942자)
```

### 전송 내용 비교

| 항목 | OFF (원문) | ON |
|---|---|---|
| Slack 토큰 | `SLACK_WEBHOOK_TOKEN = "xoxb-2048-1357924680-AbCd..."` | `SLACK_WEBHOOK_TOKEN = "[MASKED:SLACK_TOKEN]"` |
| 관리자 이메일 | `ADMIN_EMAIL = "admin.lee@example.com"` | `ADMIN_EMAIL = "[MASKED:EMAIL]"` |
| 환경변수 참조 | `API_KEY = os.environ["AI_API_KEY"]` | 그대로 (비밀값 아님) |
| `.env` 파일 | `OPENAI_API_KEY=sk-proj-Zx9Y...`<br>`DB_PASSWORD=p@ssw0rd!2024` | `[safe-mode] 민감정보/자동 생성 파일로 분류되어 내용을 전송하지 않습니다.` |
| 전화번호 250개 | `'phone': '010-1234-1000'` ... | `'phone': '[MASKED:PHONE]'` ... |
| `fixtures.py` 251줄 | 전체 전송 | 106줄만 전송 + `이 파일의 145줄을 생략했습니다` |
| `util_1~12.py` | 12개 전부 | 8개 전송 + `파일 수 제한(10개)으로 4개 파일의 diff 를 생략했습니다` |
| 전송 diff | **384줄** | **200줄** |
| 프롬프트 크기 | **18,942자** | **9,998자 (약 47% 감소)** |

### 정리
- **보안**: OFF 에서는 토큰 1개, 이메일 1개, `.env` 의 키/비밀번호 2개, 전화번호 250개가 외부로 전송됩니다. ON 에서는 0개입니다.
- **비용**: 입력 크기가 약 절반으로 줄어 토큰 비용도 비례해서 줄어듭니다.
- **품질**: 큰 파일을 공평 분배로 잘라서 `notify.py`(핵심 변경)는 전부 전송되었습니다. 변수 이름은 남기므로 AI 는 "Slack 토큰과 관리자 이메일 설정이 추가됨" 을 여전히 알 수 있습니다.
- **한계**: 정규표현식은 **알려진 형식만** 찾습니다. 형식이 없는 비밀번호(`pw = get()` 결과 등)나 이름/주소 같은 개인정보는 못 찾을 수 있으므로, 민감한 저장소에서는 `exclude_files` 와 `extra_patterns` 를 추가하고 `--dry-run` 으로 먼저 확인하세요.

## 3. 커스텀 정책 예시

```yaml
# .ai-gitgen.yml
safe_mode:
  max_files: 5
  max_lines: 120
  exclude_files: ["*.sql", "data/*.csv"]
  extra_patterns:
    - name: EMPLOYEE_ID
      regex: 'EMP-\d{6}'
  disable_patterns: [PHONE]   # 전화번호 형식이 테스트 데이터에 많아 끄는 경우
```

```bash
# 일회성으로 조정
python main.py commit --max-files 5 --max-lines 120 --mask-pattern 'EMPLOYEE_ID=EMP-\d{6}'
```
