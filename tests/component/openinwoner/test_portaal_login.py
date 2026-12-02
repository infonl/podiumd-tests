"""Open Inwoner in a browser: DigiD and eHerkenning login through Keycloak's mock end in a session, unless cancelled.

Ported from ExternalsPodiumD smoke 05b and 99 (TA portaal login specs) and TA regression 84; needs wiring W1.
"""

from __future__ import annotations

import re

from typing import TYPE_CHECKING

import pytest

from playwright.sync_api import expect

from podiumd_tests.bootstrap.steps import IDENTITIES
from podiumd_tests.browser import cancel_login
from podiumd_tests.openinwoner import count_accounts
from podiumd_tests.openinwoner import delete_account
from podiumd_tests.openinwoner import portal_login
from podiumd_tests.openinwoner import portal_login_url
from podiumd_tests.seed.openklant import partijen_of
from podiumd_tests.sources import regressietestscript

if TYPE_CHECKING:
    from collections.abc import Callable

    from playwright.sync_api import Page

    from podiumd_tests.bootstrap.keycloak import KeycloakUser
    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment

pytestmark = [
    pytest.mark.component,
    pytest.mark.flow("inwoner-login"),
    pytest.mark.ui,
    pytest.mark.core,
    pytest.mark.requires("openinwoner", "keycloak"),
]

INWONER, INWONER2, BEDRIJF = IDENTITIES
FAILED = re.compile(r"/(accounts/login|login/failure)/")


@pytest.mark.parametrize(
    ("method", "user"), [("digid", INWONER), ("eherkenning", BEDRIJF)], ids=["digid", "eherkenning"]
)
@pytest.mark.source(
    "EX tests/smoke/05-portaal-digid-login.spec.ts",
    "An inwoner logs in through the Keycloak DigiD-OIDC mock and lands on a logged-in page.",
)
@pytest.mark.source(
    "EX tests/smoke/99-portaal-eherkenning-login.spec.ts",
    "The test company logs in through the Keycloak eHerkenning-OIDC mock and gets a session.",
)
@pytest.mark.scenario("""
    Given a test identity for DigiD or eHerkenning
    When the identity logs in to Open Inwoner through Keycloak's DigiD or eHerkenning mock
    Then the portal does not show a login or failure page
    And the browser has an Open Inwoner session
""")
def test_login_through_the_keycloak_mock_starts_a_session(
    page: Page,
    podiumd_env: Environment,
    need_bootstrap: Callable[..., None],
    method: str,
    user: KeycloakUser,
) -> None:
    """The test identity logs in and lands on the portal, not on a login or failure page."""
    need_bootstrap(user.name, "openinwoner-oidc-mock")
    portal_login(page, podiumd_env, method, user)
    expect(page).not_to_have_url(FAILED)
    cookies = [c.get("name") for c in page.context.cookies()]
    assert "open_inwoner_sessionid" in cookies, "no Open Inwoner session cookie"


@pytest.mark.source(
    "TA regression/84-portaal-ingelogd-sessie.spec.ts",
    "After a DigiD login the session opens Mijn zaken, and logging out ends it.",
)
@pytest.mark.scenario("""
    Given an inwoner logged in with DigiD
    When the inwoner opens Mijn zaken
    Then Mijn zaken is shown
    When the inwoner logs out and opens Mijn zaken again
    Then the portal asks for a login
""")
def test_logout_ends_the_session(page: Page, podiumd_env: Environment, need_bootstrap: Callable[..., None]) -> None:
    """Logged in, Mijn zaken opens; after logging out it asks for a login again (TA reg-84)."""
    need_bootstrap(INWONER.name, "openinwoner-oidc-mock", "openinwoner-cms-pages")
    portal = podiumd_env.profile.urls["openinwoner"]
    portal_login(page, podiumd_env, "digid", INWONER, "/mijn-zaken/")
    expect(page).to_have_url(re.compile(r"/mijn-zaken/"))
    page.goto(f"{portal}/digid-oidc/logout/")
    page.goto(f"{portal}/mijn-zaken/")
    expect(page).to_have_url(re.compile(r"/accounts/login/\?next=/mijn-zaken/"))


