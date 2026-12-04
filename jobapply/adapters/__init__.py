"""ATS adapter registry.

Add future platforms here without changing the generic runner or LLM mapping pipeline.
"""

from __future__ import annotations

from .base import ATSAdapter, AdapterRuntime, ApplyOutcome
from .workday.adapter import WorkdayAdapter


ADAPTER_TYPES: tuple[type[ATSAdapter], ...] = (WorkdayAdapter,)


def adapter_type_for_url(url: str | None) -> type[ATSAdapter] | None:
    for adapter_type in ADAPTER_TYPES:
        if adapter_type.can_handle(url):
            return adapter_type
    return None


def create_adapter(url: str | None, runtime: AdapterRuntime) -> ATSAdapter | None:
    adapter_type = adapter_type_for_url(url)
    return adapter_type(adapter_type.prepare_runtime(runtime)) if adapter_type else None


__all__ = [
    "ATSAdapter",
    "AdapterRuntime",
    "ApplyOutcome",
    "adapter_type_for_url",
    "create_adapter",
]
