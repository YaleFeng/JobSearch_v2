"""Strict models shared by ATS extraction, semantic mapping, and safety audit."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


RequiredState = Literal["required", "optional", "unknown"]
CurrentState = Literal["empty", "present", "invalid", "unknown"]
ControlType = Literal[
    "text", "textarea", "select", "radio", "checkbox", "file", "unknown"
]


class FieldSnapshot(BaseModel):
    """A privacy-safe description of one visible form field.

    Values typed by the candidate are deliberately excluded. The model only needs the
    question, available choices, and whether a value is already present.
    """

    model_config = ConfigDict(extra="forbid")

    field_id: str = Field(pattern=r"^field-\d+$")
    label: str = Field(min_length=1, max_length=500)
    control_type: ControlType
    required: RequiredState
    options: list[str] = Field(default_factory=list, max_length=100)
    current_state: CurrentState
    visible: bool
    enabled: bool


MappingStatus = Literal["mapped", "unresolved", "ambiguous"]
AnswerTransform = Literal["identity", "invert_boolean"]
MappingConfidence = Literal["high", "medium", "low"]
MappingReason = Literal[
    "semantic_match",
    "no_inventory_match",
    "multiple_possible_matches",
    "insufficient_context",
]


class FieldMapping(BaseModel):
    """LLM output. It identifies a fact but never contains the fact's value."""

    model_config = ConfigDict(extra="forbid")

    field_id: str = Field(pattern=r"^field-\d+$")
    inventory_key: str | None
    status: MappingStatus
    transform: AnswerTransform
    confidence: MappingConfidence
    reason_code: MappingReason

    @model_validator(mode="after")
    def validate_mapping(self) -> "FieldMapping":
        if self.status == "mapped" and not self.inventory_key:
            raise ValueError("mapped fields require inventory_key")
        if self.status != "mapped" and self.inventory_key is not None:
            raise ValueError("unresolved fields must not name an inventory key")
        return self


class MappingResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mappings: list[FieldMapping] = Field(max_length=100)


class PageAudit(BaseModel):
    """Result of the deterministic safety gate immediately before navigation."""

    model_config = ConfigDict(extra="forbid")

    empty_required: list[str] = Field(default_factory=list)
    invalid_required: list[str] = Field(default_factory=list)
    unresolved_required: list[str] = Field(default_factory=list)
    ambiguous_requirement: list[str] = Field(default_factory=list)
    optional_unresolved: list[str] = Field(default_factory=list)

    @property
    def safe_to_advance(self) -> bool:
        return not (
            self.empty_required
            or self.invalid_required
            or self.unresolved_required
            or self.ambiguous_requirement
        )

    @property
    def blockers(self) -> list[str]:
        return list(
            dict.fromkeys(
                self.empty_required
                + self.invalid_required
                + self.unresolved_required
                + self.ambiguous_requirement
            )
        )
