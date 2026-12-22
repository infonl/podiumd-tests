"""Open Inwoner in a browser: DigiD and eHerkenning login through Keycloak's mock end in a session, unless cancelled.

Ported from ExternalsPodiumD smoke 05b and 99 (TA portaal login specs) and TA regression 84; needs wiring W1.
"""

from __future__ import annotations

import re

from typing import TYPE_CHECKING

import pytest

from playwright.sync_api import expect

from podiumd_tests.auth.keycloak_admin import user_email
from podiumd_tests.bootstrap.openinwoner import OI_PAGES
from podiumd_tests.bootstrap.openinwoner import SITE_CONFIGURATION
from podiumd_tests.bootstrap.steps import ADMIN
from podiumd_tests.bootstrap.steps import BEDRIJF
from podiumd_tests.bootstrap.steps import INWONER
from podiumd_tests.bootstrap.steps import INWONER2
from podiumd_tests.bootstrap.steps import openinwoner_account
from podiumd_tests.browser import cancel_login
from podiumd_tests.mailpit import received_message
from podiumd_tests.openinwoner import ADMIN_GROUP
from podiumd_tests.openinwoner import HOMEPAGE_TITLE
from podiumd_tests.openinwoner import LIST_TIMEOUT_MS
from podiumd_tests.openinwoner import MIJN_ZAKEN
from podiumd_tests.openinwoner import OI_MANUAL
from podiumd_tests.openinwoner import OI_TESTSCRIPT
from podiumd_tests.openinwoner import PORTAAL
from podiumd_tests.openinwoner import USER_MENU
from podiumd_tests.openinwoner import admin_login
from podiumd_tests.openinwoner import count_accounts
from podiumd_tests.openinwoner import delete_account
from podiumd_tests.openinwoner import follow_verification_link
from podiumd_tests.openinwoner import forget_inwoner
from podiumd_tests.openinwoner import pass_email_verification
from podiumd_tests.openinwoner import portal_login
from podiumd_tests.openinwoner import portal_login_url
from podiumd_tests.openinwoner import portal_logout
from podiumd_tests.openinwoner import set_config_fields
from podiumd_tests.openinwoner import sidenav_items
from podiumd_tests.seed.openklant import partijen_of

if TYPE_CHECKING:
    from collections.abc import Callable

    from playwright.sync_api import Page

    from podiumd_tests.bootstrap.keycloak import KeycloakUser
    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [
    pytest.mark.component,
    pytest.mark.flow("inwoner-login"),
    pytest.mark.ui,
    pytest.mark.core,
    pytest.mark.requires("openinwoner", "keycloak"),
]

NOTIFICATIES = "/mijn-profiel/notificaties/"
FAILED = re.compile(r"/(accounts/login|login/failure)/")
# The page of bootstrap step openinwoner-cms-pages for Mijn zaken.
MIJN_ZAKEN_TITLE = str(OI_PAGES[1]["title"])


@pytest.mark.tc("OI-001", "OI-003", "OI-059")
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
@pytest.mark.source("draaiboek OI-003", "After the login the portal shows a homepage.")
@pytest.mark.source(PORTAAL, "Na inloggen wordt een homepage getoond")
@pytest.mark.scenario("""
    Given a test identity for DigiD or eHerkenning
    When the identity logs in to Open Inwoner through Keycloak's DigiD or eHerkenning mock
    Then the portal does not show a login or failure page
    And the browser has an Open Inwoner session
    And the portal shows its homepage with the user menu of the logged-in user
    And the side navigation offers Mijn zaken
""")
def test_login_through_the_keycloak_mock_starts_a_session(
    page: Page,
    podiumd_env: Environment,
    need_bootstrap: Callable[..., None],
    method: str,
    user: KeycloakUser,
) -> None:
    """The test identity logs in and lands on the portal's homepage, logged in, not on a login or failure page."""
    need_bootstrap(user.name, "openinwoner-oidc-mock", "openinwoner-cms-pages")
    portal_login(page, podiumd_env, method, user)
    expect(page).not_to_have_url(FAILED)
    cookies = [c.get("name") for c in page.context.cookies()]
    assert "open_inwoner_sessionid" in cookies, "no Open Inwoner session cookie"
    expect(page).to_have_url(f"{podiumd_env.profile.urls['openinwoner']}/")
    expect(page).to_have_title(HOMEPAGE_TITLE)
    expect(page.locator(USER_MENU)).to_be_visible()
    # An environment's own Mijn zaken page keeps its own title ("Mijn Zaken" on ontw-dimp).
    assert MIJN_ZAKEN_TITLE.casefold() in [str(item["label"]).casefold() for item in sidenav_items(page)]


