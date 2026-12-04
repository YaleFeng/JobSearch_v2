"""One-page LLM-assisted form pass with a deterministic fail-closed result."""

from __future__ import annotations

from dataclasses import dataclass

from .application_assistant import ApplicationMappingError, map_fields
from .application_inventory import (
    answer_matches_options,
    build_inventory,
    resolve_mapped_answer,
)
from .application_models import PageAudit
from .providers import StructuredOutputProvider


@dataclass(frozen=True)
class PageAssistResult:
    audit: PageAudit
    mapped: int = 0
    filled: int = 0
    skipped: int = 0
    mapping_error: str = ""


def assist_current_page(
    adapter,
    page,
    config: dict,
    provider: StructuredOutputProvider,
    *,
    deterministic_applied: dict[str, str] | None = None,
    current_company: str | None = None,
) -> PageAssistResult:
    """Map unresolved semantic fields, fill from local config, and audit the page.

    ``deterministic_applied`` values are intentionally ignored; only the labels are used to
    avoid sending already-resolved identity questions to the provider.
    """
    fields = adapter.extract_fields(page)
    applied_labels = {
        label.strip().casefold() for label in (deterministic_applied or {})
    }
    candidates = [
        field
        for field in fields
        if field.visible
        and field.enabled
        and field.control_type != "file"
        and field.label.strip().casefold() not in applied_labels
        and (
            field.current_state != "present"
            or field.control_type in {"radio", "checkbox", "select"}
        )
    ]
    inventory = build_inventory(config, current_company=current_company)
    if not candidates or not inventory:
        return PageAssistResult(audit=adapter.audit_fields(fields))

    try:
        mappings = map_fields(provider, candidates, inventory)
    except ApplicationMappingError as exc:
        candidate_ids = {field.field_id for field in candidates}
        return PageAssistResult(
            audit=adapter.audit_fields(
                fields, unresolved_mapping_ids=candidate_ids
            ),
            mapping_error=str(exc),
        )

    by_id = {field.field_id: field for field in candidates}
    failed_ids: set[str] = set()
    unresolved_ids: set[str] = set()
    mapped = filled = skipped = 0

    for mapping in mappings:
        field = by_id[mapping.field_id]
        answer = resolve_mapped_answer(mapping, inventory)
        if answer is None:
            unresolved_ids.add(field.field_id)
            continue
        mapped += 1
        if not answer_matches_options(answer, field.options):
            failed_ids.add(field.field_id)
            continue
        outcome = adapter.fill_snapshot_answer(page, field, answer)
        if outcome == "filled":
            filled += 1
        elif outcome == "skipped":
            skipped += 1
        else:
            failed_ids.add(field.field_id)

    final_fields = adapter.extract_fields(page)
    audit = adapter.audit_fields(
        final_fields,
        failed_mapping_ids=failed_ids,
        unresolved_mapping_ids=unresolved_ids,
    )
    return PageAssistResult(
        audit=audit,
        mapped=mapped,
        filled=filled,
        skipped=skipped,
    )
