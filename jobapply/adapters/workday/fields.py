"""Workday field extraction, local filling, and deterministic page audit."""

from __future__ import annotations

import re
from typing import Any

from ...application_models import FieldSnapshot, PageAudit
from .forms import fill_if_changed, try_choice, try_dropdown


_HONEYPOT = re.compile(
    r"robots? only|do not (?:enter|fill)|leave (?:this )?(?:field )?blank|honeypot",
    re.I,
)


_EXTRACT_FIELDS_JS = r"""
() => {
  const visible = el => {
    if (!el) return false;
    const style = getComputedStyle(el);
    return style.visibility !== 'hidden' && style.display !== 'none'
      && el.getClientRects().length > 0;
  };
  const clean = value => (value || '').replace(/\s+/g, ' ').trim();
  const allLabels = Array.from(document.querySelectorAll('label'));
  const result = [];

  allLabels.forEach((label, index) => {
    if (!visible(label)) return;
    const text = clean(label.innerText || label.textContent);
    if (!text || text.length > 500) return;

    let control = label.control || null;
    if (!control && label.htmlFor) control = document.getElementById(label.htmlFor);
    if (!control) control = label.querySelector('input,textarea,select,button,[role="combobox"]');
    let scope = label.closest('fieldset,[role="group"],[data-automation-id*="question"]');

    // Option labels such as "Yes" and "No" are not independent questions when a group
    // points to another element as its accessible question label.
    const directType = clean(control?.getAttribute('type')).toLowerCase();
    if (control && ['radio', 'checkbox'].includes(directType) && scope) {
      const ownerId = scope.getAttribute('aria-labelledby');
      if (ownerId && label.id !== ownerId) return;
    }

    let target = control;
    if (!target && scope) target = scope;
    if (!target || !visible(target)) return;

    const controls = target.matches?.('input,textarea,select,button,[role="combobox"]')
      ? [target]
      : Array.from(target.querySelectorAll(
          'input,textarea,select,button,[role="radio"],[role="checkbox"],[role="combobox"]'
        )).filter(visible);
    if (!controls.length) return;

    const enabled = controls.some(el => !el.disabled && el.getAttribute('aria-disabled') !== 'true');
    const invalid = controls.some(el => el.getAttribute('aria-invalid') === 'true');
    const explicitOptional = /\boptional\b|\bnot required\b|\bnot mandatory\b/i.test(text);
    const explicitRequired = controls.some(el =>
      el.required || el.getAttribute('aria-required') === 'true'
    ) || target.getAttribute?.('aria-required') === 'true';
    const markerRequired = /\*/.test(text) || /\brequired\b/i.test(text);
    const required = explicitOptional ? 'optional'
      : (explicitRequired || markerRequired ? 'required' : 'unknown');

    let controlType = 'unknown';
    const tags = controls.map(el => el.tagName.toLowerCase());
    const types = controls.map(el => clean(el.getAttribute('type')).toLowerCase());
    const roles = controls.map(el => clean(el.getAttribute('role')).toLowerCase());
    if (types.includes('radio') || roles.includes('radio')) controlType = 'radio';
    else if (types.includes('checkbox') || roles.includes('checkbox')) controlType = 'checkbox';
    else if (types.includes('file')) controlType = 'file';
    else if (tags.includes('select') || roles.includes('combobox')) controlType = 'select';
    else if (tags.includes('textarea')) controlType = 'textarea';
    else if (tags.includes('input')) controlType = 'text';

    let present = false;
    if (controlType === 'radio' || controlType === 'checkbox') {
      present = controls.some(el => el.checked || el.getAttribute('aria-checked') === 'true');
    } else if (controlType === 'file') {
      present = controls.some(el => el.files && el.files.length > 0);
    } else {
      present = controls.some(el => {
        const value = 'value' in el ? clean(el.value) : '';
        const ariaValue = clean(el.getAttribute('aria-valuetext'));
        return Boolean(value || ariaValue);
      });
    }

    const options = [];
    controls.forEach(el => {
      if (el.tagName.toLowerCase() === 'select') {
        Array.from(el.options || []).forEach(option => {
          const name = clean(option.textContent);
          if (name && option.value !== '') options.push(name);
        });
      }
      if (['radio', 'checkbox'].includes(clean(el.getAttribute('type')).toLowerCase())
          || ['radio', 'checkbox'].includes(clean(el.getAttribute('role')).toLowerCase())) {
        const optionLabel = el.labels?.[0];
        const name = clean(optionLabel?.innerText || el.getAttribute('aria-label') || el.value);
        if (name && name !== text) options.push(name);
      }
    });

    result.push({
      field_id: `field-${index}`,
      label: text,
      control_type: controlType,
      required,
      options: [...new Set(options)].slice(0, 100),
      current_state: invalid ? 'invalid' : (present ? 'present' : 'empty'),
      visible: true,
      enabled,
    });
  });
  return result;
}
"""


