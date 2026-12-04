"""Shared local Chromium profile helpers.

The persistent profile contains live session cookies and is therefore credential data. This
module only identifies the local path and removes impossible empty lock artifacts; it never
copies, logs, or inspects profile contents.
"""

from __future__ import annotations

import os
import re
import stat
from pathlib import Path


os.environ.setdefault("PLAYWRIGHT_HOST_PLATFORM_OVERRIDE", "ubuntu24.04-x64")

PROFILE_DIR = Path(".pw-profile")


def browser_profile_dir() -> Path:
    """Use a Windows-local Chrome profile when the CLI runs under Windows Python."""
    if os.name == "nt":
        local_app_data = os.getenv("LOCALAPPDATA")
        if not local_app_data:
            raise RuntimeError("LOCALAPPDATA is required for the Windows browser profile")
        return Path(local_app_data) / "JobSearchAutomation" / "chrome-profile"
    return PROFILE_DIR


def normalize_runtime_path(value: str | None) -> str | None:
    """Translate common WSL paths when the application is run by Windows Python."""
    if not value or os.name != "nt":
        return value
    match = re.match(r"^/mnt/([a-zA-Z])(?:/(.*))?$", value)
    if match:
        suffix = (match.group(2) or "").replace("/", "\\")
        return f"{match.group(1).upper()}:\\{suffix}"
    if value.startswith("/home/"):
        distro = os.getenv("WSL_DISTRO_NAME", "Ubuntu")
        suffix = value.lstrip("/").replace("/", "\\")
        return f"\\\\wsl.localhost\\{distro}\\{suffix}"
    return value


def launch_persistent_browser(playwright, *, headless: bool):
    """Launch the native visible browser for the current operating system."""
    profile_dir = browser_profile_dir()
    profile_dir.mkdir(parents=True, exist_ok=True)
    kwargs = {"headless": headless}
    if os.name == "nt":
        kwargs["channel"] = "chrome"
        kwargs["args"] = ["--no-first-run", "--no-default-browser-check"]
    return playwright.chromium.launch_persistent_context(str(profile_dir), **kwargs)


def cleanup_invalid_profile_locks(profile_dir: Path | None = None) -> list[str]:
    """Remove only empty regular Chromium singleton files left by an interrupted run."""
    profile_dir = profile_dir or browser_profile_dir()
    removed: list[str] = []
    for name in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
        path = Path(profile_dir) / name
        try:
            metadata = path.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISREG(metadata.st_mode) and metadata.st_size == 0:
            path.unlink()
            removed.append(name)
    return removed
