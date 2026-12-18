"""Unit tests for the navigation retry, the browser logins, the axe scan, Open Beheer's session and the Django admin login."""

import platform

from contextlib import nullcontext
from inspect import unwrap

import pytest
import requests

from playwright.sync_api import Error as PlaywrightError

from podiumd_tests import accessibility
from podiumd_tests import browser
from podiumd_tests import browser_fixtures
from podiumd_tests import openbeheer
from podiumd_tests import vpn_routes
from podiumd_tests.accessibility import violation_line
from podiumd_tests.accessibility import wcag_violations
from podiumd_tests.auth.django_admin import AdminLoginError
from podiumd_tests.auth.django_admin import admin_login
from podiumd_tests.auth.django_admin import footer_release
from podiumd_tests.auth.django_admin import is_logged_in
from podiumd_tests.browser import NETWORK_CHANGED
from podiumd_tests.browser import browser_session
from podiumd_tests.browser import cancel_login
from podiumd_tests.browser import challenge_login
from podiumd_tests.browser import configure_totp
from podiumd_tests.browser import context_args
from podiumd_tests.browser import guard_navigation
from podiumd_tests.browser import headless_page
from podiumd_tests.browser import launch_args
from podiumd_tests.browser import redirect_login
from podiumd_tests.browser import refuse_cookies
from podiumd_tests.browser import retry_network_change
from podiumd_tests.browser import share_cookies

APP = "https://pabc.example.test"
COOKIE = {"name": "session", "value": "s1", "domain": "pabc.example.test"}


@pytest.fixture(autouse=True)
def no_login_lock(monkeypatch):
    monkeypatch.setattr(browser, "one_login_at_a_time", lambda _user: nullcontext())


@pytest.fixture(autouse=True)
def not_wsl1(monkeypatch):
    monkeypatch.setattr(platform, "release", lambda: "6.8.0-48-generic")


def test_launch_args_map_every_profile_host_to_the_ingress_ip(page_env):
    env = page_env()
    assert launch_args(env) == []
    env.ingress_ip = lambda: "10.0.0.1"
    launched = launch_args(env)
    assert len(launched) == 1
    assert launched[0].startswith("--host-resolver-rules=MAP ita.example.test 10.0.0.1,MAP kiss.example.test 10.0.0.1")


def test_launch_args_map_every_profile_host_to_its_ipv4_address_in_an_ipv4_run(page_env, monkeypatch):
    monkeypatch.setattr(vpn_routes, "ipv4_addresses", lambda host: [] if host.startswith("pabc") else ["80.0.0.7"])
    env = page_env()
    assert launch_args(env, {}) == []
    launched = launch_args(env, {vpn_routes.IPV4_ONLY: "1"})
    assert launched[0].startswith("--host-resolver-rules=MAP ita.example.test 80.0.0.7,MAP kiss.example.test 80.0.0.7")
    assert "pabc" not in launched[0]


def test_suite_fixtures_extend_pytest_playwrights_settings(page_env, fake_page):
    env = page_env()
    env.ingress_ip = lambda: "10.0.0.1"
    launched = unwrap(browser_fixtures.fixture_launch_args)({"args": ["--own"]}, env)
    assert launched["args"][0] == "--own"
    assert launched["args"][-1].startswith("--host-resolver-rules=")
    context = unwrap(browser_fixtures.fixture_context_args)({"viewport": None}, env)
    assert context == {"viewport": None, **context_args(env), "locale": "nl-NL"}
    page = unwrap(browser_fixtures.fixture_navigation_guard)(fake_page())
    page.goto("https://x.test/")
    assert page.url == "https://x.test/"


@pytest.mark.parametrize(
    ("release", "expected"),
    [
        ("4.4.0-26100-Microsoft", ["--disable-gpu", "--no-sandbox"]),
        ("6.6.87.2-microsoft-standard-WSL2", []),
        ("6.8.0-48-generic", []),
        ("25.1.0", []),
    ],
)
def test_platform_args_turn_off_sandbox_and_gpu_only_on_wsl1(release, expected):
    assert browser.platform_args(release) == expected


def test_launch_args_start_with_the_platform_args(page_env, monkeypatch):
    monkeypatch.setattr(platform, "release", lambda: "4.4.0-26100-Microsoft")
    env = page_env()
    assert launch_args(env) == ["--disable-gpu", "--no-sandbox"]
    env.ingress_ip = lambda: "10.0.0.1"
    assert launch_args(env)[:2] == ["--disable-gpu", "--no-sandbox"]


def test_context_args_skip_certificate_checks_only_for_a_local_ca(page_env):
    assert context_args(page_env()) == {}
    assert context_args(page_env(ca_bundle={"configmap": "ca", "key": "ca.pem"})) == {"ignore_https_errors": True}


class FakeChromium:
    """Playwright's chromium: records its calls in calls; the new context's page is page."""

    def __init__(self, page, calls):
        self.page: object = page
        self.calls: list[object] = calls

    def launch(self, args):
        self.calls.append(("launch", args))
        return self

    def new_context(self, **kwargs):
        self.calls.append(("context", kwargs))
        return type("C", (), {"new_page": lambda _s: self.page})()

    def close(self):
        self.calls.append("close")


