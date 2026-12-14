"""Unit tests for ZAC's browser login."""

from typing import TYPE_CHECKING
from typing import cast

from podiumd_tests import zac_screens
from podiumd_tests.bootstrap.steps import ADMIN

if TYPE_CHECKING:
    from playwright.sync_api import Page


def test_admin_login_uses_the_profiles_zac_url_and_the_admins_password(env_factory, profile_factory, monkeypatch):
    env = env_factory(
        profile_factory(urls={"zac": "https://zac.example.test"}),
        environ={"PODIUMD_TESTS_SECRET_PTEST_BOOTSTRAP_ADMIN_PASSWORD": "pw"},
    )
    page = cast("Page", object())
    calls = []
    monkeypatch.setattr(zac_screens, "redirect_login", lambda *args: calls.append(args) or "session")
    assert zac_screens.admin_login(page, env) == "session"
    assert calls == [(page, env, "https://zac.example.test", ADMIN.username, "pw")]
