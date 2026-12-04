"""Unit tests for the field-diff engine that drives 'only fill the difference'."""
import json

from jobapply.diff_engine import (
    needs_update,
    normalize,
    load_last_state,
    save_last_state,
    changed_fields,
)


# ----------------- normalize -----------------

def test_normalize_trims_whitespace():
    assert normalize("  Alex  ") == "Alex"


def test_normalize_none_is_empty_string():
    assert normalize(None) == ""


def test_normalize_coerces_non_strings():
    assert normalize(5) == "5"


# ----------------- needs_update (fill only when live value differs from desired) -----------------

def test_needs_update_false_when_equal():
    assert needs_update("Alex", "Alex") is False


def test_needs_update_false_ignoring_surrounding_whitespace():
    assert needs_update("  Alex ", "Alex") is False


def test_needs_update_true_when_different():
    assert needs_update("Yvan", "Alex") is True


def test_needs_update_true_when_field_empty_but_value_wanted():
    assert needs_update("", "Alex") is True


def test_needs_update_false_when_both_empty():
    assert needs_update("", "") is False


def test_needs_update_case_sensitive():
    # Don't skip a fill just because of a case difference.
    assert needs_update("alex", "Alex") is True


# ----------------- cache file load/save -----------------

def test_load_last_state_missing_file_returns_empty(tmp_path):
    assert load_last_state(tmp_path / "nope.json") == {}


def test_save_then_load_roundtrip(tmp_path):
    path = tmp_path / ".last_submission_state.json"
    state = {"First Name*": "Alex", "City*": "Unionville"}
    save_last_state(path, state)
    assert json.loads(path.read_text()) == state
    assert load_last_state(path) == state


def test_load_last_state_corrupt_file_returns_empty(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text("{not valid json")
    assert load_last_state(path) == {}


# ----------------- changed_fields (desired vs cached) -----------------

def test_changed_fields_returns_only_differences():
    desired = {"First Name*": "Alex", "City*": "Toronto", "Phone*": "555"}
    cached = {"First Name*": "Alex", "City*": "Unionville"}  # City changed, Phone is new
    assert changed_fields(desired, cached) == {"City*": "Toronto", "Phone*": "555"}


def test_changed_fields_empty_when_identical():
    same = {"First Name*": "Alex"}
    assert changed_fields(same, dict(same)) == {}
