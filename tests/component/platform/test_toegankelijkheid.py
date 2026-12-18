"""WCAG 2.1 AA: the public pages and the medewerker and inwoner start pages have no critical or serious axe-core violations.

Ported from TA regression 172. TA's check that a form does not require every field is dropped: the test form has one
field.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from playwright.sync_api import expect

from podiumd_tests.accessibility import violation_line
from podiumd_tests.accessibility import wcag_violations
from podiumd_tests.bootstrap.names import TEST_FORM
from podiumd_tests.bootstrap.steps import ADMIN
from podiumd_tests.bootstrap.steps import INWONER
from podiumd_tests.bootstrap.steps import KCC
from podiumd_tests.browser import refuse_cookies
from podiumd_tests.defects import expect_environment_issue
from podiumd_tests.defects import symptom
from podiumd_tests.kcc import kcc_login
from podiumd_tests.openinwoner import MIJN_ZAKEN_WIRING
from podiumd_tests.openinwoner import mijn_zaken_login
from podiumd_tests.pytest_plugin import requiring
from podiumd_tests.sources import regressietestscript
from podiumd_tests.zac_screens import admin_login

if TYPE_CHECKING:
    from collections.abc import Callable

    from playwright.sync_api import Page

    from podiumd_tests.environment import Environment

pytestmark = [
    pytest.mark.component,
    pytest.mark.ui,
    pytest.mark.source(
        "TA regression/172-architectuur-wcag-axe.spec.ts",
        "The public pages pass an automatic WCAG 2.1 AA scan with axe-core.",
    ),
]

# axe-core's impacts that fail the test; moderate and minor ones are left to the suppliers.
FAILING_IMPACTS = {"critical", "serious"}
# Non-strict: the violating elements depend on the user's rights (the inbox menu) and on what is loading.
ZAC_DASHBOARD = pytest.mark.xfail(
    strict=False,
    reason="[zac-64] ZAC 5.13.0's dashboard: idle mat-progress-bar without a name, toolbar buttons whose aria-label"
    " leaves out their visible text, search label contrast; same markup on main; not yet reported upstream",
)


def _open_portal(page: Page, env: Environment, need_bootstrap: Callable[..., None]) -> None:
    need_bootstrap()
    page.goto(f"{env.profile.urls['openinwoner']}/")
    refuse_cookies(page)


def _open_form(page: Page, env: Environment, need_bootstrap: Callable[..., None]) -> None:
    need_bootstrap("openformulieren-form")
    page.goto(f"{env.profile.urls['openformulieren']}/{TEST_FORM}/")
    # The form SDK renders the start page, with its heading, after the page has loaded.
    expect(page.get_by_role("heading", name=TEST_FORM)).to_be_visible()


def _open_mijn_zaken(page: Page, env: Environment, need_bootstrap: Callable[..., None]) -> None:
    need_bootstrap(INWONER.name, *MIJN_ZAKEN_WIRING)
    mijn_zaken_login(page, env)
    expect(page.get_by_role("heading", name="Mijn zaken")).to_be_visible()


def _open_zac(page: Page, env: Environment, need_bootstrap: Callable[..., None]) -> None:
    need_bootstrap(ADMIN.name)
    admin_login(page, env)
    # The navigation only renders once the SPA has loaded the user's rights.
    expect(page.get_by_role("button", name="Menu voor zaken", exact=True)).to_be_visible()


def _open_kiss(page: Page, env: Environment, need_bootstrap: Callable[..., None]) -> None:
    need_bootstrap(KCC.name)
    kcc_login(page, env, "kiss")
    page.goto(f"{env.profile.urls['kiss']}/")
    expect(page.get_by_role("banner").get_by_role("button", name="Zoeken")).to_be_visible()


PAGES = {
    "openinwoner": _open_portal,
    "openformulieren": _open_form,
    "mijn-zaken": _open_mijn_zaken,
    "zac": _open_zac,
    "kiss": _open_kiss,
}


@pytest.mark.tc("ARCH-001")
@pytest.mark.parametrize(
    "name",
    [
        requiring("openinwoner", "openinwoner"),
        requiring("openformulieren", "openformulieren"),
        requiring(
            "openinwoner", "mijn-zaken", test_id="mijn-zaken", marks=[pytest.mark.requires("openzaak", "keycloak")]
        ),
        requiring("zac", "zac", marks=[pytest.mark.requires("keycloak"), ZAC_DASHBOARD]),
        requiring("kiss", "kiss", marks=[pytest.mark.requires("keycloak")]),
    ],
)
@pytest.mark.source(
    regressietestscript("Architectuurkaders", "Tests tbv"),
    "Is er een WCAG 2.1 check succesvol doorlopen? (ZAC, Contact, Mijn zaken, portaal en formulier)",
)
@pytest.mark.scenario("""
    Given each page: the portal homepage, the test form, the inwoner's Mijn zaken, ZAC's dashboard and KISS's start page
    When the page is rendered in a browser, after the login where it needs one
    Then an axe-core scan finds no critical or serious WCAG 2.1 AA violation
""")
def test_page_has_no_critical_wcag_violation(
    page: Page, podiumd_env: Environment, need_bootstrap: Callable[..., None], name: str, request: pytest.FixtureRequest
) -> None:
    """The page, as rendered, has no critical or serious WCAG 2.1 AA violation (TA reg-172)."""
    PAGES[name](page, podiumd_env, need_bootstrap)
    failing = [v for v in wcag_violations(page) if v.get("impact") in FAILING_IMPACTS]
    # Open Inwoner's colours are the environment's theme, set in its admin.
    themed = [v for v in failing if name == "openinwoner" and v.get("id") == "color-contrast"]
    others = [violation_line(v) for v in failing if v not in themed]
    assert not others, "; ".join(others)
    if themed:
        expect_environment_issue(
            request, podiumd_env, "open-inwoner-13", "the environment's Open Inwoner theme colours fail color-contrast"
        )
    with symptom():
        assert not themed, "; ".join(violation_line(v) for v in themed)