def test_headless_page_guards_navigation_and_closes_the_browser(monkeypatch, page_env, fake_page):
    page = fake_page()
    calls: list[object] = []
    playwright = type("P", (), {"chromium": FakeChromium(page, calls)})()
    monkeypatch.setattr(browser, "sync_playwright", lambda: nullcontext(playwright))
    with headless_page(page_env()) as opened:
        assert opened is page
        assert "goto" in vars(page)
    assert calls == [("launch", []), ("context", {}), "close"]


def test_redirect_login_logs_in_and_takes_the_browser_cookies(fake_page, page_env):
    page = fake_page(landings=[f"{APP}/"], cookies=[COOKIE])
    http = redirect_login(page, page_env(), APP, "kcc", "pw")
    assert page.actions == [
        ("goto", f"{APP}/"),
        ("fill", "#username", "kcc"),
        ("fill", "#password", "pw"),
        ("click", "#kc-login"),
    ]
    assert http.cookies.get("session") == "s1"
    assert page.waits[0](f"{APP}/zaken")
    assert not page.waits[0]("https://keycloak.example.test/")


def test_challenge_login_waits_until_the_signin_callback_is_done(fake_page, page_env):
    page = fake_page()
    challenge_login(page, page_env(), APP, "kcc", "pw")
    assert page.actions[0] == ("goto", f"{APP}/api/challenge?returnUrl=%2F")
    assert not page.waits[0](f"{APP}/signin-oidc")
    assert page.waits[0](f"{APP}/")


def test_configure_totp_submits_the_code_of_the_offered_key(fake_page, monkeypatch):
    monkeypatch.setattr(browser, "totp", lambda secret: f"code-{secret}")
    page = fake_page(texts={"#kc-totp-secret-key": "ABCD EFGH"})
    configure_totp(page)
    assert page.actions == [
        ("click", "link:Unable to scan?"),
        ("fill", "#totp", "code-ABCD EFGH"),
        ("click", "#saveTOTPBtn"),
    ]


def test_browser_session_copies_cookies_without_domain(fake_page, page_env):
    http = browser_session(fake_page(cookies=[{"name": "a", "value": "1"}]), page_env())
    assert http.cookies.get("a") == "1"


def test_refuse_cookies_clicks_only_a_visible_banner(fake_page):
    hidden = fake_page()
    refuse_cookies(hidden)
    assert hidden.actions == []
    shown = fake_page(texts={"button:Alles weigeren": "Alles weigeren"})
    refuse_cookies(shown)
    assert shown.actions == [("click", "button:Alles weigeren")]


def test_wcag_violations_injects_axe_and_runs_the_aa_rules(monkeypatch, fake_page):
    monkeypatch.setattr(accessibility, "_axe_script", lambda: "/* axe */")
    violation = {"id": "color-contrast", "impact": "serious", "help": "Contrast", "nodes": [{}, {}]}
    page = fake_page(evaluated=[None, {"violations": [violation]}])
    assert wcag_violations(page) == [violation]
    assert page.actions[0] == ("evaluate", "/* axe */", None)
    options = page.actions[1][2]
    assert options["runOnly"]["values"] == accessibility.WCAG21_AA
    assert violation_line(violation) == "color-contrast (serious, 2 elements): Contrast"
    violation["nodes"] = [{"target": [".logo > a"]}]
    assert violation_line(violation) == "color-contrast (serious, 1 elements): Contrast [.logo > a]"


def test_openbeheer_session_logs_in_through_the_oidc_login(monkeypatch, page_env):
    logins = []
    monkeypatch.setattr(openbeheer, "form_login", lambda _http, url, user, pw: logins.append((url, user, pw)))
    assert isinstance(openbeheer.openbeheer_session(page_env(), "beheerder", "pw"), requests.Session)
    assert logins[0][0].startswith("https://openbeheer.example.test/")
    assert logins[0][1:] == ("beheerder", "pw")


LOGIN_FORM = (
    '<input name="csrfmiddlewaretoken" value="c1">'
    '<input name="admin_login_view-current_step" value="auth">'
    '<input name="next" value="/admin/">'
)


def test_admin_login_posts_the_wizard_step_with_csrf_and_next(fake_http, monkeypatch, response_factory):
    sent = fake_http()
    monkeypatch.setattr(
        requests.Session,
        "get",
        lambda _s, url, **_k: response_factory(body=LOGIN_FORM.encode(), url=url),
    )
    admin_login(requests.Session(), "https://oz.example.test", "admin", "pw")
    assert sent[0].url == "https://oz.example.test/admin/login/"
    body = str(sent[0].body)
    for field in ("csrfmiddlewaretoken=c1", "current_step=auth", "auth-username=admin", "next=%2Fadmin%2F"):
        assert field in body