@pytest.mark.source(
    "external Dimpact-Samenwerking/testscripts 84-portaal-ingelogd-sessie.spec.ts",
    "Open Inwoner 2.3 and later log out through the confirm page /accounts/logout-confirm/ with Nu uitloggen.",
)
@pytest.mark.source(
    "TA regression/84-portaal-ingelogd-sessie.spec.ts",
    "After a DigiD login the session opens Mijn zaken, and logging out ends it.",
)
@pytest.mark.scenario("""
    Given an inwoner logged in with DigiD
    When the inwoner opens Mijn zaken
    Then Mijn zaken is shown
    When the inwoner chooses Uitloggen in the user menu and Nu uitloggen on the confirm page
    And opens Mijn zaken again
    Then the portal asks for a login
""")
def test_logout_ends_the_session(page: Page, podiumd_env: Environment, need_bootstrap: Callable[..., None]) -> None:
    """Logged in, Mijn zaken opens; after Uitloggen in the user menu it asks for a login again (TA reg-84)."""
    need_bootstrap(INWONER.name, "openinwoner-oidc-mock", "openinwoner-cms-pages")
    portal = podiumd_env.profile.urls["openinwoner"]
    portal_login(page, podiumd_env, "digid", INWONER, "/mijn-zaken/")
    expect(page).to_have_url(re.compile(r"/mijn-zaken/"))
    portal_logout(page)
    page.goto(f"{portal}/mijn-zaken/")
    expect(page).to_have_url(re.compile(r"/accounts/login/\?next=/mijn-zaken/"))


@pytest.mark.xdist_group(ADMIN_GROUP)
@pytest.mark.source(
    OI_MANUAL,
    "14.1.9: a user without BSN or KvK number gets the message that he has no access to the page (403) in Mijn zaken.",
)
@pytest.mark.scenario("""
    Given the test admin, who has no BSN or KvK number
    When the admin logs in to Open Inwoner through Keycloak and opens Mijn zaken
    Then Mijn zaken says the admin has no access to the page (403)
""")
def test_login_without_bsn_or_kvk_gets_no_mijn_zaken(
    page: Page, podiumd_env: Environment, need_bootstrap: Callable[..., None]
) -> None:
    """A Keycloak admin login, without BSN or KvK number, gets Open Inwoner's 403 message in Mijn zaken."""
    need_bootstrap(ADMIN.name, "openinwoner-cms-pages")
    admin_login(page, podiumd_env)
    mijn_zaken = podiumd_env.profile.urls["openinwoner"] + MIJN_ZAKEN
    page.goto(mijn_zaken)
    pass_email_verification(page, podiumd_env, {"email": user_email(ADMIN.username)}, mijn_zaken)
    # Staff may open the page itself; its list, loaded after the page, refuses.
    expect(page.get_by_text("geen toegang tot deze pagina (403)")).to_be_visible(timeout=LIST_TIMEOUT_MS)


