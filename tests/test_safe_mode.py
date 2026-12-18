import pytest

from gitgen.errors import ConfigError
from gitgen.safe_mode import SafeModePolicy, mask_text, sanitize_diff, split_diff_by_file


def make_diff(files: dict[str, list[str]]) -> str:
    out = []
    for path, lines in files.items():
        out.append(f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -0,0 +1,{len(lines)} @@\n")
        out.extend(f"+{l}\n" for l in lines)
    return "".join(out)


@pytest.mark.parametrize("secret, label", [
    ("sk-proj-AbCdEfGhIjKlMnOpQrStUvWxYz012345", "API_KEY"),
    ("sk-ant-api03-AbCdEfGhIjKlMnOpQrStUvWx", "API_KEY"),
    ("AKIAABCDEFGHIJKLMNOP", "AWS_KEY"),
    ("ghp_" + "a" * 36, "GITHUB_TOKEN"),
    ("AIza" + "B" * 35, "GOOGLE_KEY"),
    ("xoxb-1234567890-abcdefghij", "SLACK_TOKEN"),
    ("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N", "JWT"),
    ("dev.kim@example.com", "EMAIL"),
    ("010-1234-5678", "PHONE"),
    ("900101-1234567", "RRN"),
    ("1234-5678-9012-3456", "CARD_NUMBER"),
])
def test_masks_known_secret_patterns(secret, label):
    text, counts = mask_text(f"+value = {secret}\n", SafeModePolicy().rules())
    assert secret not in text
    assert f"[MASKED:{label}]" in text
    assert counts[label] == 1


def test_masks_secret_assignment_but_keeps_key_name():
    diff = '+password = "hunter2-real"\n+export DB_TOKEN=abcDEF123456\n'
    text, counts = mask_text(diff, SafeModePolicy().rules())
    assert 'password = "[MASKED:SECRET]"' in text
    assert "DB_TOKEN=[MASKED:SECRET]" in text
    assert counts["SECRET"] == 2


def test_does_not_mask_env_var_names_or_placeholders():
    diff = '+API_KEY_ENV = "AI_API_KEY"\n+TOKEN=YOUR_KEY\n+key = os.environ["AI_API_KEY"]\n'
    text, counts = mask_text(diff, SafeModePolicy().rules())
    assert text == diff
    assert sum(counts.values()) == 0


def test_private_key_block_is_masked_as_a_whole():
    diff = "+-----BEGIN RSA PRIVATE KEY-----\n+MIIEabc\n+xyz\n+-----END RSA PRIVATE KEY-----\n"
    text, _ = mask_text(diff, SafeModePolicy().rules())
    assert "MIIEabc" not in text and "[MASKED:PRIVATE_KEY]" in text


def test_split_diff_by_file():
    blocks = split_diff_by_file(make_diff({"a.py": ["1"], "dir/b.py": ["2"]}))
    assert [p for p, _ in blocks] == ["a.py", "dir/b.py"]


def test_sensitive_files_are_excluded():
    diff = make_diff({".env": ["OPENAI_API_KEY=sk-abcdefghijklmnopqrstuvwxyz"], "app.py": ["x = 1"]})
    text, report = sanitize_diff(diff, SafeModePolicy())
    assert "sk-abc" not in text
    assert report.excluded_files == [".env"]
    assert "+x = 1" in text


def test_max_files_limit():
    diff = make_diff({f"f{i}.py": ["x"] for i in range(5)})
    text, report = sanitize_diff(diff, SafeModePolicy(max_files=2))
    assert report.files_sent == 2 and report.files_total == 5
    assert report.omitted_files == ["f2.py", "f3.py", "f4.py"]
    assert "f4.py" in text and "파일 수 제한(2개)" in text
    assert "+++ b/f4.py" not in text


def test_max_lines_limit():
    diff = make_diff({"big.py": [f"line{i}" for i in range(500)]})
    text, report = sanitize_diff(diff, SafeModePolicy(max_lines=50))
    assert "줄 수 제한(50줄)" in text
    assert "line499" not in text
    assert report.lines_sent <= 52


def test_disabled_sends_original_but_keeps_hard_char_limit():
    diff = make_diff({"a.py": ["contact = dev.kim@example.com"] + ["x" * 100] * 50})
    text, report = sanitize_diff(diff, SafeModePolicy(enabled=False, hard_max_chars=1000))
    assert "dev.kim@example.com" in text
    assert report.char_truncated and "글자 수 상한" in text
    assert "OFF" in report.summary()


def test_extra_and_disabled_patterns():
    policy = SafeModePolicy(extra_patterns=[{"name": "internal_url", "regex": r"https://intra\.corp\S*"}],
                            disable_patterns=["EMAIL"])
    text, counts = mask_text("+url = https://intra.corp/api\n+mail = a@b.com\n", policy.rules())
    assert "[MASKED:INTERNAL_URL]" in text
    assert "a@b.com" in text


def test_invalid_extra_pattern():
    with pytest.raises(ConfigError, match="정규표현식"):
        SafeModePolicy(extra_patterns=[{"name": "bad", "regex": "("}]).rules()


def test_line_budget_allocation():
    from gitgen.safe_mode import allocate_line_budget
    assert allocate_line_budget([10, 30, 500], 200) == [10, 30, 160]
    assert allocate_line_budget([300, 300], 200) == [100, 100]
    assert sum(allocate_line_budget([7, 90, 3, 400], 100)) == 100


def test_big_file_does_not_starve_other_files():
    diff = make_diff({"big.py": [f"b{i}" for i in range(500)], "small.py": ["s1", "s2"]})
    text, report = sanitize_diff(diff, SafeModePolicy(max_lines=100))
    assert "+s2" in text  # 작은 파일 내용이 살아 있음
    assert "이 파일의" in text
    assert report.lines_sent <= 100
