"""Field-diff engine: fill a form field only when its value actually needs to change.

Two uses:
  - needs_update(current_on_page, desired): the per-field gate the form-filler calls before
    .fill()/.select_option() — skip when the page already shows the desired value.
  - load/save_last_state + changed_fields: persist the last successful submission to
    .last_submission_state.json and report what changed run-over-run.
"""

import json


def normalize(value):
    """Canonical form for comparison: stringified, surrounding whitespace trimmed."""
    if value is None:
        return ""
    return str(value).strip()


def needs_update(current_value, desired_value):
    """True when the field should be (re)filled — its current value differs from desired.

    Case-sensitive (so 'alex' vs 'Alex' is a real difference), whitespace-insensitive at edges.
    """
    return normalize(current_value) != normalize(desired_value)


def changed_fields(desired, cached):
    """Map of {label: value} in `desired` that differ from (or are absent in) `cached`."""
    return {k: v for k, v in desired.items() if needs_update(cached.get(k), v)}


def load_last_state(path):
    """Load the last-submission cache; return {} if missing or unreadable."""
    try:
        with open(path) as f:
            return json.load(f)
    except (FileNotFoundError, ValueError, OSError):
        return {}


def save_last_state(path, state):
    """Persist the last-submission field values as pretty, stable JSON."""
    with open(path, "w") as f:
        json.dump(state, f, indent=2, sort_keys=True)
