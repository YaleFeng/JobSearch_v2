import json
from pathlib import Path

from jobapply.adapters import AdapterRuntime
from jobapply.adapters.workday import WorkdayAdapter
from jobapply.adapters.workday.fields import audit_fields, extract_fields
from jobapply.application_flow import assist_current_page
from jobapply.providers import ProviderError, StructuredOutputProvider


class FakeProvider(StructuredOutputProvider):
    def __init__(self, mappings=None, error=None):
        super().__init__("unused", "fake")
        self.mappings = mappings or []
        self.error = error
        self.calls = 0

    def generate(self, prompt, schema):
        self.calls += 1
        if self.error:
            raise self.error
        return json.dumps({"mappings": self.mappings})


def make_adapter(provider):
    return WorkdayAdapter(
        AdapterRuntime(
            config={},
            provider=provider,
            pause=lambda message: None,
            screenshot_dir=Path("."),
        )
    )


def test_extractor_and_audit_distinguish_required_optional_and_ignored_fields(page):
    page.set_content(
        """
        <label for='required'>Portfolio URL *</label>
        <input id='required' required value=''>
        <label for='optional'>Middle name (Optional)</label>
        <input id='optional' value=''>
        <label for='disabled'>Disabled required *</label>
        <input id='disabled' required disabled value=''>
        <div style='display:none'>
          <label for='hidden'>Hidden required *</label><input id='hidden' required>
        </div>
        <label for='trap'>Leave this field blank</label>
        <input id='trap' required value=''>
        """
    )
    fields = extract_fields(page)
    labels = {item.label for item in fields}
    assert "Hidden required *" not in labels
    assert "Leave this field blank" not in labels
    assert next(item for item in fields if item.label == "Portfolio URL *").required == "required"
    assert next(item for item in fields if item.label == "Middle name (Optional)").required == "optional"
    audit = audit_fields(fields)
    assert audit.empty_required == ["Portfolio URL *"]
    assert audit.safe_to_advance is False


def test_optional_empty_field_does_not_block_advance(page):
    page.set_content(
        "<label for='middle'>Middle name (Optional)</label><input id='middle' value=''>"
    )
    assert audit_fields(extract_fields(page)).safe_to_advance is True


def test_semantic_mapping_fills_required_radio_from_local_inventory(page):
    page.set_content(
        """
        <div role='group' aria-labelledby='question'>
          <label id='question'>Will you need employer immigration support now or later? *</label>
          <label><input type='radio' name='support' value='yes'>Yes</label>
          <label><input type='radio' name='support' value='no'>No</label>
        </div>
        """
    )
    provider = FakeProvider(
        [
            {
                "field_id": "field-0",
                "inventory_key": "do you require sponsorship",
                "status": "mapped",
                "transform": "identity",
                "confidence": "high",
                "reason_code": "semantic_match",
            }
        ]
    )
    result = assist_current_page(
        make_adapter(provider),
        page,
        {"qa": {"do you require sponsorship": "No"}},
        provider,
    )
    assert result.audit.safe_to_advance is True
    assert result.filled == 1
    assert page.locator('input[value="no"]').is_checked()


def test_provider_error_leaves_required_empty_and_blocks_navigation(page):
    page.set_content(
        "<label for='q'>Can you work in Canada? *</label><input id='q' required value=''>"
    )
    provider = FakeProvider(error=ProviderError("offline"))
    result = assist_current_page(
        make_adapter(provider),
        page,
        {"qa": {"are you legally authorized to work": "Yes"}},
        provider,
    )
    assert result.mapping_error
    assert result.audit.safe_to_advance is False
    assert result.audit.empty_required == ["Can you work in Canada? *"]


def test_provider_error_blocks_required_prefilled_semantic_question(page):
    page.set_content(
        """
        <div role='group' aria-labelledby='question'>
          <label id='question'>Will you require sponsorship?*</label>
          <label><input type='radio' name='support' value='yes' checked>Yes</label>
          <label><input type='radio' name='support' value='no'>No</label>
        </div>
        """
    )
    provider = FakeProvider(error=ProviderError("offline"))
    result = assist_current_page(
        make_adapter(provider),
        page,
        {"qa": {"do you require sponsorship": "No"}},
        provider,
    )
    assert result.audit.empty_required == []
    assert result.audit.unresolved_required == ["Will you require sponsorship?*"]
    assert result.audit.safe_to_advance is False


def test_honeypot_never_reaches_llm(page):
    page.set_content(
        "<label for='trap'>This input is for robots only</label><input id='trap' required>"
    )
    provider = FakeProvider()
    result = assist_current_page(
        make_adapter(provider), page, {"qa": {"known": "No"}}, provider
    )
    assert provider.calls == 0
    assert result.audit.safe_to_advance is True
