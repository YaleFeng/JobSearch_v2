"""Cross-platform browser helper tests."""

from pathlib import Path

from jobapply import browser


def test_normalize_runtime_path_is_unchanged_on_linux(monkeypatch):
    monkeypatch.setattr(browser.os, "name", "posix")
    assert browser.normalize_runtime_path("/mnt/e/resume.pdf") == "/mnt/e/resume.pdf"


def test_normalize_wsl_drive_path_for_windows(monkeypatch):
    monkeypatch.setattr(browser.os, "name", "nt")
    assert browser.normalize_runtime_path("/mnt/e/Job Search/resume.pdf") == (
        "E:\\Job Search\\resume.pdf"
    )


def test_normalize_wsl_home_path_for_windows(monkeypatch):
    monkeypatch.setattr(browser.os, "name", "nt")
    monkeypatch.setenv("WSL_DISTRO_NAME", "Ubuntu")
    assert browser.normalize_runtime_path("/home/exampleuser/Job Search/resume.pdf") == (
        "\\\\wsl.localhost\\Ubuntu\\home\\exampleuser\\Job Search\\resume.pdf"
    )


def test_linux_profile_remains_project_local(monkeypatch):
    monkeypatch.setattr(browser.os, "name", "posix")
    assert browser.browser_profile_dir() == Path(".pw-profile")
