import pytest

from conftest import write
from gitgen.config import build_config, load_config, load_convention_file
from gitgen.errors import ConfigError


def test_defaults_without_file(tmp_path):
    cfg = load_config(tmp_path)
    assert cfg.ai.provider == "openai" and cfg.ai.temperature == 0.3 and cfg.ai.max_tokens == 1024
    assert cfg.safe_mode.enabled and cfg.safe_mode.max_files == 10 and cfg.safe_mode.max_lines == 200
    assert cfg.sources == []


def test_yaml_file_is_loaded(tmp_path):
    write(tmp_path, ".ai-gitgen.yml", """
ai: {provider: gemini, temperature: 0, max_tokens: 500}
language: en
safe_mode:
  max_files: 3
  exclude_files: ["*.sql"]
  extra_patterns: [{name: EMPLOYEE_ID, regex: 'EMP-\\d{6}'}]
""")
    cfg = load_config(tmp_path)
    assert (cfg.ai.provider, cfg.ai.temperature, cfg.ai.max_tokens) == ("gemini", 0.0, 500)
    assert cfg.language == "en" and cfg.safe_mode.max_files == 3
    assert "*.sql" in cfg.safe_mode.exclude_files and ".env" in cfg.safe_mode.exclude_files
    assert any(r.name == "EMPLOYEE_ID" for r in cfg.safe_mode.rules())


def test_no_config_flag_ignores_file(tmp_path):
    write(tmp_path, ".ai-gitgen.yml", "ai: {provider: gemini}\n")
    assert load_config(tmp_path, use_file=False).ai.provider == "openai"


def test_convention_file_with_or_without_top_level_key(tmp_path):
    write(tmp_path, "a.yml", "convention:\n  name: A\n  commit: {types: [feat, fix]}\n")
    write(tmp_path, "b.yml", "name: B\ncommit: {scope: none}\n")
    a = load_convention_file(tmp_path / "a.yml")
    assert a.name == "A" and list(a.commit.types) == ["feat", "fix"]
    assert load_convention_file(tmp_path / "b.yml").commit.scope == "none"


def test_length_limits_cannot_exceed_mission_rules():
    cfg = build_config({"convention": {"commit": {"subject_max": 200}, "pr": {"title_max": 300}}})
    assert cfg.convention.commit.subject_max == 72
    assert cfg.convention.pr.title_max == 80


@pytest.mark.parametrize("data, message", [
    ({"ai": {"temperature": "hot"}}, "ai.temperature"),
    ({"convention": {"commit": {"scope": "maybe"}}}, "scope"),
    ({"convention": {"commit": {"title_format": "{type}"}}}, "{subject}"),
    ({"convention": {"pr": {"extra_sections": [{"title": "Why"}]}}}, "필수 섹션"),
    ({"convention": {"commit": {"types": []}}}, "1개 이상"),
])
def test_invalid_config_values(data, message):
    with pytest.raises(ConfigError, match=message.replace("{", r"\{").replace("}", r"\}")):
        build_config(data)


def test_broken_yaml(tmp_path):
    write(tmp_path, ".ai-gitgen.yml", "ai: [unclosed\n")
    with pytest.raises(ConfigError, match="YAML"):
        load_config(tmp_path)
