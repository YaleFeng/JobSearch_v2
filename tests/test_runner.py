"""Tests for safe runner startup helpers."""

from pathlib import Path

from playwright.sync_api import TimeoutError as PlaywrightTimeout

from jobapply import runner
from jobapply.adapters import AdapterRuntime
from jobapply.adapters.workday import WorkdayAdapter
from jobapply.adapters.workday import adapter as workday_driver
from jobapply.adapters.workday.adapter import (
    auto_sign_in,
    choose_application_method,
    dismiss_cookie_banner,
)
from jobapply.notion_io import ApplyJob
from jobapply.runner import cleanup_invalid_profile_locks, filter_jobs
from jobapply.application_models import PageAudit


def make_workday_adapter():
    return WorkdayAdapter(
        AdapterRuntime(
            config={},
            provider=None,
            pause=lambda message: None,
            screenshot_dir=Path("."),
        )
    )


def test_cleanup_removes_only_empty_regular_singleton_files(tmp_path):
    empty_lock = tmp_path / "SingletonLock"
    empty_lock.write_bytes(b"")
    nonempty_cookie = tmp_path / "SingletonCookie"
    nonempty_cookie.write_bytes(b"keep")
    target = tmp_path / "target"
    target.write_text("keep")
    socket_link = tmp_path / "SingletonSocket"
    socket_link.symlink_to(target)

    assert cleanup_invalid_profile_locks(tmp_path) == ["SingletonLock"]
    assert not empty_lock.exists()
    assert nonempty_cookie.read_bytes() == b"keep"
    assert socket_link.is_symlink()


def test_cleanup_tolerates_missing_profile_directory(tmp_path):
    assert cleanup_invalid_profile_locks(tmp_path / "missing") == []


def test_filter_jobs_matches_title_company_or_url_case_insensitively():
    jobs = [
        ("1", "https://example/one", "Artificial Intelligence & Data Architect", "BMO"),
        ("2", "https://example/two", "Data Scientist", "TD"),
    ]
    assert filter_jobs(jobs, "data architect") == [jobs[0]]
    assert filter_jobs(jobs, "bmo") == [jobs[0]]
    assert filter_jobs(jobs, "EXAMPLE/TWO") == [jobs[1]]
    assert filter_jobs(jobs, None) == jobs


def test_filter_jobs_supports_recoverable_apply_records():
    jobs = [
        ApplyJob(
            page_id="1",
            url="https://linkedin.example/one",
            title="Data Scientist",
            company="BMO",
            status="Incomplete",
            apply_url="https://bmo.wd3.myworkdayjobs.com/job/123",
            last_attempt=None,
            notes="manual field required",
        )
    ]
    assert filter_jobs(jobs, "wd3.myworkdayjobs") == jobs


def test_linkedin_navigation_timeout_is_retry_not_expired(monkeypatch):
    class Page:
        url = "https://www.linkedin.com/jobs/view/123"

        @staticmethod
        def goto(*args, **kwargs):
            raise PlaywrightTimeout("timeout")

        @staticmethod
        def close():
            pass

    class Context:
        @staticmethod
        def new_page():
            return Page()

    monkeypatch.setattr(
        runner,
        "classify_apply_page",
        lambda page: {"url": None, "state": "unknown"},
    )
    assert runner.resolve_apply_url(Context(), Page.url) == {
        "url": None,
        "state": "retry",
    }


def test_unverified_submit_marker_is_stable_contract():
    assert runner.SUBMIT_UNVERIFIED_PREFIX == "SUBMIT_CLICKED_UNVERIFIED"


def test_submission_gate_requires_request_and_non_recovery_clean_state():
    assert runner.submission_is_allowed(requested=True, recovery=False, notes="") is True
    assert runner.submission_is_allowed(requested=False, recovery=False, notes="") is False
    assert runner.submission_is_allowed(requested=True, recovery=True, notes="") is False
    assert runner.submission_is_allowed(
        requested=True,
        recovery=False,
        notes="SUBMIT_CLICKED_UNVERIFIED: check Candidate Home",
    ) is False


def test_workday_start_note_preserves_unverified_marker_only():
    marker = "SUBMIT_CLICKED_UNVERIFIED: check Candidate Home"
    adapter = make_workday_adapter()
    assert adapter.start_note(marker) == marker
    assert adapter.start_note("manual field required") == (
        "Workday application opened; completion not yet confirmed"
    )


def test_safe_url_for_log_removes_query_fragment_and_userinfo():
    assert runner.safe_url_for_log(
        "https://user:secret@example.com/job/123?token=secret#section"
    ) == "https://example.com/job/123"


def test_required_blocker_prevents_next_button_click(monkeypatch):
    clicked = False

    def fake_click_next(page):
        nonlocal clicked
        clicked = True
        return True

    monkeypatch.setattr(workday_driver, "click_next", fake_click_next)
    audit = PageAudit(empty_required=["Work authorization *"])
    assert make_workday_adapter().click_next_if_safe(object(), audit) is False
    assert clicked is False


def test_clean_audit_allows_next_button_click(monkeypatch):
    monkeypatch.setattr(workday_driver, "click_next", lambda page: True)
    assert make_workday_adapter().click_next_if_safe(object(), PageAudit()) is True


