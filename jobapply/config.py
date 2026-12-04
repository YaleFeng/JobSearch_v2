"""Load the populated apply_config.yaml. The file itself is treated as opaque."""

import sys
from typing import Any
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from .browser import normalize_runtime_path


class ApplyConfig(BaseModel):
    """Structural validation without moving identity data out of the user's YAML."""

    model_config = ConfigDict(extra="allow")

    login: dict[str, Any]
    qa: dict[str, Any] = Field(default_factory=dict)
    previous_employers: list[str] = Field(default_factory=list)
    resume_path: str
    upload_resume_early: bool = False
    cover_letter_path: str = ""
    work_experience: list[dict[str, Any]] = Field(default_factory=list)
    education: list[dict[str, Any]] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def required_identity(self):
        missing = [key for key in ("first_name", "last_name") if not self.login.get(key)]
        if missing:
            raise ValueError("login is missing required key(s): " + ", ".join(missing))
        if not self.resume_path.strip():
            raise ValueError("resume_path must not be blank")
        return self


def _safe_validation_message(exc):
    messages = []
    for error in exc.errors(include_url=False, include_input=False):
        location = ".".join(str(part) for part in error.get("loc", ())) or "config"
        messages.append(f"{location}: {error.get('msg', 'invalid value')}")
    return "; ".join(messages)


def load_config(path):
    """Parse the YAML config at `path`. Exit with a setup hint when it is missing."""
    path = Path(path)
    if not path.exists():
        sys.exit(
            f"Missing {path}.\n"
            f"  cp apply_config.example.yaml apply_config.yaml\n"
            f"  then edit it with your credentials and Q&A."
        )
    try:
        with open(path, encoding="utf-8") as f:
            raw = yaml.safe_load(f)
    except yaml.YAMLError as exc:
        sys.exit(f"Invalid {path}: YAML syntax error ({type(exc).__name__}).")
    try:
        config = ApplyConfig.model_validate(raw).model_dump()
        config["resume_path"] = normalize_runtime_path(config["resume_path"])
        config["cover_letter_path"] = normalize_runtime_path(config.get("cover_letter_path")) or ""
        return config
    except ValidationError as exc:
        sys.exit(f"Invalid {path}: {_safe_validation_message(exc)}")