@pytest.mark.requires("cluster", "openklant")
# The second inwoner: only this group logs it in, so its account can go.
@pytest.mark.xdist_group("inwoner2")
@pytest.mark.parametrize(
    ("method", "user", "lookup"),
    [("digid", INWONER2, "bsn"), ("eherkenning", BEDRIJF, "kvk")],
    ids=["digid", "eherkenning"],
)
@pytest.mark.source(
    "upstream maykinmedia/open-inwoner src/open_inwoner/accounts/tests/test_oidc_login_e2e.py",
    "Logging in again with DigiD or eHerkenning reuses the existing user instead of creating one.",
)
@pytest.mark.source(
    regressietestscript("Portaal"),
    "Iemand die nog onbekend is in portaal kan een (nieuw) profiel krijgen: bekendgemaakt in OpenKlant",
)
@pytest.mark.scenario("""
    Given a test identity for DigiD or eHerkenning
    And the DigiD identity has no account in Open Inwoner
    When the identity logs in to Open Inwoner twice in fresh sessions
    Then each login succeeds
    And Open Inwoner has one account for that BSN or KvK number
    And Open Klant has one partij for the BSN
""")
def test_second_login_reuses_the_account(  # fixtures and parameters
    page: Page,
    podiumd_env: Environment,
    openklant: ApiClient,
    need_bootstrap: Callable[..., None],
    method: str,
    user: KeycloakUser,
    lookup: str,
) -> None:
    """A first login makes the account, known as one partij in Open Klant; a second login reuses the account.

    The partij stays: Open Inwoner caches the uuid of a user's partij (OpenKlant2Config.partij_cache_timeout).
    """
    need_bootstrap(user.name, "openinwoner-oidc-mock", "openinwoner-openklant")
    number = user.attributes[lookup][0]
    if method == "digid":
        delete_account(podiumd_env, number)
    for _ in range(2):
        page.context.clear_cookies()
        portal_login(page, podiumd_env, method, user)
        expect(page).not_to_have_url(FAILED)
    assert count_accounts(podiumd_env, **{lookup: number}) == 1
    if method == "digid":
        assert len(partijen_of(openklant, number)) == 1


@pytest.mark.parametrize("method", ["digid", "eherkenning"])
@pytest.mark.source(
    "external RWS/keycloak-saml-identiteitsaanbieders cancel_response.xml",
    "A user who cancels at DigiD or eHerkenning returns to the portal's login page with a 'cancelled' message.",
)
@pytest.mark.scenario("""
    Given an inwoner or company starts to log in to Open Inwoner with DigiD or eHerkenning
    When the user cancels at DigiD or eHerkenning
    Then the portal's login page says the login was cancelled
    And the user is not logged in
""")
def test_cancelled_login_returns_to_the_login_page_with_a_message(
    page: Page, podiumd_env: Environment, need_bootstrap: Callable[..., None], method: str
) -> None:
    """A cancel at the identity provider ends on Open Inwoner's login page with its 'geannuleerd' message."""
    need_bootstrap("openinwoner-oidc-mock")
    page.goto(portal_login_url(podiumd_env, method, "/mijn-zaken/"))
    cancel_login(page)
    expect(page.get_by_role("alert")).to_contain_text(re.compile(f"inloggen met {method} geannuleerd", re.IGNORECASE))
    expect(page).to_have_url(re.compile(r"/accounts/login/"))
    page.goto(f"{podiumd_env.profile.urls['openinwoner']}/mijn-zaken/")
    expect(page).to_have_url(re.compile(r"/accounts/login/\?next=/mijn-zaken/"))