@pytest.mark.tc("OI-005", "OI-021")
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
    PORTAAL,
    "Iemand die nog onbekend is in portaal kan een (nieuw) profiel krijgen: bekendgemaakt in OpenKlant",
)
@pytest.mark.scenario("""
    Given a test identity for DigiD or eHerkenning
    And the DigiD identity has no account in Open Inwoner
    When the identity logs in to Open Inwoner twice in fresh sessions
    Then each login succeeds
    And the second login adds no Open Inwoner account for that BSN or KvK number
    And a DigiD login has one account for the BSN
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
    counts = []
    for _ in range(2):
        page.context.clear_cookies()
        portal_login(page, podiumd_env, method, user)
        expect(page).not_to_have_url(FAILED)
        counts.append(count_accounts(podiumd_env, **{lookup: number}))
    # An environment can hold older accounts of the KvK number (ontw-dimp: 2 from 2026-09); none is added.
    assert counts[0] >= 1, counts
    assert counts[1] == counts[0], counts
    if method == "digid":
        assert counts[0] == 1
        assert len(partijen_of(openklant, number)) == 1


@pytest.fixture(name="new_inwoner2")
def fixture_new_inwoner2(
    podiumd_env: Environment, openklant: ApiClient, registry: ResourceRegistry, need_bootstrap: Callable[..., None]
) -> None:
    """The second inwoner without an account or e-mail address in Open Klant; e-mail verification and the notification channel choice switched on."""
    need_bootstrap(INWONER2.name, "openinwoner-oidc-mock", "openinwoner-cms-pages")
    old = set_config_fields(
        podiumd_env, SITE_CONFIGURATION, email_verification_required=True, enable_notification_channel_choice=True
    )
    registry.add("Open Inwoner's SiteConfiguration", lambda: set_config_fields(podiumd_env, SITE_CONFIGURATION, **old))
    bsn = INWONER2.attributes["bsn"][0]
    forget_inwoner(podiumd_env, openklant, bsn)
    # The test registers the inwoner again, with a verified e-mail address and a channel choice; bootstrap's
    # step openinwoner-oidc-mock prepares the account the cleanup puts back.
    prepared = openinwoner_account(INWONER2)
    registry.add(f"Open Inwoner account of {INWONER2.name}", lambda: delete_account(podiumd_env, bsn, prepared))


# Switches e-mail verification on for every account without a verified address.
@pytest.mark.tc("OI-045")
@pytest.mark.destructive
@pytest.mark.requires("cluster", "mailpit")
@pytest.mark.source(PORTAAL, "Iemand die onbekend is in portaal krijgt een email verificatie en kan dit bevestigen")
@pytest.mark.source(
    PORTAAL, "Notificatie voorkeur voor zaakgerelateerde notificaties kunnen worden aangegeven bij registratie"
)
@pytest.mark.source(
    OI_TESTSCRIPT,
    "F9 Bekijk ook de registratie afronden, e-mailadres verifiëren, het uitlogscherm en de keuze van een"
    " KvK-vestiging.",
)
@pytest.mark.usefixtures("new_inwoner2")
@pytest.mark.scenario("""
    Given Open Inwoner asks a new account to verify its e-mail address and to choose how it gets zaak notifications
    And an inwoner without an Open Inwoner account or an e-mail address in Open Klant
    When the inwoner logs in with DigiD and completes the registration, choosing digital only
    Then the portal mails a verification link, and shows no side navigation on either page
    When the inwoner follows the link
    Then the notification preferences open and keep the choice digital only
    When the inwoner saves a new e-mail address in Mijn profiel
    Then the portal asks to verify the new address before it opens Mijn zaken, and mails it a link
""")
def test_new_inwoner_verifies_email_and_chooses_notifications(
    page: Page,
    podiumd_env: Environment,
    openklant: ApiClient,
    mailpit: ApiClient,
    registry: ResourceRegistry,
) -> None:
    """A new account chooses its notification channel and verifies its e-mail address by mail, also once changed."""
    choice = 'input[name="case_notification_channel"][value="digital_only"]'

    def register(form: Page) -> None:
        assert not sidenav_items(form)
        # The radio button is styled away; its label takes the click.
        form.locator(choice).dispatch_event("click")

    portal_login(page, podiumd_env, "digid", INWONER2, NOTIFICATIES, registration=register, verify_email=False)
    expect(page).to_have_url(re.compile(r"verif"))
    assert not sidenav_items(page)
    mail = received_message(mailpit, registry, timeout=60, to=user_email(INWONER2.username))
    follow_verification_link(page, podiumd_env, str(mail["HTML"]))
    page.goto(podiumd_env.profile.urls["openinwoner"] + NOTIFICATIES)
    expect(page).to_have_url(re.compile(NOTIFICATIES))
    expect(page.locator(choice)).to_be_checked()
    _change_and_verify_email(page, podiumd_env, openklant, mailpit, registry)


def _change_and_verify_email(
    page: Page, env: Environment, openklant: ApiClient, mailpit: ApiClient, registry: ResourceRegistry
) -> None:
    """Save a new e-mail address in the profile; Mijn zaken waits for its verification link, then opens."""
    mijn_zaken, adres = env.profile.urls["openinwoner"] + MIJN_ZAKEN, f"{registry.tagged('nieuw')}@example.invalid"
    # Open Inwoner sends the address to Open Klant; cleanup removes it there, before new_inwoner2's cleanup.
    bsn = INWONER2.attributes["bsn"][0]
    registry.add(f"Open Klant addresses of {INWONER2.name}", lambda: forget_inwoner(env, openklant, bsn))
    _save_email(page, env, adres)
    page.goto(mijn_zaken)
    expect(page).to_have_url(re.compile(r"verif"))
    follow_verification_link(page, env, str(received_message(mailpit, registry, timeout=60, to=adres)["HTML"]))
    page.goto(mijn_zaken)
    expect(page).to_have_url(re.compile(MIJN_ZAKEN))


def _save_email(page: Page, env: Environment, adres: str) -> None:
    """Save the address as the logged-in inwoner's first e-mail address on the profile's edit page."""
    page.goto(f"{env.profile.urls['openinwoner']}/mijn-profiel/edit/")
    page.locator('input[name="email_addresses-0-value"]').first.fill(adres)
    page.get_by_role("button", name="Sla wijzigingen op").first.click()
    page.wait_for_url(lambda url: "/mijn-profiel/edit/" not in url)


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