def test_auto_sign_in_switches_out_of_create_account_before_filling(page):
    page.set_content(
        """
        <script>window.newPasswordTouched = false;</script>
        <main><p>Loading authentication...</p></main>
        <script>
          setTimeout(() => {
            document.querySelector('main').innerHTML = `
              <h1>Create Account</h1>
              <label for='new'>New Password</label>
              <input id='new' type='password' oninput='window.newPasswordTouched=true'>
              <label for='verify'>Verify New Password</label>
              <input id='verify' type='password' data-automation-id='verifyPassword'>
              <button id='switch'>Sign In</button>`;
            document.querySelector('#switch').onclick = () => {
              document.querySelector('main').innerHTML = `
                <h1>Sign In</h1>
                <button id="utility">Sign In</button>
                <form data-automation-id="signInForm">
                  <label for="email">Email Address</label><input id="email" type="email" data-automation-id="email">
                  <label for="password">Password</label><input id="password" type="password" data-automation-id="password">
                  <div aria-label="Sign In" role="button" data-automation-id="click_filter"
                    style="display:block;width:100px;height:30px">Sign In</div>
                  <button type="submit" data-automation-id="signInSubmitButton"
                    tabindex="-2" aria-hidden="true">Sign In</button>
                </form>`;
              document.querySelector('[data-automation-id="click_filter"]').onclick = () =>
                document.querySelector('form').requestSubmit();
              document.querySelector('form').onsubmit = event => {
                event.preventDefault();
                document.querySelector('main').innerHTML = '<h1>My Information</h1>';
              };
            };
          }, 200);
        </script>
        """
    )
    config = {"login": {"email": "alex@example.com", "password": "secret"}}
    assert auto_sign_in(page, config) is True
    assert page.evaluate("window.newPasswordTouched") is False


def test_auto_sign_in_uses_visible_workday_click_filter(page):
    page.set_content(
        """
        <main>
          <h1>Sign In</h1>
          <form data-automation-id="signInFormo">
            <label for="email">Email</label>
            <input id="email" type="email" data-automation-id="email" required>
            <label for="password">Password</label>
            <input id="password" type="password" data-automation-id="password" required>
            <div aria-label="Sign In" role="button" data-automation-id="click_filter"
              style="display:block;width:100px;height:30px">Sign In</div>
            <button type="submit" data-automation-id="signInSubmitButton"
              tabindex="-2" aria-hidden="true">Sign In</button>
          </form>
        </main>
        <script>
          // Simulate the real failure: native form submission alone does not transition.
          document.querySelector('form').onsubmit = event => event.preventDefault();
          document.querySelector('[data-automation-id="click_filter"]').onclick = () => {
            document.querySelector('main').innerHTML = '<h1>My Information</h1>';
          };
        </script>
        """
    )
    config = {"login": {"email": "alex@example.com", "password": "secret"}}
    assert auto_sign_in(page, config) is True
    assert page.get_by_role("heading", name="My Information").is_visible()


def test_auto_sign_in_never_falls_back_to_hidden_native_submit(page):
    page.set_content(
        """
        <script>window.nativeSubmits = 0;</script>
        <form data-automation-id="signInForm">
          <label for="email">Email</label>
          <input id="email" type="email" data-automation-id="email" required>
          <label for="password">Password</label>
          <input id="password" type="password" data-automation-id="password" required>
          <div aria-label="Sign In" role="button" data-automation-id="click_filter"></div>
          <button type="submit" data-automation-id="signInSubmitButton"
            tabindex="-2" aria-hidden="true">Sign In</button>
        </form>
        <script>
          document.querySelector('form').onsubmit = event => {
            event.preventDefault(); window.nativeSubmits += 1;
          };
        </script>
        """
    )
    config = {"login": {"email": "alex@example.com", "password": "secret"}}
    assert auto_sign_in(page, config) is False
    assert page.evaluate("window.nativeSubmits") == 0


def test_choose_application_method_never_falls_back_to_apply_manually(page):
    page.set_content(
        """
        <script>window.manualClicks = 0;</script>
        <button onclick="window.manualClicks += 1">Apply Manually</button>
        """
    )
    assert choose_application_method(
        page, {"upload_resume_early": False}
    ) is None
    assert page.evaluate("window.manualClicks") == 0


def test_choose_application_method_accepts_workday_anchor_with_button_role(page):
    page.set_content(
        """
        <script>window.lastApplicationSelected = false;</script>
        <a role="button" data-automation-id="useMyLastApplication"
           onclick="window.lastApplicationSelected = true">
          Use My Last Application
        </a>
        """
    )

    result = choose_application_method(page, {"upload_resume_early": False})

    assert result == "last_application"
    assert page.evaluate("window.lastApplicationSelected") is True


def test_workday_cookie_banner_declines_optional_cookies(page):
    page.set_content(
        """
        <script>window.cookieChoice = '';</script>
        <button onclick="window.cookieChoice = 'accept'">Accept Cookies</button>
        <button onclick="window.cookieChoice = 'decline'">Decline</button>
        """
    )

    assert dismiss_cookie_banner(page) is True
    assert page.evaluate("window.cookieChoice") == "decline"


def test_auto_sign_in_never_fills_create_account_without_safe_switch(page):
    page.set_content(
        """
        <h1>Create Account</h1>
        <label for='new'>New Password</label><input id='new' type='password'>
        <label for='verify'>Verify New Password</label><input id='verify' type='password'>
        """
    )
    config = {"login": {"email": "alex@example.com", "password": "secret"}}
    assert auto_sign_in(page, config) is False
    assert page.locator("#new").input_value() == ""
    assert page.locator("#verify").input_value() == ""
