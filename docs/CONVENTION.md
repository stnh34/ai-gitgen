# 팀 컨벤션 커스터마이징

> 관련 코드: `gitgen/config.py`, `gitgen/prompts.py`, `gitgen/validator.py`
> 예시 파일: [`examples/team-convention.yml`](../examples/team-convention.yml)

## 1. 컨벤션이 반영되는 두 단계

컨벤션은 **프롬프트**와 **후처리** 두 곳에 동시에 반영됩니다.

| 단계 | 반영되는 항목 | 효과 |
|---|---|---|
| **프롬프트** (AI 에게 알려 줌) | 허용 type 과 설명, scope 규칙, `rules`, `examples`, PR `tone`, 추가 섹션 `guide` | AI 가 팀 스타일에 맞는 **내용**을 씀 |
| **후처리** (코드가 강제) | `title_format`, `scope: required/none`, 허용 type, 길이 제한, `extra_sections` 고정 항목 | AI 가 지키지 않아도 **형식**은 항상 맞음 |

예를 들어 `scope: required` 인데 AI 가 scope 를 비워 두면, 가장 많이 바뀐 폴더 이름으로 채웁니다.
체크리스트처럼 매번 같아야 하는 항목은 `items` 로 고정하면 AI 가 만들지 않고 그대로 붙습니다.

## 2. 적용 방법 (3가지)

```bash
# 1) 자동: 대상 프로젝트 루트에 .ai-gitgen.yml 을 두면 자동 적용
cp examples/team-convention.yml /path/to/my-project/.ai-gitgen.yml

# 2) 옵션: 실행할 때 컨벤션 파일 지정
python main.py commit --convention examples/team-convention.yml

# 3) 비교: 기본 컨벤션(Conventional Commits)으로 실행
python main.py commit --convention default
```

## 3. 설정 항목

```yaml
convention:
  name: my-team
  commit:
    types: {feat: 새 기능, fix: 버그 수정}   # 또는 [feat, fix]
    scope: required                          # required | optional | none
    title_format: "{type}({scope}): {subject}"  # {type} {scope} {subject} 사용 가능
    body: true                               # 본문 불릿 생성 여부
    max_bullets: 3
    subject_recommended: 50                  # 넘으면 경고
    subject_max: 72                          # 넘으면 자동으로 줄임 (72 초과 설정 불가)
    rules: ["..."]                           # AI 에게 전달하는 팀 규칙
    examples: ["feat(css): ..."]             # 형식 참고용 예시 (few-shot)
  pr:
    title_format: "[{type}] {title}"         # {type} {title} 사용 가능
    title_max: 80                            # 80 초과 설정 불가
    tone: "존댓말로 간결하게"
    rules: ["..."]
    extra_sections:                          # Why/What/How to Test 뒤에 추가
      - title: Review Point
        guide: "리뷰어가 봐 줬으면 하는 부분"   # AI 가 작성
      - title: Checklist
        style: checkbox                      # - [ ] 형태
        items: ["로컬에서 실행 확인"]          # 고정 항목 (AI 가 작성하지 않음)
```

> YAML 에서 문장 안에 `: ` (콜론+공백)이 있으면 다르게 해석되므로 **문장은 따옴표로 감싸세요.**
> 잘못 쓰면 실행 시 `[ERROR]` 로 어느 항목이 문제인지 알려 줍니다.

## 4. 컨벤션 적용 전/후 비교

**같은 변경**(`app/notify.py` 에 재시도·타임아웃 추가)에 대해 `--convention default` 와
`--convention examples/team-convention.yml` 로 각각 실행한 결과입니다.
컨벤션의 효과만 보이도록 **AI 응답 내용은 동일하게 고정**했습니다. (테스트용 로컬 가짜 서버 사용)

### 커밋 메시지 (AI 가 scope 를 비워서 응답한 경우)

| default (Conventional Commits) | team-convention.yml |
|---|---|
| `feat: 알림 전송 실패 시 재시도 기능 추가` | `feat(app): 알림 전송 실패 시 재시도 기능 추가` |
| scope 선택 사항 → 그대로 비움 | `scope: required` → 변경 폴더 `app` 으로 자동 지정 |

### PR 초안

**default**
```markdown
feat: 알림 전송 재시도 및 타임아웃 추가

## Why
- 네트워크 오류로 알림 전송이 한 번 실패하면 그대로 유실되었습니다.

## What
- `app/notify.py` 의 send 에 retry 인자(기본 3회)와 재시도 반복문 추가
- requests.post 에 timeout=5 를 지정하고 성공 여부(True/False)를 반환

## How to Test
- 잘못된 URL 로 send('test') 호출 시 3회 시도 후 False 를 반환하는지 확인
- 정상 URL 로 호출 시 True 를 반환하는지 확인
```

**team-convention.yml**
```markdown
[feat] 알림 전송 재시도 및 타임아웃 추가

## Why
- 네트워크 오류로 알림 전송이 한 번 실패하면 그대로 유실되었습니다.

## What
- `app/notify.py` 의 send 에 retry 인자(기본 3회)와 재시도 반복문 추가
- requests.post 에 timeout=5 를 지정하고 성공 여부(True/False)를 반환

## How to Test
- 잘못된 URL 로 send('test') 호출 시 3회 시도 후 False 를 반환하는지 확인
- 정상 URL 로 호출 시 True 를 반환하는지 확인

## Review Point
- 재시도 사이에 대기 시간이 없는데 괜찮을지 의견 부탁드립니다.

## Checklist
- [ ] 로컬에서 실행해 동작을 확인했습니다
- [ ] 불필요한 console.log / print 를 제거했습니다
- [ ] README 에 변경 사항을 반영했습니다
```

### 차이 요약
| 항목 | default | team-convention |
|---|---|---|
| PR 제목 형식 | `feat: 제목` | `[feat] 제목` |
| 커밋 scope | 선택 | 필수 (없으면 자동 지정) |
| 허용 type | 10개 | 7개 (perf, build, ci 제외) |
| 추가 섹션 | 없음 | Review Point(AI 작성), Checklist(고정) |
| 프롬프트 | 기본 규칙만 | 팀 규칙 3개 + 예시 3개 + 존댓말 톤 추가 |

## 5. 실제 API 로 비교 결과 남기기 (보너스 제출용)

위 비교는 형식 차이를 보여 주려고 AI 응답을 고정한 것입니다. 실제 제출 증빙은 본인 리포지토리에서 직접 실행해 남기세요.

```bash
cd /path/to/이전-미션-리포
git add .
python /path/to/ai-gitgen/main.py commit --convention default -o before.txt
python /path/to/ai-gitgen/main.py commit --convention /path/to/ai-gitgen/examples/team-convention.yml -o after.txt
diff before.txt after.txt
```
