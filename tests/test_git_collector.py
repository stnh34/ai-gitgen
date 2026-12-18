import pytest

from conftest import commit_all, git, write
from gitgen.errors import GitError, NoChangesError
from gitgen.git_collector import (
    collect_commit_changes, collect_pr_changes, ensure_repo_root,
    parse_name_status_z, parse_numstat_z, parse_status_z,
)


# --- 파서 단위 테스트 -------------------------------------------------------

def test_parse_status_z_handles_rename_and_untracked():
    out = "M  a.py\0R  new.py\0old.py\0?? docs/한글.md\0 M b.py\0"
    entries = parse_status_z(out)
    assert [(e.x, e.y, e.path) for e in entries] == [
        ("M", " ", "a.py"), ("R", " ", "new.py"), ("?", "?", "docs/한글.md"), (" ", "M", "b.py"),
    ]
    assert entries[1].orig_path == "old.py"
    assert entries[0].is_staged and not entries[0].is_unstaged
    assert entries[2].is_untracked
    assert entries[3].is_unstaged and not entries[3].is_staged


def test_parse_numstat_z_handles_binary_and_rename():
    out = "3\t1\ta.py\0-\t-\timg.png\0" "0\t0\t\0old.py\0new.py\0"
    stats = parse_numstat_z(out)
    assert stats == {"a.py": (3, 1), "img.png": (None, None), "new.py": (0, 0)}


def test_parse_name_status_z():
    files = parse_name_status_z("M\0a.py\0R100\0old.py\0new.py\0A\0b.py\0")
    assert [(f.status, f.path, f.orig_path) for f in files] == [
        ("M", "a.py", None), ("R", "new.py", "old.py"), ("A", "b.py", None),
    ]


# --- 저장소 위치 확인 ---------------------------------------------------------

def test_not_a_git_repo(tmp_path):
    with pytest.raises(GitError, match="Git 저장소가 아닙니다"):
        ensure_repo_root(tmp_path)


def test_must_run_from_repo_root(git_repo):
    sub = git_repo / "src"
    sub.mkdir()
    with pytest.raises(GitError, match="루트 디렉토리"):
        ensure_repo_root(sub)
    assert ensure_repo_root(git_repo) == git_repo.resolve()


# --- commit 수집 -------------------------------------------------------------

def test_no_changes_raises(git_repo):
    write(git_repo, "a.py", "x = 1\n")
    commit_all(git_repo)
    with pytest.raises(NoChangesError, match="변경 사항이 없습니다"):
        collect_commit_changes(git_repo)


def test_staged_changes_are_preferred(git_repo):
    write(git_repo, "a.py", "x = 1\n")
    write(git_repo, "b.py", "y = 1\n")
    commit_all(git_repo)
    write(git_repo, "a.py", "x = 2\n")
    write(git_repo, "b.py", "y = 2\n")
    git(git_repo, "add", "a.py")

    changes = collect_commit_changes(git_repo)
    assert changes.paths == ["a.py"]
    assert "staged" in changes.source
    assert "+x = 2" in changes.diff and "y = 2" not in changes.diff
    assert changes.files[0].added == 1 and changes.files[0].deleted == 1
    assert any("제외" in n for n in changes.notes)


def test_working_tree_includes_untracked_files(git_repo):
    write(git_repo, "a.py", "x = 1\n")
    commit_all(git_repo)
    write(git_repo, "a.py", "x = 2\n")
    write(git_repo, "new/한글파일.py", "print('hi')\nprint('bye')\n")

    changes = collect_commit_changes(git_repo)
    assert set(changes.paths) == {"a.py", "new/한글파일.py"}
    assert "+print('hi')" in changes.diff
    new = next(f for f in changes.files if f.path == "new/한글파일.py")
    assert new.status == "?" and new.added == 2


def test_first_commit_in_empty_repo(git_repo):
    write(git_repo, "README.md", "# hello\n")
    git(git_repo, "add", "README.md")
    changes = collect_commit_changes(git_repo)
    assert changes.paths == ["README.md"]
    assert "+# hello" in changes.diff


# --- pr 수집 -----------------------------------------------------------------

def test_pr_compares_branch_with_base(git_repo):
    write(git_repo, "a.py", "x = 1\n")
    commit_all(git_repo)
    git(git_repo, "checkout", "-q", "-b", "feature/login")
    write(git_repo, "login.py", "def login():\n    return True\n")
    commit_all(git_repo, "feat: login")
    write(git_repo, "wip.py", "pass\n")  # 커밋 안 된 변경

    changes = collect_pr_changes(git_repo)
    assert changes.base == "main"
    assert changes.branch == "feature/login"
    assert changes.paths == ["login.py"]
    assert changes.files[0].status == "A"
    assert "main...HEAD" in changes.source
    assert any("포함되지 않았습니다" in n for n in changes.notes)


def test_pr_falls_back_to_working_tree(git_repo):
    write(git_repo, "a.py", "x = 1\n")
    commit_all(git_repo)
    write(git_repo, "a.py", "x = 2\n")
    changes = collect_pr_changes(git_repo)
    assert changes.paths == ["a.py"]
    assert any("기준 브랜치(main)와 같습니다" in n for n in changes.notes)


def test_pr_unknown_base(git_repo):
    write(git_repo, "a.py", "x = 1\n")
    commit_all(git_repo)
    with pytest.raises(GitError, match="찾을 수 없습니다"):
        collect_pr_changes(git_repo, base="develop")


def test_pr_no_changes(git_repo):
    write(git_repo, "a.py", "x = 1\n")
    commit_all(git_repo)
    git(git_repo, "checkout", "-q", "-b", "feature/empty")
    with pytest.raises(NoChangesError):
        collect_pr_changes(git_repo)