def test_admin_login_refuses_a_form_without_wizard_step(monkeypatch, response_factory):
    monkeypatch.setattr(requests.Session, "get", lambda _s, url, **_k: response_factory(body=b"<form>", url=url))
    with pytest.raises(AdminLoginError, match="no two-factor step field"):
        admin_login(requests.Session(), "https://oz.example.test", "admin", "pw")


def test_admin_login_refuses_a_form_without_csrf_token(monkeypatch, response_factory):
    form = b'<input name="admin_login_view-current_step" value="auth">'
    monkeypatch.setattr(requests.Session, "get", lambda _s, url, **_k: response_factory(body=form, url=url))
    with pytest.raises(AdminLoginError, match="no CSRF token"):
        admin_login(requests.Session(), "https://oz.example.test", "admin", "pw")


def test_is_logged_in_wants_the_username_and_no_login_form(response_factory):
    assert is_logged_in(response_factory(body=b"Welkom, <strong>admin</strong>"), "admin")
    assert not is_logged_in(response_factory(body=b'<strong>admin</strong><input name="auth-username">'), "admin")
    assert not is_logged_in(response_factory(status=500, body=b"<strong>admin</strong>"), "admin")


def test_footer_release_reads_the_maykin_common_footer():
    footer = '<span class="version__release">\n        versie 1.31.1\n    </span>'
    assert footer_release(footer) == "1.31.1"
    assert footer_release(footer.replace("versie 1.31.1", "version v2.5.1")) == "2.5.1"
    assert footer_release("<footer></footer>") is None


def test_goto_and_reload_are_repeated_after_a_network_change_and_warn(fake_page):
    fake = fake_page(errors=[f"Page.goto: {NETWORK_CHANGED} at x"])
    page = guard_navigation(fake)
    with pytest.warns(UserWarning, match="goto .*retry 1 of 2"):
        assert page.goto("https://app.example.test/a") == "https://app.example.test/a"
    fake.errors.append(NETWORK_CHANGED)
    with pytest.warns(UserWarning, match="reload .*retry 1 of 2"):
        page.reload()
    assert [a[0] for a in fake.actions].count("pause") == 2
    assert fake.actions[-1] == ("reload", "https://app.example.test/a")


def test_other_errors_and_a_third_network_change_are_raised(fake_page):
    with pytest.raises(PlaywrightError, match="ERR_CONNECTION_REFUSED"):
        guard_navigation(fake_page(errors=["net::ERR_CONNECTION_REFUSED"])).goto("https://x.test/")
    fake = fake_page(errors=[NETWORK_CHANGED for _ in range(3)])
    with pytest.warns(UserWarning, match="retry 2 of 2"), pytest.raises(PlaywrightError):
        retry_network_change(fake, lambda: fake.goto("https://x.test/"), "goto")
    assert [a[0] for a in fake.actions].count("pause") == 2


def test_share_cookies_gives_the_browser_the_sessions_cookies():
    added = []
    page = type("P", (), {"context": type("C", (), {"add_cookies": staticmethod(added.extend)})()})()
    http = requests.Session()
    http.cookies.set("sessionid", "abc", domain="app.test", path="/")
    share_cookies(http, page)  # pyright: ignore[reportArgumentType]  # duck-typed page
    assert added == [{"name": "sessionid", "value": "abc", "domain": "app.test", "path": "/"}]


def test_a_refused_login_callback_fails_with_the_page_title(fake_page):
    app = "https://forms.example.test"
    refused = fake_page(landings=[f"{app}/auth/digid/callback?code=c"], texts={"title": "Bad Request (400)"})
    with pytest.raises(AssertionError, match=r"refused at https://forms.example.test/auth/digid/callback: Bad Request"):
        browser.leave_login_callback(refused, app, "/callback")
    passed = fake_page(landings=[f"{app}/klacht/"])
    browser.leave_login_callback(passed, app, "/callback")
    assert passed.url == f"{app}/klacht/"


def test_cancel_login_sends_the_cancel_error_and_state_to_the_redirect_uri(fake_page):
    query = "client_id=c&redirect_uri=https%3A%2F%2Fpabc.example.test%2Fcallback%2F&state=s1"
    page = fake_page(landings=[f"https://keycloak.example.test/realms/r/protocol/openid-connect/auth?{query}"])
    cancel_login(page)
    assert not page.waits[0](f"{APP}/")
    assert page.actions == [
        ("goto", f"{APP}/callback/?error=access_denied&error_description=The+user+cancelled&state=s1"),
    ]


def test_start_problem_names_the_missing_library(monkeypatch, env_factory):
    message = (
        "BrowserType.launch: Target page, context or browser has been closed\n"
        "  - chrome-headless-shell: error while loading shared libraries: libatk-1.0.so.0: cannot open\n"
    )

    def refuse(_env):
        raise PlaywrightError(message)

    monkeypatch.setattr(browser, "headless_page", refuse)
    assert browser.start_problem(env_factory()).endswith("libatk-1.0.so.0: cannot open")
    monkeypatch.setattr(browser, "headless_page", lambda _env: nullcontext())
    assert not browser.start_problem(env_factory())
