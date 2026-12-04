"""Candidate fact inventory helpers.

Only inventory keys and descriptions may be sent to an LLM. Values stay in local memory and
are resolved by Python after a mapping has been validated.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .application_models import FieldMapping
from .matching import matches_previous_employer


@dataclass(frozen=True)
class InventoryItem:
    key: str
    description: str
    value: Any

    def public_definition(self) -> dict[str, str]:
        return {"key": self.key, "description": self.description}


def build_inventory(
    config: dict, *, current_company: str | None = None
) -> dict[str, InventoryItem]:
    """Build a canonical inventory while remaining compatible with the current ``qa`` map.

    A future config can use ``qa_inventory`` entries with ``description`` and ``value``. Until
    then, each existing ``qa`` key is itself a stable, allowed inventory key. The associated
    answer is never included in the public definition.
    """
    result: dict[str, InventoryItem] = {}
    structured = config.get("qa_inventory") or {}
    for key, raw in structured.items():
        if not isinstance(key, str) or not key.strip() or not isinstance(raw, dict):
            continue
        if "value" not in raw:
            continue
        clean_key = key.strip()
        description = str(raw.get("description") or clean_key).strip()
        result[clean_key] = InventoryItem(clean_key, description, raw["value"])

    for key, value in (config.get("qa") or {}).items():
        if not isinstance(key, str) or not key.strip():
            continue
        clean_key = key.strip()
        normalized = clean_key.casefold()
        if (
            "previously worked" in normalized
            or "previously been employed" in normalized
        ) and matches_previous_employer(
            current_company, config.get("previous_employers") or []
        ):
            value = "Yes"
        result.setdefault(clean_key, InventoryItem(clean_key, clean_key, value))
    return result


def _boolean(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    normalized = str(value).strip().casefold()
    if normalized in {"yes", "true", "y", "1"}:
        return True
    if normalized in {"no", "false", "n", "0"}:
        return False
    return None


def resolve_mapped_answer(
    mapping: FieldMapping, inventory: dict[str, InventoryItem]
) -> Any | None:
    """Resolve a validated mapping locally; never ask the provider for the answer."""
    if mapping.status != "mapped" or mapping.confidence != "high":
        return None
    item = inventory.get(mapping.inventory_key or "")
    if item is None:
        return None
    if mapping.transform == "identity":
        return item.value
    boolean = _boolean(item.value)
    if boolean is None:
        return None
    return "No" if boolean else "Yes"


def answer_matches_options(answer: Any, options: list[str]) -> bool:
    """Require an exact normalized choice when the ATS advertises a finite option list."""
    if not options:
        return True
    normalized = str(answer).strip().casefold()
    return any(normalized == option.strip().casefold() for option in options)
