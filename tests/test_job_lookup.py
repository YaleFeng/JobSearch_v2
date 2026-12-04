import base64

from jobapply.job_lookup import LookupResult, find_url_in_alerts


URL = "https://www.linkedin.com/jobs/view/123"


def result(*, email=False, state=None, notion=None):
    return LookupResult(
        url=URL,
        email_covered=email,
        email_evidence="test",
        state_record=state,
        notion_assessment=notion,
    )


def test_lookup_conclusions_distinguish_coverage_and_score_outcomes():
    assert result().conclusion == "NOT_COVERED_BY_EMAIL"
    assert result(email=True).conclusion == "COVERED_NOT_PROCESSED"
    assert result(email=True, state={"status": "skipped"}).conclusion == "SCORED_SKIP"
    assert result(email=True, state={"status": "expired"}).conclusion == "EXPIRED_NOT_SCORED"
    assert result(email=True, state={"status": "error"}).conclusion == "PROCESSING_FAILED"
    assert result(state={"status": "saved"}).conclusion == "SAVED_NOT_FOUND_IN_NOTION"


def test_notion_recommendation_is_more_specific_than_state():
    notion = {"recommendation": "Apply"}
    assert result(state={"status": "saved"}, notion=notion).conclusion == "SCORED_NOT_PRIORITY"
    notion["recommendation"] = "Priority Apply"
    assert result(state={"status": "saved"}, notion=notion).conclusion == "PRIORITY_APPLY"


class FakeRequest:
    def __init__(self, value):
        self.value = value

    def execute(self):
        return self.value


class FakeMessages:
    def list(self, **kwargs):
        assert kwargs["q"] == "123"
        return FakeRequest({"messages": [{"id": "message-1"}]})

    def get(self, **kwargs):
        body = base64.urlsafe_b64encode(f"New job: {URL}?tracking=x".encode()).decode()
        return FakeRequest(
            {"payload": {"mimeType": "text/plain", "body": {"data": body}}}
        )


class FakeUsers:
    def messages(self):
        return FakeMessages()


class FakeGmail:
    def users(self):
        return FakeUsers()


def test_find_url_in_alerts_requires_exact_canonical_url():
    assert find_url_in_alerts(FakeGmail(), "label", URL) is True
