import json

import pytest

from jobapply.application_assistant import ApplicationMappingError, map_fields
from jobapply.application_inventory import (
    InventoryItem,
    answer_matches_options,
    build_inventory,
    resolve_mapped_answer,
)
from jobapply.application_models import FieldMapping, FieldSnapshot
from jobapply.providers import ProviderError, StructuredOutputProvider


class FakeProvider(StructuredOutputProvider):
    def __init__(self, result=None, error=None):
        super().__init__("unused", "fake")
        self.result = result
        self.error = error
        self.prompt = ""
        self.schema = None

    def generate(self, prompt, schema):
        self.prompt = prompt
        self.schema = schema
        if self.error:
            raise self.error
        return json.dumps(self.result)


def field(**overrides):
    values = {
        "field_id": "field-0",
        "label": "Will you require employer support for a work permit? *",
        "control_type": "radio",
        "required": "required",
        "options": ["Yes", "No"],
        "current_state": "empty",
        "visible": True,
        "enabled": True,
    }
    values.update(overrides)
    return FieldSnapshot(**values)


def test_mapper_receives_inventory_keys_but_never_candidate_values():
    inventory = {
        "sponsorship_required": InventoryItem(
            "sponsorship_required", "Requires employer sponsorship", "PRIVATE-NO"
        )
    }
    provider = FakeProvider(
        {
            "mappings": [
                {
                    "field_id": "field-0",
                    "inventory_key": "sponsorship_required",
                    "status": "mapped",
                    "transform": "identity",
                    "confidence": "high",
                    "reason_code": "semantic_match",
                }
            ]
        }
    )
    mappings = map_fields(provider, [field()], inventory)
    assert mappings[0].inventory_key == "sponsorship_required"
    assert "sponsorship_required" in provider.prompt
    assert "PRIVATE-NO" not in provider.prompt


def test_mapper_rejects_an_invented_inventory_key():
    provider = FakeProvider(
        {
            "mappings": [
                {
                    "field_id": "field-0",
                    "inventory_key": "invented_fact",
                    "status": "mapped",
                    "transform": "identity",
                    "confidence": "high",
                    "reason_code": "semantic_match",
                }
            ]
        }
    )
    with pytest.raises(ApplicationMappingError, match="invented"):
        map_fields(
            provider,
            [field()],
            {"known": InventoryItem("known", "Known fact", "No")},
        )


def test_mapper_failure_has_a_safe_error_contract():
    provider = FakeProvider(error=ProviderError("network request contained details"))
    with pytest.raises(ApplicationMappingError, match="contract validation"):
        map_fields(
            provider,
            [field()],
            {"known": InventoryItem("known", "Known fact", "No")},
        )


def test_local_resolver_supports_boolean_inversion_without_llm_answering():
    mapping = FieldMapping(
        field_id="field-0",
        inventory_key="authorized",
        status="mapped",
        transform="invert_boolean",
        confidence="high",
        reason_code="semantic_match",
    )
    inventory = {"authorized": InventoryItem("authorized", "Can work", "Yes")}
    assert resolve_mapped_answer(mapping, inventory) == "No"


def test_option_validation_is_exact_after_normalization():
    assert answer_matches_options(" no ", ["Yes", "No"])
    assert not answer_matches_options("Probably not", ["Yes", "No"])


def test_legacy_qa_becomes_inventory_and_company_override_stays_local():
    config = {
        "qa": {"have you previously worked": "No"},
        "previous_employers": ["BMO"],
    }
    inventory = build_inventory(config, current_company="Bank of Montreal (BMO)")
    assert inventory["have you previously worked"].value == "Yes"
    assert inventory["have you previously worked"].public_definition() == {
        "key": "have you previously worked",
        "description": "have you previously worked",
    }
