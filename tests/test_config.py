"""Unit tests for config loading."""
import pytest

from jobapply.config import load_config


def test_load_config_missing_file_exits_with_hint(tmp_path):
    missing = tmp_path / "nope.yaml"
    with pytest.raises(SystemExit) as exc:
        load_config(missing)
    assert "apply_config.example.yaml" in str(exc.value)


def test_load_config_reads_valid_yaml(tmp_path):
    cfg = tmp_path / "apply_config.yaml"
    cfg.write_text(
        "login:\n"
        "  email: you@example.com\n"
        "  first_name: Alex\n"
        "  last_name: Example\n"
        "resume_path: /tmp/resume.pdf\n"
        "qa:\n"
        "  do you require sponsorship: 'No'\n"
    )
    data = load_config(cfg)
    assert data["login"]["email"] == "you@example.com"
    assert data["qa"]["do you require sponsorship"] == "No"


def test_load_config_reports_missing_structure_without_echoing_values(tmp_path):
    cfg = tmp_path / "apply_config.yaml"
    cfg.write_text(
        "login:\n  first_name: VerySensitiveName\nresume_path: ''\n",
        encoding="utf-8",
    )
    with pytest.raises(SystemExit) as exc:
        load_config(cfg)
    message = str(exc.value)
    assert "last_name" in message
    assert "VerySensitiveName" not in message


def test_load_config_reports_yaml_syntax_error_without_traceback(tmp_path):
    cfg = tmp_path / "apply_config.yaml"
    cfg.write_text("login: [unterminated", encoding="utf-8")
    with pytest.raises(SystemExit, match="YAML syntax error"):
        load_config(cfg)
