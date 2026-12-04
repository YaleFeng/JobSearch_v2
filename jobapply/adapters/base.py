"""Platform-neutral contract implemented by every ATS adapter."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from ..application_models import FieldSnapshot, PageAudit
from ..providers import StructuredOutputProvider


SUBMIT_UNVERIFIED_PREFIX = "SUBMIT_CLICKED_UNVERIFIED"


@dataclass(frozen=True)
class ApplyOutcome:
    status: str
    note: str = ""


@dataclass(frozen=True)
class AdapterRuntime:
    config: dict
    provider: StructuredOutputProvider
    pause: Callable[[str], None]
    screenshot_dir: Path
    require_password: bool = False


class ATSAdapter(ABC):
    """One ATS owns URL trust, DOM operations, navigation, and submission semantics."""

    name: str

    def __init__(self, runtime: AdapterRuntime):
        self.runtime = runtime

    @classmethod
    def prepare_runtime(cls, runtime: AdapterRuntime) -> AdapterRuntime:
        """Inject adapter-specific runtime values without coupling the runner to an ATS."""
        return runtime

    def start_note(self, existing_notes: str | None) -> str:
        """Return the safe Notion note written before this adapter opens a form."""
        if (existing_notes or "").startswith(SUBMIT_UNVERIFIED_PREFIX):
            return existing_notes or ""
        return "ATS application opened; completion not yet confirmed"

    @classmethod
    @abstractmethod
    def can_handle(cls, url: str | None) -> bool:
        """Return True only for URLs this adapter safely recognizes."""

    @classmethod
    @abstractmethod
    def stable_url(cls, url: str | None) -> str | None:
        """Return a credential-safe persistent URL, or None."""

    @abstractmethod
    def apply(
        self,
        page,
        url: str,
        job_title: str,
        *,
        current_company: str | None = None,
        auto: bool = False,
        submit: bool = False,
    ) -> ApplyOutcome:
        """Drive one application according to this ATS's verified safety rules."""

    @abstractmethod
    def extract_fields(self, page) -> list[FieldSnapshot]:
        """Return a privacy-safe page snapshot for semantic mapping and audit."""

    @abstractmethod
    def fill_snapshot_answer(self, page, field: FieldSnapshot, answer) -> str:
        """Return filled/skipped/failed after applying one local inventory value."""

    @abstractmethod
    def audit_fields(
        self,
        fields: list[FieldSnapshot],
        *,
        failed_mapping_ids: set[str] | None = None,
        unresolved_mapping_ids: set[str] | None = None,
    ) -> PageAudit:
        """Return the deterministic navigation safety decision."""
