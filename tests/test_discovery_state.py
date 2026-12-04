import json

from jobapply.discovery_state import (
    empty_state,
    load_state,
    record_outcome,
    retryable_urls,
    save_state,
    should_process,
)


URL = "https://www.linkedin.com/jobs/view/123"


def test_load_migrates_old_message_state_without_treating_it_as_url_completion(tmp_path):
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"processed_email_ids": ["message-1"]}))
    state = load_state(path)
    assert state["version"] == 2
    assert state["legacy_processed_email_ids"] == ["message-1"]
    assert state["jobs"] == {}
    assert should_process(state, URL)


def test_terminal_outcome_suppresses_url_unless_reprocess_requested():
    state = empty_state()
    record_outcome(state, URL, "saved", source_message_id="message-1")
    assert should_process(state, URL) is False
    assert should_process(state, URL, reprocess=True) is True


def test_old_rubric_terminal_score_is_automatically_reprocessed():
    state = empty_state()
    record_outcome(state, URL, "skipped", reason_code="llm_skip")
    state["jobs"]["123"].pop("rubric_version")
    assert should_process(state, URL) is True


def test_transient_outcome_retries_up_to_limit_and_can_be_overridden():
    state = empty_state()
    for _ in range(3):
        record_outcome(state, URL, "timeout", reason_code="page_load_timeout")
    assert should_process(state, URL) is False
    assert should_process(state, URL, retry_failed=True) is True
    assert retryable_urls(state) == []
    assert retryable_urls(state, retry_failed=True) == [URL]


def test_atomic_save_round_trips_and_uses_private_permissions(tmp_path):
    path = tmp_path / "state.json"
    state = empty_state()
    record_outcome(state, URL, "incomplete", reason_code="short_or_missing_jd")
    save_state(state, path)
    assert load_state(path)["jobs"]["123"]["status"] == "incomplete"
    assert path.stat().st_mode & 0o777 == 0o600
    assert list(tmp_path.glob("*.tmp")) == []


def test_state_never_contains_jd_or_email_body():
    state = empty_state()
    record_outcome(state, URL, "skipped", reason_code="llm_skip")
    serialized = json.dumps(state)
    assert "description" not in serialized
    assert "email_body" not in serialized