def extract_fields(page) -> list[FieldSnapshot]:
    """Extract privacy-safe fields without reading or serializing their current values."""
    raw_fields = page.evaluate(_EXTRACT_FIELDS_JS)
    fields = []
    for raw in raw_fields:
        if _HONEYPOT.search(raw.get("label", "")):
            continue
        fields.append(FieldSnapshot.model_validate(raw))
    return fields


def _label_for_snapshot(page, field: FieldSnapshot):
    index = int(field.field_id.removeprefix("field-"))
    labels = page.locator("label")
    if index >= labels.count():
        return None
    label = labels.nth(index)
    try:
        current_text = re.sub(r"\s+", " ", label.inner_text() or "").strip()
        if current_text != field.label:
            return None
    except Exception:
        return None
    return label


def fill_snapshot_answer(page, field: FieldSnapshot, answer: Any) -> str:
    """Apply a local inventory value to the exact extracted field.

    Returns ``filled``, ``skipped``, or ``failed``. The answer is never logged.
    """
    label = _label_for_snapshot(page, field)
    if label is None:
        return "failed"
    label_text = field.label

    if field.control_type == "radio":
        return "filled" if try_choice(page, answer, label=label) else "failed"

    if field.control_type == "checkbox":
        normalized = str(answer).strip().casefold()
        desired = normalized in {"yes", "true", "1", "y"}
        try:
            control = page.get_by_label(label_text, exact=False).first
            if control.is_checked() == desired:
                return "skipped"
            control.set_checked(desired, timeout=2500)
            return "filled"
        except Exception:
            return "failed"

    if field.control_type == "select":
        try:
            control = page.get_by_label(label_text, exact=False).first
            current = control.input_value(timeout=1000)
            if str(current).strip().casefold() == str(answer).strip().casefold():
                return "skipped"
            control.select_option(label=str(answer), timeout=2500)
            return "filled"
        except Exception:
            return "filled" if try_dropdown(page, label_text, answer) else "failed"

    if field.control_type in {"text", "textarea"}:
        return fill_if_changed(page, label_text[:100], answer)
    return "failed"


def audit_fields(
    fields: list[FieldSnapshot],
    *,
    failed_mapping_ids: set[str] | None = None,
    unresolved_mapping_ids: set[str] | None = None,
) -> PageAudit:
    """Compute the only decision allowed to gate Save/Continue."""
    failed_mapping_ids = failed_mapping_ids or set()
    unresolved_mapping_ids = unresolved_mapping_ids or set()
    empty_required = []
    invalid_required = []
    unresolved_required = []
    optional_unresolved = []

    for field in fields:
        if not field.visible or not field.enabled:
            continue
        if field.required == "required":
            if field.current_state == "empty":
                empty_required.append(field.label)
            elif field.current_state in {"invalid", "unknown"}:
                invalid_required.append(field.label)
            if (
                field.field_id in failed_mapping_ids
                or field.field_id in unresolved_mapping_ids
            ):
                unresolved_required.append(field.label)
        elif field.field_id in unresolved_mapping_ids:
            optional_unresolved.append(field.label)

    return PageAudit(
        empty_required=list(dict.fromkeys(empty_required)),
        invalid_required=list(dict.fromkeys(invalid_required)),
        unresolved_required=list(dict.fromkeys(unresolved_required)),
        optional_unresolved=list(dict.fromkeys(optional_unresolved)),
    )
