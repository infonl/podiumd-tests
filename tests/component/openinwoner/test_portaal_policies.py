"""Open Inwoner's pages raise no Content-Security-Policy or Permissions-Policy violation in the browser."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from playwright.sync_api import expect

from podiumd_tests.bootstrap.steps import ADMIN
from podiumd_tests.browser import refuse_cookies
from podiumd_tests.openinwoner import ADMIN_GROUP
from podiumd_tests.openinwoner import admin_login

if TYPE_CHECKING:
    from collections.abc import Callable

    from playwright.sync_api import ConsoleMessage
    from playwright.sync_api import Page

    from podiumd_tests.environment import Environment

pytestmark = [pytest.mark.component, pytest.mark.ui, pytest.mark.requires("openinwoner")]

PUBLIC_PAGES = ("/", "/search/?term=informatie", "/contactformulier/")
# The admin's own pages and a rich text editor, where a stricter staff CSP shows first.
ADMIN_PAGES = ("/admin/", "/admin/pdc/product/add/", "/admin/accounts/user/")
# Chromium's console texts for a blocked resource or feature. Not "Error with Permissions-Policy
# header: Unrecognized feature", which Chromium logs for a feature it does not know and blocks nothing.
POLICY_TEXTS = ("violates the following Content Security Policy", "Permissions policy violation")


# django CMS's toolbar scripts, whose inline handlers and styles Open Inwoner's own Playwright test ignores too.
CMS_TOOLBAR_SCRIPTS = "/static/cms/js/"


def watch_violations(page: Page, ignored_source: str | None = None) -> list[str]:
    """The policy violations the browser reports on the page from now on, apart from those of scripts under
    ignored_source; the list fills as they come.
    """

    def note(message: ConsoleMessage) -> None:
        source = str(message.location.get("url", ""))
        if any(t in message.text for t in POLICY_TEXTS) and not (ignored_source and ignored_source in source):
            found.append(message.text)

    found: list[str] = []
    page.on("console", note)
    return found


def visit(page: Page, base: str, paths: tuple[str, ...], ignored_source: str | None = None) -> list[str]:
    """Open each page until its network is idle; the violations, each with the page it showed on."""
    found = watch_violations(page, ignored_source)
    reported: list[str] = []
    for path in paths:
        page.goto(base + path, wait_until="networkidle")
        reported += [f"{path}: {text}" for text in found]
        found.clear()
    return reported


@pytest.mark.source(
    "podiumd-tests",
    "Open Inwoner 2.5.0 enforces a stricter CSP for staff and a Permissions Policy; a page it breaks shows it in the console.",
)
@pytest.mark.scenario("""
    Given a visitor who is not logged in
    When the visitor opens the homepage, the search and the contactformulier of Open Inwoner
    Then the browser reports no Content-Security-Policy or Permissions-Policy violation
""")
def test_public_pages_raise_no_policy_violation(page: Page, podiumd_env: Environment) -> None:
    """The homepage, search and contact form raise no CSP or Permissions-Policy violation."""
    base = podiumd_env.profile.urls["openinwoner"]
    page.goto(f"{base}/")
    refuse_cookies(page)
    assert not visit(page, base, PUBLIC_PAGES)


@pytest.mark.xdist_group(ADMIN_GROUP)
@pytest.mark.source(
    "upstream maykinmedia/open-inwoner src/open_inwoner/cms/tests/test_homepage_editing_playwright.py",
    "The homepage with the CMS toolbar works for staff under the CSP.",
)
@pytest.mark.source(
    "podiumd-tests",
    "Open Inwoner 2.5.0 enforces a stricter CSP for staff and a Permissions Policy; a page it breaks shows it in the console.",
)
@pytest.mark.scenario("""
    Given the test admin logs in to the Open Inwoner admin through Keycloak
    When the admin opens the admin's start page, a new product and the user list
    Then the browser reports no Content-Security-Policy or Permissions-Policy violation
    And the admin stays logged in
    When the admin opens the portal's homepage, with the CMS toolbar
    Then the browser reports no violation there either, apart from the toolbar's own scripts
""")
def test_admin_pages_raise_no_policy_violation(
    page: Page, podiumd_env: Environment, need_bootstrap: Callable[..., None]
) -> None:
    """The admin and the homepage with the CMS toolbar, as staff logged in through Keycloak, raise no policy violation."""
    need_bootstrap(ADMIN.name)
    base = podiumd_env.profile.urls["openinwoner"]
    admin_login(page, podiumd_env)
    assert not visit(page, base, ADMIN_PAGES)
    assert page.url == base + ADMIN_PAGES[-1], f"not logged in to the admin: {page.url}"
    # Unlike the admin, the frontend applies the CSP to staff, who get the CMS toolbar there.
    assert not visit(page, base, ("/",), CMS_TOOLBAR_SCRIPTS)
    expect(page.locator(".cms-toolbar")).to_be_visible()
