"""Git 변경 사항 수집.

subprocess 로 git 명령을 실행하고, 그 결과 텍스트를 파이썬 데이터로 바꾼다.

- 변경 파일 목록: git status --porcelain -z
- 변경 내용(diff): git diff (staged 는 --cached, 브랜치 비교는 base...HEAD)
- 파일별 추가/삭제 줄 수: git diff --numstat -z

브랜치 이름 확인(git branch), 루트 경로 확인(git rev-parse)은 변경 사항
수집이 아니라 실행 환경 확인용으로만 사용한다.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from .errors import GitError, NoChangesError

# core.quotepath=false: 한글 파일명이 "\355\225\234" 처럼 깨지지 않게 한다.
GIT_BASE = ["git", "-c", "core.quotepath=false", "--no-pager"]
# 사용자의 외부 diff 도구/색상 설정이 결과를 바꾸지 않도록 고정한다.
DIFF_FLAGS = ["--no-color", "--no-ext-diff"]
# 추적되지 않은(untracked) 새 파일을 diff 로 만들 때 처리할 최대 개수
MAX_UNTRACKED_DIFF_FILES = 50


@dataclass
class StatusEntry:
    """git status 의 한 줄. x = staged 상태, y = 작업 트리 상태."""

    x: str
    y: str
    path: str
    orig_path: str | None = None

    @property
    def is_untracked(self) -> bool:
        return self.x == "?" and self.y == "?"

    @property
    def is_staged(self) -> bool:
        return self.x not in (" ", "?", "!")

    @property
    def is_unstaged(self) -> bool:
        return self.y not in (" ", "?", "!")


@dataclass
class FileChange:
    path: str
    status: str  # A(추가) M(수정) D(삭제) R(이름 변경) ?(새 파일, 미추적) 등
    added: int | None = None  # 바이너리 파일이면 None
    deleted: int | None = None
    orig_path: str | None = None


@dataclass
class GitChanges:
    """수집 결과를 한 곳에 모은 데이터."""

    source: str  # 어떤 기준으로 수집했는지 (사람이 읽는 설명)
    branch: str
    files: list[FileChange]
    diff: str
    base: str | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def diff_line_count(self) -> int:
        return len(self.diff.splitlines())

    @property
    def total_added(self) -> int:
        return sum(f.added or 0 for f in self.files)

    @property
    def total_deleted(self) -> int:
        return sum(f.deleted or 0 for f in self.files)

    @property
    def paths(self) -> list[str]:
        return [f.path for f in self.files]


# ---------------------------------------------------------------------------
# git 실행
# ---------------------------------------------------------------------------

def run_git(args: list[str], cwd: str | Path, ok_codes: tuple[int, ...] = (0,)) -> str:
    """git 명령을 실행하고 표준 출력을 문자열로 돌려준다."""
    try:
        proc = subprocess.run(
            GIT_BASE + args,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except FileNotFoundError as exc:
        raise GitError(
            "git 명령을 찾을 수 없습니다.",
            hint="Git을 설치한 뒤 다시 실행하세요: https://git-scm.com/downloads",
        ) from exc

    if proc.returncode not in ok_codes:
        detail = proc.stderr.strip() or f"종료 코드 {proc.returncode}"
        raise GitError(f"git {' '.join(args)} 실행 실패: {detail}")
    return proc.stdout


def ensure_repo_root(cwd: str | Path) -> Path:
    """현재 위치가 Git 저장소의 루트 디렉토리인지 확인하고 루트 경로를 돌려준다."""
    try:
        top = run_git(["rev-parse", "--show-toplevel"], cwd).strip()
    except GitError as exc:
        if "git 명령을 찾을 수 없습니다" in exc.message:
            raise
        raise GitError(
            "현재 디렉토리는 Git 저장소가 아닙니다.",
            hint="git init 으로 초기화된 프로젝트의 루트 디렉토리에서 실행하세요.",
        ) from exc

    root = Path(top).resolve()
    if root != Path(cwd).resolve():
        raise GitError(
            f"프로젝트 루트 디렉토리에서 실행해야 합니다. (현재 위치: {Path(cwd).resolve()})",
            hint=f'cd "{root}" 로 이동한 뒤 다시 실행하세요.',
        )
    return root


def current_branch(root: Path) -> str:
    name = run_git(["branch", "--show-current"], root).strip()
    return name or "HEAD(detached)"


def has_head(root: Path) -> bool:
    """커밋이 하나라도 있는지 (새로 git init 한 저장소는 HEAD 가 없다)."""
    out = run_git(["rev-parse", "--verify", "--quiet", "HEAD"], root, ok_codes=(0, 1))
    return bool(out.strip())


def ref_exists(root: Path, ref: str) -> bool:
    out = run_git(["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], root, ok_codes=(0, 1))
    return bool(out.strip())


# ---------------------------------------------------------------------------
# 출력 파싱
# ---------------------------------------------------------------------------

def parse_status_z(output: str) -> list[StatusEntry]:
    """`git status --porcelain=v1 -z` 출력을 파싱한다.

    형식: "XY 경로\\0" / 이름 변경은 "R  새경로\\0원래경로\\0"
    """
    entries: list[StatusEntry] = []
    parts = output.split("\0")
    i = 0
    while i < len(parts):
        item = parts[i]
        if len(item) < 4:
            i += 1
            continue
        x, y, path = item[0], item[1], item[3:]
        orig = None
        if x in "RC" or y in "RC":
            orig = parts[i + 1] if i + 1 < len(parts) else None
            i += 1
        entries.append(StatusEntry(x=x, y=y, path=path, orig_path=orig))
        i += 1
    return entries


def parse_numstat_z(output: str) -> dict[str, tuple[int | None, int | None]]:
    """`git diff --numstat -z` 출력을 {경로: (추가 줄, 삭제 줄)} 로 바꾼다.

    일반:     "추가\\t삭제\\t경로\\0"
    이름변경: "추가\\t삭제\\t\\0원래경로\\0새경로\\0"
    바이너리: "-\\t-\\t경로\\0"
    """
    result: dict[str, tuple[int | None, int | None]] = {}
    parts = output.split("\0")
    i = 0
    while i < len(parts):
        item = parts[i]
        if not item:
            i += 1
            continue
        cols = item.split("\t")
        if len(cols) < 3:
            i += 1
            continue
        added = int(cols[0]) if cols[0].isdigit() else None
        deleted = int(cols[1]) if cols[1].isdigit() else None
        path = cols[2]
        if path == "":  # 이름 변경 형식
            path = parts[i + 2] if i + 2 < len(parts) else ""
            i += 2
        result[path] = (added, deleted)
        i += 1
    return result


def parse_name_status_z(output: str) -> list[FileChange]:
    """`git diff --name-status -z` 출력 파싱. 예: "M\\0경로\\0", "R100\\0원래\\0새경로\\0"."""
    files: list[FileChange] = []
    parts = output.split("\0")
    i = 0
    while i < len(parts):
        code = parts[i]
        if not code:
            i += 1
            continue
        letter = code[0]
        if letter in "RC":
            orig, path = parts[i + 1], parts[i + 2]
            files.append(FileChange(path=path, status=letter, orig_path=orig))
            i += 3
        else:
            files.append(FileChange(path=parts[i + 1], status=letter))
            i += 2
    return files


# ---------------------------------------------------------------------------
# 수집
# ---------------------------------------------------------------------------

def get_status(root: Path) -> list[StatusEntry]:
    out = run_git(["status", "--porcelain=v1", "-z", "--untracked-files=all"], root)
    return parse_status_z(out)


def _untracked_diff(root: Path, paths: list[str]) -> tuple[str, dict]:
    """추적되지 않은 새 파일은 git diff 에 나오지 않으므로
    `git diff --no-index /dev/null 파일` 로 '새 파일 추가' 형태의 diff 를 만든다."""
    chunks: list[str] = []
    stats: dict[str, tuple[int | None, int | None]] = {}
    for path in paths[:MAX_UNTRACKED_DIFF_FILES]:
        args = ["diff", "--no-index", *DIFF_FLAGS, "--", "/dev/null", path]
        chunks.append(run_git(args, root, ok_codes=(0, 1)))
        numstat = run_git(["diff", "--no-index", "--numstat", "-z", "--", "/dev/null", path],
                          root, ok_codes=(0, 1))
        stat = parse_numstat_z(numstat)
        stats[path] = next(iter(stat.values()), (None, None))
    return "".join(chunks), stats


def _working_tree_changes(root: Path, entries: list[StatusEntry], head: bool) -> tuple[str, list[FileChange]]:
    """커밋되지 않은 모든 변경(staged + unstaged + untracked)을 수집한다."""
    if head:
        diff = run_git(["diff", "HEAD", *DIFF_FLAGS], root)
        stats = parse_numstat_z(run_git(["diff", "HEAD", "--numstat", "-z"], root))
    else:  # 첫 커밋 전: HEAD 가 없으므로 staged 와 unstaged 를 따로 구한다
        diff = run_git(["diff", "--cached", *DIFF_FLAGS], root) + run_git(["diff", *DIFF_FLAGS], root)
        stats = parse_numstat_z(run_git(["diff", "--cached", "--numstat", "-z"], root))
        stats.update(parse_numstat_z(run_git(["diff", "--numstat", "-z"], root)))

    untracked = [e.path for e in entries if e.is_untracked]
    if untracked:
        u_diff, u_stats = _untracked_diff(root, untracked)
        diff += u_diff
        stats.update(u_stats)

    files = []
    for e in entries:
        status = "?" if e.is_untracked else (e.x if e.is_staged else e.y)
        added, deleted = stats.get(e.path, (None, None))
        files.append(FileChange(e.path, status, added, deleted, e.orig_path))
    return diff, files


def collect_commit_changes(root: Path) -> GitChanges:
    """commit 명령용 변경 사항 수집.

    - git add 된(staged) 변경이 있으면: 그것만 사용한다. (= 실제로 커밋될 내용)
    - staged 가 없으면: 작업 트리의 모든 변경(unstaged + 새 파일)을 사용한다.
    """
    entries = get_status(root)
    if not entries:
        raise NoChangesError("변경 사항이 없습니다. 커밋 메시지를 생성하지 않고 종료합니다.")

    branch = current_branch(root)
    staged = [e for e in entries if e.is_staged]

    if staged:
        diff = run_git(["diff", "--cached", *DIFF_FLAGS], root)
        stats = parse_numstat_z(run_git(["diff", "--cached", "--numstat", "-z"], root))
        files = [FileChange(e.path, e.x, *stats.get(e.path, (None, None)), e.orig_path) for e in staged]
        changes = GitChanges(source="staged 변경 (git add 된 파일)", branch=branch, files=files, diff=diff)
        rest = [e for e in entries if e.is_untracked or (e.is_unstaged and not e.is_staged)]
        partly = [e for e in staged if e.is_unstaged]
        if rest or partly:
            changes.notes.append(
                f"staged 되지 않은 변경 {len(rest) + len(partly)}개 파일은 이번 커밋 메시지에서 제외했습니다."
            )
        return changes

    diff, files = _working_tree_changes(root, entries, has_head(root))
    changes = GitChanges(
        source="작업 트리 변경 (staged 없음 → 수정 + 새 파일 전체)",
        branch=branch, files=files, diff=diff,
    )
    changes.notes.append("커밋하려면 먼저 git add 로 파일을 staged 상태로 만드세요.")
    return changes


def detect_base_branch(root: Path) -> str | None:
    for candidate in ("main", "master", "origin/main", "origin/master", "develop"):
        if ref_exists(root, candidate):
            return candidate
    return None


def collect_pr_changes(root: Path, base: str | None = None) -> GitChanges:
    """pr 명령용 변경 사항 수집.

    1순위: 기준 브랜치(main 등)와 현재 브랜치의 차이 → git diff base...HEAD
    2순위: 브랜치에 커밋된 차이가 없으면 아직 커밋하지 않은 작업 트리 변경
    """
    branch = current_branch(root)
    head = has_head(root)

    if base and not ref_exists(root, base):
        raise GitError(
            f"기준 브랜치 '{base}' 를 찾을 수 없습니다.",
            hint="--base 옵션에 존재하는 브랜치 이름을 입력하세요. (예: --base main)",
        )
    base = base or (detect_base_branch(root) if head else None)

    entries = get_status(root)
    notes: list[str] = []

    if head and base and base != branch:
        rng = f"{base}...HEAD"
        diff = run_git(["diff", rng, *DIFF_FLAGS], root)
        if diff.strip():
            stats = parse_numstat_z(run_git(["diff", rng, "--numstat", "-z"], root))
            files = parse_name_status_z(run_git(["diff", rng, "--name-status", "-z"], root))
            for f in files:
                f.added, f.deleted = stats.get(f.path, (None, None))
            if entries:
                notes.append(
                    f"커밋되지 않은 변경 {len(entries)}개 파일은 PR 초안에 포함되지 않았습니다. "
                    "포함하려면 커밋 후 다시 실행하세요."
                )
            return GitChanges(source=f"브랜치 비교 ({rng})", branch=branch, base=base,
                              files=files, diff=diff, notes=notes)

    if not entries:
        raise NoChangesError("변경 사항이 없습니다. PR 초안을 생성하지 않고 종료합니다.")

    if base is None:
        notes.append("기준 브랜치(main/master)를 찾지 못해 커밋되지 않은 변경을 기준으로 작성합니다.")
    elif base == branch:
        notes.append(
            f"현재 브랜치가 기준 브랜치({base})와 같습니다. "
            "PR 은 작업 브랜치(예: feature/xxx)에서 만드는 것을 권장합니다."
        )
    else:
        notes.append(f"{base} 대비 커밋된 차이가 없어 커밋되지 않은 변경을 기준으로 작성합니다.")

    diff, files = _working_tree_changes(root, entries, head)
    return GitChanges(source="커밋되지 않은 작업 트리 변경", branch=branch, base=base,
                      files=files, diff=diff, notes=notes)
