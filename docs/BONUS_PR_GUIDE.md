# 실제 리포지토리에 적용하여 PR 1건 완성하기 (보너스 5-1)

이전 미션 리포지토리에서 이 도구로 커밋 메시지와 PR 초안을 만들고, 사람이 다듬어 실제 PR 을 올리는 절차입니다.

## 1. 준비

```bash
# 이 도구 위치 (예시)
TOOL=~/tools/ai-gitgen/main.py

# 이전 미션 리포지토리로 이동 (프로젝트 루트)
cd ~/codyssey/mission-xx
git checkout main && git pull
git checkout -b refactor/readme-and-structure     # 작업 브랜치
```

## 2. 의미 있는 변경 만들기
기능 추가, 리팩토링, 문서 개선 중 하나를 골라 실제로 수정합니다.
(예: README 에 실행 방법/스크린샷 추가, 중복 CSS 정리, 함수 분리 등)

## 3. 커밋 메시지 생성 → 검토 → 커밋 (1회)

```bash
git add .
python $TOOL commit --dry-run                    # 전송 내용 확인 (선택)
python $TOOL commit -c "변경 이유를 한 줄로" -o msg.txt
git commit -e -F msg.txt                          # 에디터에서 다듬고 저장
```

## 4. PR 초안 생성 (1회)

```bash
git push -u origin refactor/readme-and-structure  # push 는 직접
python $TOOL pr -c "변경 이유를 한 줄로" -o pr.md
```

GitHub 에서 **Compare & pull request** → `pr.md` 첫 줄을 제목에, 나머지를 본문에 붙여 넣고 다듬은 뒤 PR 을 생성합니다.

## 5. 제출용 요약본 템플릿

아래를 채워 PR 링크와 함께 제출하세요. ("AI 초안 → 최종 PR" 변경점, 5~10줄)

```markdown
### PR 링크
https://github.com/<id>/<repo>/pull/<번호>

### AI 초안 → 최종 PR 변경점
1. 제목: "<AI 초안 제목>" → "<최종 제목>" — <왜 바꿨는지>
2. Why: <AI 가 diff 만 보고 추측한 부분을 실제 배경으로 수정한 내용>
3. What: <빠졌거나 과장된 항목을 추가/삭제한 내용>
4. How to Test: <실제로 실행해 본 명령으로 바꾼 내용>
5. 표현: <팀 말투, 용어 통일 등>
6. 그대로 쓴 부분: <수정 없이 채택한 부분과 이유>
7. 배운 점: <AI 초안이 잘한 점 / 사람이 꼭 확인해야 했던 점>
```

## 6. 다듬을 때 확인할 것
- AI 는 diff 만 봅니다. **왜** 바꿨는지(Why)는 작성자만 알기 때문에 가장 많이 고치게 됩니다.
- How to Test 의 명령을 **직접 실행**해 보고 실제로 통과하는 것만 남깁니다.
- 파일명/함수명이 정확한지, 하지 않은 일을 했다고 쓰지 않았는지 확인합니다.
