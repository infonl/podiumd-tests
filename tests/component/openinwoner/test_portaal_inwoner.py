"""Open Inwoner as a logged-in inwoner: profile, notification settings, Mijn vragen, contact form, headings.

Ported from TA interaction 105 and 108, regression 96, 106, 114, 117, 118, 146, 160, 163 and 165. DigiD is
Keycloak's mock (wiring W1), the pages come from wiring W5.
"""

from __future__ import annotations

import re

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from playwright.sync_api import expect

from podiumd_tests.auth.keycloak_admin import user_email
from podiumd_tests.basisregistraties import brp_persoon
from podiumd_tests.basisregistraties import kvk_basisprofiel
from podiumd_tests.basisregistraties import kvk_vestigingsprofiel
from podiumd_tests.bootstrap.openinwoner import MIJN_VRAGEN
from podiumd_tests.bootstrap.openinwoner import OI_PAGES
from podiumd_tests.bootstrap.openinwoner import OI_SETTINGS
from podiumd_tests.bootstrap.steps import BEDRIJF
from podiumd_tests.bootstrap.steps import INWONER
from podiumd_tests.bootstrap.steps import INWONER2
from podiumd_tests.json_data import section
from podiumd_tests.openinwoner import OI_MANUAL
from podiumd_tests.openinwoner import OI_TESTSCRIPT
from podiumd_tests.openinwoner import PORTAAL
from podiumd_tests.openinwoner import USER_MENU
from podiumd_tests.openinwoner import add_page
from podiumd_tests.openinwoner import kvk_api_root
from podiumd_tests.openinwoner import openklant_settings
from podiumd_tests.openinwoner import portal_login
from podiumd_tests.openinwoner import register_anew
from podiumd_tests.openinwoner import set_account
from podiumd_tests.openinwoner import sidenav_items
from podiumd_tests.responses import expect_status
from podiumd_tests.security import MARKUP
from podiumd_tests.seed.openklant import digitale_adressen_of
from podiumd_tests.seed.openklant import partijen_of
from podiumd_tests.seed.openklant import random_phone_number
from podiumd_tests.seed.openzaak import today
from podiumd_tests.wait import wait_until

if TYPE_CHECKING:
    from collections.abc import Callable

    import requests

    from playwright.sync_api import Locator
    from playwright.sync_api import Page

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [
    pytest.mark.component,
    pytest.mark.ui,
    pytest.mark.requires("openinwoner", "keycloak"),
]

INBOX = {
    "slug": "berichten",
    "title": "Berichten",
    "template": "cms/fullwidth.html",
    "apphook": "InboxApphook",
    "namespace": "inbox",
}


@pytest.fixture(name="portal")
def fixture_portal(page: Page, podiumd_env: Environment, need_bootstrap: Callable[..., None]) -> str:
    """The portal URL, with the page logged in as the inwoner through DigiD."""
    need_bootstrap(INWONER.name, "openinwoner-oidc-mock", "openinwoner-cms-pages")
    portal_login(page, podiumd_env, "digid", INWONER)
    return podiumd_env.profile.urls["openinwoner"]


@pytest.fixture(name="inwoner2")
def fixture_inwoner2(
    page: Page, podiumd_env: Environment, openklant: ApiClient, need_bootstrap: Callable[..., None]
) -> str:
    """The second inwoner's BSN, its account registered anew: the tests of group inwoner2 change it."""
    need_bootstrap(INWONER2.name, "openinwoner-oidc-mock", "openinwoner-cms-pages", "openinwoner-openklant")
    register_anew(page, podiumd_env, openklant, INWONER2)
    return INWONER2.attributes["bsn"][0]


def heading(page: Page) -> str:
    """The page's first heading."""
    return page.locator("h1, h2").first.inner_text().strip()


@pytest.mark.tc("OI-025")
@pytest.mark.core
@pytest.mark.source(
    "TA interaction/105-portaal-profiel-edit.spec.ts",
    "Contact details (e-mail, phone number) can be changed on the profile edit page after a DigiD login.",
)
@pytest.mark.source(PORTAAL, "NAW gegevens uit de BRP kunnen niet gewijzigd worden")
@pytest.mark.scenario("""
    Given an inwoner logged in with DigiD
    When the inwoner opens the edit page of Mijn profiel
    Then the page Bewerk contactgegevens is shown
    And it offers e-mail addresses and phone numbers
    And no field for the name or address, which come from the BRP
""")
def test_profile_can_be_edited(page: Page, portal: str) -> None:
    """The profile edit form offers e-mail addresses and phone numbers, not the name or address (TA int-105)."""
    page.goto(f"{portal}/mijn-profiel/edit/")
    expect(page.get_by_role("heading", name="Bewerk contactgegevens")).to_be_visible()
    expect(page.locator('input[name="email_addresses-TOTAL_FORMS"]').first).to_be_attached()
    expect(page.locator('input[name="phone_addresses-TOTAL_FORMS"]').first).to_be_attached()
    naw = ("first_name", "infix", "last_name", "street", "housenumber", "postcode", "city")
    expect(page.locator(", ".join(f"main [name={field!r}]" for field in naw))).to_have_count(0)


@pytest.mark.tc("OI-019")
@pytest.mark.requires("api-proxy")
@pytest.mark.source(PORTAAL, "in een dropdown kan een burger ook 'mijn profiel' raadplegen")
@pytest.mark.scenario("""
    Given Open Inwoner reads the BRP through the environment's BRP service
    And an inwoner logged in with DigiD
    When the inwoner opens Mijn profiel from the user menu
    Then the profile shows the inwoner's name and address from the BRP
""")
def test_profile_shows_the_brp_data(
    page: Page, portal: str, http: requests.Session, urls: dict[str, str], need_bootstrap: Callable[..., None]
) -> None:
    """Mijn profiel, opened from the user menu, shows the voornamen, geslachtsnaam and address the BRP has."""
    need_bootstrap(OI_SETTINGS.name)
    persoon = brp_persoon(http, urls["api-proxy"], INWONER.attributes["bsn"][0], ["naam", "verblijfplaats"])
    naam, adres = section(persoon, "naam"), section(section(persoon, "verblijfplaats"), "verblijfadres")
    page.goto(f"{portal}/mijn-zaken/")
    open_user_menu(page).get_by_role("link", name="Mijn profiel").click()
    expect(page).to_have_url(re.compile(r"/mijn-profiel/"))
    main = page.locator("main")
    for text in (naam["voornamen"], naam["geslachtsnaam"], f"{adres['officieleStraatnaam']} {adres['huisnummer']}"):
        expect(main).to_contain_text(str(text))
    expect(main).to_contain_text(str(adres["woonplaats"]))


def open_user_menu(page: Page) -> Locator:
    """Open the logged-in user's menu in the header; return it."""
    menu = page.locator(USER_MENU)
    menu.locator("button").first.click()
    return menu


@pytest.mark.source(
    OI_TESTSCRIPT,
    "D7 Open het gebruikersmenu als ingelogde inwoner. Controleer in de CMS-paginaboom of alle onderdelen die inwoners"
    " moeten bereiken als gepubliceerde pagina bestaan, ook 'Mijn vragen'.",
)
@pytest.mark.source(
    OI_TESTSCRIPT, "F6 Voeg in de CMS-pagina-configuratie een `mijn_vragen` redirect-pagina toe en publiceer die."
)
@pytest.mark.source(OI_TESTSCRIPT, "F9 Bekijk als ingelogde inwoner een aantal reguliere pagina's.")
@pytest.mark.scenario("""
    Given an inwoner logged in with DigiD, and Mijn Contactmomenten redirecting to Mijn vragen
    When the inwoner opens the user menu
    Then it offers Mijn profiel, and none of the portal's pages
    And the side navigation of Mijn zaken, Onderwerpen and the contact form lists the portal's pages
    When the inwoner follows Mijn Contactmomenten there
    Then Mijn vragen opens, with Mijn Contactmomenten as the current item
""")
def test_user_menu_and_side_navigation(page: Page, portal: str) -> None:
    """The user menu offers Mijn profiel only; the side navigation lists the pages, Mijn Contactmomenten too."""
    page.goto(f"{portal}/mijn-zaken/")
    menu = open_user_menu(page)
    expect(menu.get_by_role("link", name="Mijn profiel")).to_be_visible()
    pages = [str(wanted["title"]) for wanted in OI_PAGES[1:] if wanted.get("apphook") != "ProfileApphook"]
    for title in pages:
        expect(menu.get_by_role("link", name=title)).to_have_count(0)
    for path in ("/mijn-zaken/", "/onderwerpen/", "/contactformulier/"):
        page.goto(portal + path)
        listed = [str(item["label"]) for item in sidenav_items(page)]
        assert set(pages) <= set(listed), f"{path}: {listed}"
    page.locator("side-navigation").get_by_role("link", name=str(MIJN_VRAGEN["title"])).click()
    expect(page).to_have_url(re.compile(r"/mijn-zaken/contactmomenten/"))
    assert [item["label"] for item in sidenav_items(page) if item["current"]] == [MIJN_VRAGEN["title"]]


@pytest.mark.source(
    "upstream maykinmedia/open-inwoner src/open_inwoner/accounts/tests/test_profile_edit_e2e.py",
    "The profile edit page rejects a malformed e-mail address and a malformed phone number.",
)
@pytest.mark.scenario("""
    Given an inwoner logged in with DigiD
    When the inwoner saves markup, a script and an SQL fragment as e-mail address, and a malformed phone number
    Then the edit page stays open, and shows the typed address only as text
    And it shows an error for the e-mail address and for the phone number
""")
def test_profile_edit_refuses_malformed_contact_details(page: Page, portal: str) -> None:
    """Markup as e-mail address and a malformed phone number are refused with a message each, the markup HTML-encoded."""
    dialogs: list[str] = []
    page.on("dialog", lambda dialog: dialogs.append(dialog.message))
    page.goto(f"{portal}/mijn-profiel/edit/")
    page.locator('input[name="email_addresses-0-value"]').first.fill(MARKUP)
    page.locator('input[name="phone_addresses-0-value"]').first.fill("12ab")
    with page.expect_response(lambda r: r.request.method == "POST" and "/mijn-profiel/edit/" in r.url) as answer:
        page.get_by_role("button", name="Sla wijzigingen op").first.click()
    assert answer.value.status == HTTPStatus.OK, answer.value.status
    assert "<script>alert(1)</script>" not in answer.value.text()
    expect(page).to_have_url(re.compile(r"/mijn-profiel/edit/"))
    # The field's error notifications; the same texts also sit in hidden templates of the page.
    errors = page.locator(".notifications__errors")
    expect(errors.filter(has_text="Voer een geldig e-mailadres in.")).to_be_visible()
    expect(errors.filter(has_text="Ongeldig Nederlands telefoonnummer")).to_be_visible()
    assert dialogs == [], dialogs


@pytest.mark.tc("OI-046", "OI-048")
@pytest.mark.source(
    "TA regression/165-portaal-notif-save.spec.ts",
    "Switching off the zaak notification preference is saved and persists after a reload.",
)
@pytest.mark.source(
    "TA regression/106-portaal-notificatievoorkeur.spec.ts",
    "The notification preferences page offers the zaak notification toggles and a save button.",
)
@pytest.mark.scenario("""
    Given an inwoner logged in with DigiD
    When the inwoner switches the zaak notifications setting and saves
    Then the changed setting is kept after reopening the page
    When the inwoner switches it back and saves
    Then the original setting is kept
""")
def test_notification_setting_is_saved(page: Page, portal: str) -> None:
    """Switching the zaak notifications setting persists, and switching back too (TA reg-106, reg-165)."""
    page.goto(f"{portal}/mijn-profiel/notificaties/")
    setting = page.locator('input[name="cases_notifications"]')
    if not setting.count():
        pytest.skip("Open Inwoner offers no zaak notification setting here (SiteConfiguration)")
    before = setting.is_checked()
    for wanted in (not before, before):
        # The checkbox is styled away; its label toggles it.
        if setting.is_checked() != wanted:
            setting.dispatch_event("click")
        page.get_by_role("button", name="Sla wijzigingen op").first.click()
        page.goto(f"{portal}/mijn-profiel/notificaties/")
        assert page.locator('input[name="cases_notifications"]').is_checked() == wanted


@pytest.mark.source(
    "TA regression/117-portaal-contactmomenten-paginatie.spec.ts",
    "The contactmomenten overview and its pagination (?page=2) are reachable after a DigiD login.",
)
@pytest.mark.source(
    OI_TESTSCRIPT,
    "D4 Open in de beheeromgeving de Service van OpenKlant2Config. Open daarna 'Mijn vragen' en 'Mijn Profiel' als"
    " inwoner.",
)
@pytest.mark.requires("cluster")
@pytest.mark.scenario("""
    Given Open Inwoner reaches Open Klant with an API key in the Authorization header
    And an inwoner logged in with DigiD
    When the inwoner opens Mijn vragen, its second page and Mijn profiel
    Then the pages render in the portal's theme without a server error
""")
def test_mijn_vragen_answers(page: Page, podiumd_env: Environment, portal: str) -> None:
    """Open Klant's service uses api_key auth; Mijn vragen, its second page and Mijn profiel render (TA reg-117)."""
    service = openklant_settings(podiumd_env, "service.auth_type", "service.header_key")
    assert service == {"service.auth_type": "api_key", "service.header_key": "Authorization"}
    for path in ("/mijn-zaken/contactmomenten/", "/mijn-zaken/contactmomenten/?page=2", "/mijn-profiel/"):
        response = page.goto(portal + path)
        assert response is not None
        assert response.status < 500
        expect(page.locator("body.openinwoner-theme, .openinwoner-theme").first).to_be_attached()


@pytest.mark.parametrize(
    ("path", "words"),
    [
        ("/mijn-profiel/", "welkom|mijn profiel|profiel"),
        ("/mijn-profiel/edit/", "profiel|gegevens|aanpassen|wijzig"),
        ("/mijn-profiel/notificaties/", "notificatie|melding|voorkeur"),
        # With test_search_can_be_switched_off, which turns the search off for the whole portal for a while.
        pytest.param("/search/", "zoek", marks=pytest.mark.xdist_group("openinwoner-search")),
        ("/contactformulier/", "contact|vraag"),
        # Dimpact's acceptance has no inbox page: the test adds one.
        pytest.param(INBOX["slug"], "bericht|inbox", id="inbox"),
    ],
)
@pytest.mark.source(OI_TESTSCRIPT, "B5 Open de inbox.")
@pytest.mark.tc("OI-029")
@pytest.mark.source(
    "TA regression/163-portaal-menu-kop-consistency.spec.ts",
    "A menu item's text matches the heading of the page it links to.",
)
@pytest.mark.source(
    "TA regression/96-portaal-profiel-navigatie.spec.ts",
    "The mijn-profiel page is reachable after a DigiD login and shows the inwoner's data.",
)
@pytest.mark.source(
    "TA interaction/108-portaal-vraag-stellen-inwoner.spec.ts",
    "An inwoner can ask the municipality a question on the contact form page titled Contactformulier.",
)
@pytest.mark.scenario("""
    Given an inwoner logged in with DigiD
    When the inwoner opens a page from the menu, or the inbox
    Then the page's heading names what the menu item promises
    And the inbox has its breadcrumb at the top
""")
def test_page_heading_matches_its_menu_item(  # fixtures and parameters
    page: Page, podiumd_env: Environment, registry: ResourceRegistry, portal: str, path: str, words: str
) -> None:
    """Each page's heading names what its menu item promises; the inbox has a breadcrumb on top (TA reg-163, 96)."""
    if path == INBOX["slug"]:
        add_page(podiumd_env, registry, INBOX)
        path = f"/{path}/"
    page.goto(portal + path)
    assert re.search(words, heading(page), re.IGNORECASE), heading(page)
    if path == f"/{INBOX['slug']}/":
        crumbs, title = page.locator("nav.breadcrumbs").bounding_box(), page.locator("h1, h2").first.bounding_box()
        assert crumbs, "the inbox has no breadcrumb"
        assert title
        assert crumbs["y"] < title["y"], (crumbs, title)


@pytest.mark.tc("OI-004")
@pytest.mark.requires("cluster", "openklant")
@pytest.mark.xdist_group("inwoner2")
@pytest.mark.source(
    "TA regression/114-portaal-multi-user-digid.spec.ts",
    "After logging out of DigiD, logging in with another DigiD account gives the second inwoner's own session.",
)
@pytest.mark.source(
    PORTAAL,
    "Uitloggen met DigiD en opnieuw inloggen met andere DigiD in dezelfde browser: geen mix van persoonsgegevens",
)
@pytest.mark.scenario("""
    Given an inwoner logged in with DigiD
    When the inwoner logs out
    And a second inwoner logs in with DigiD in the same browser
    Then the second inwoner sees Mijn profiel with their own e-mail address
    And not the first inwoner's
""")
@pytest.mark.usefixtures("inwoner2")
def test_second_inwoner_sees_own_profile(page: Page, podiumd_env: Environment, portal: str) -> None:
    """After logging out, a second inwoner logs in to their own profile, without the first one's data (TA reg-114)."""
    page.goto(f"{portal}/digid-oidc/logout/")
    page.context.clear_cookies()
    portal_login(page, podiumd_env, "digid", INWONER2, "/mijn-profiel/")
    expect(page).to_have_url(re.compile(r"/mijn-profiel/"))
    main = page.locator("main")
    expect(main).to_contain_text(user_email(INWONER2.username))
    expect(main).not_to_contain_text(user_email(INWONER.username))


@pytest.mark.requires("cluster", "openklant")
@pytest.mark.xdist_group("inwoner2")
@pytest.mark.parametrize(
    "fields",
    [
        pytest.param({"is_active": False}, id="inactive"),
        pytest.param(
            {"deactivated_on": today()},
            id="deactivated",
            marks=pytest.mark.xfail(
                strict=True,
                reason="[open-inwoner-1] Open Inwoner 2.4.3: the admin still offers the deprecated deactivated_on ('Profiel"
                " verwijderen' now deletes the account), but it does not stop a DigiD login (TA reg-160b); not yet"
                " reported upstream",
            ),
        ),
    ],
)
@pytest.mark.source(
    "TA regression/160-portaal-deactivated-on-pseudo-blokkade.spec.ts",
    "Records that deactivated_on set in the admin does not block a DigiD login.",
)
@pytest.mark.source("podiumd-tests", "An account set to is_active=False in the admin cannot log in with DigiD.")
@pytest.mark.scenario("""
    Given an inwoner's account is set to inactive or deactivated in the admin
    When the inwoner logs in with DigiD
    Then the portal asks for a login again
""")
def test_disabled_account_cannot_log_in(
    page: Page,
    podiumd_env: Environment,
    inwoner2: str,
    portal: str,
    registry: ResourceRegistry,
    fields: dict[str, object],
) -> None:
    """An inactive or deactivated account cannot log in with DigiD (TA reg-160)."""
    bsn = inwoner2
    old = set_account(podiumd_env, bsn, **fields)
    registry.add(f"account {bsn}", lambda: set_account(podiumd_env, bsn, **old))
    page.context.clear_cookies()
    portal_login(page, podiumd_env, "digid", INWONER2, "/mijn-profiel/")
    page.goto(f"{portal}/mijn-profiel/")
    assert "/accounts/login/" in page.url


def _save_profile_contact(page: Page, podiumd_env: Environment, adres: str, telefoon: str) -> None:
    """Log the second inwoner in and save this e-mail address and phone number in the profile."""
    page.context.clear_cookies()
    portal_login(page, podiumd_env, "digid", INWONER2, "/mijn-profiel/edit/")
    page.locator('input[name="email_addresses-0-value"]').first.fill(adres)
    page.locator('input[name="phone_addresses-0-value"]').first.fill(telefoon)
    page.get_by_role("button", name="Sla wijzigingen op").first.click()
    page.wait_for_url(lambda url: "/mijn-profiel/edit/" not in url)


@pytest.mark.tc("OI-021", "OI-023")
@pytest.mark.core
@pytest.mark.requires("cluster", "openklant")
# The second inwoner: only this group logs in as inwoner2, one test at a time.
@pytest.mark.xdist_group("inwoner2")
@pytest.mark.source(
    "TA regression/179-portaal-profiel-naar-openklant.spec.ts",
    "An e-mail address changed in the portal profile lands as a DigitaalAdres in Open Klant.",
)
@pytest.mark.source(PORTAAL, "Contactgegevens Telefoonnummer/email zijn te wijzigen: Deze komen door in Open Klant.")
@pytest.mark.source(
    OI_MANUAL, "9.1: at a login Open Inwoner updates the user's klantgegevens from the primary backend, Open Klant."
)
@pytest.mark.scenario("""
    Given an inwoner logged in with DigiD
    When the inwoner saves a new e-mail address and phone number in Mijn profiel
    Then both appear as digitale adressen of the inwoner in Open Klant
    When both are changed in Open Klant and the inwoner logs in again
    Then Mijn profiel shows the e-mail address and phone number of Open Klant
""")
def test_profile_contact_details_reach_open_klant(
    page: Page,
    podiumd_env: Environment,
    openklant: ApiClient,
    registry: ResourceRegistry,
    inwoner2: str,
) -> None:
    """Contact details saved in the profile become digitale adressen of the partij; a login takes changes back (TA reg-179)."""
    adres = f"{registry.tagged('profiel')}@example.invalid"
    telefoon = random_phone_number()
    # Open Klant gets the phone number as Open Inwoner normalises it (+316... becomes 00316...).
    nieuw = {
        "email": f"{registry.tagged('openklant')}@example.invalid",
        "telefoonnummer": f"00{random_phone_number()[1:]}",
    }
    adressen = {adres, nieuw["email"]}
    nummers = {telefoon[-9:], nieuw["telefoonnummer"][-9:]}

    def ours() -> list[JsonObject]:
        stored = [a for partij in partijen_of(openklant, inwoner2) for a in digitale_adressen_of(openklant, partij)]
        return [a for a in stored if a.get("adres") in adressen or str(a.get("adres"))[-9:] in nummers]

    registry.add(f"digitale adressen {adres}, {telefoon}", lambda: [openklant.delete(str(a["url"])) for a in ours()])
    _save_profile_contact(page, podiumd_env, adres, telefoon)
    # Open Inwoner sends the addresses to Open Klant asynchronously.
    wait_until(lambda: len(ours()) == 2, timeout=60, description=f"{adres} and {telefoon} in Open Klant")
    for stored in ours():
        openklant.patch(str(stored["url"]), {"adres": nieuw[str(stored["soortDigitaalAdres"])]})
    page.context.clear_cookies()
    portal_login(page, podiumd_env, "digid", INWONER2, "/mijn-profiel/")
    main = page.locator("main")
    for value in nieuw.values():
        expect(main).to_contain_text(value)
    expect(main).not_to_contain_text(adres)


@pytest.mark.requires("api-proxy", "cluster")
@pytest.mark.tc("OI-056", "OI-057", "OI-083", "OI-084", "OI-085", "OI-086")
@pytest.mark.source(
    "TA regression/118-portaal-vestigingsnaam-bedrijf.spec.ts",
    "The company profile shows the vestiging's name after an eHerkenning login.",
)
@pytest.mark.source(
    "TA regression/146-portaal-uitbreiding.spec.ts",
    "The company profile shows the vestigingsnummer and the trade name from KvK.",
)
@pytest.mark.source(
    "EX tests/smoke/99-portaal-eherkenning-login.spec.ts",
    "After the eHerkenning login the test company's user has its KvK number set.",
)
@pytest.mark.source(PORTAAL, "Bedrijfsprofiel toont Vestigingsnummer (wanneer aanwezig)")
@pytest.mark.scenario("""
    Given a company logged in with eHerkenning
    When the company opens Mijn profiel
    Then the profile shows the KvK number, the vestigingsnummer, the company's name and the vestiging's trade name
""")
def test_company_profile_shows_kvk_names(
    page: Page,
    podiumd_env: Environment,
    portal: str,
    http: requests.Session,
    urls: dict[str, str],
    need_bootstrap: Callable[..., None],
) -> None:
    """The company's profile shows its KvK number, its name and the vestiging's trade name from KvK (TA reg-118, reg-146)."""
    need_bootstrap(BEDRIJF.name)
    if not kvk_api_root(podiumd_env):
        pytest.skip("Open Inwoner has no KvK API (KvKConfig.api_root): set openinwoner.kvk.apiRoot (podiumd 4.10.0+)")
    kvk, vestiging = BEDRIJF.attributes["kvk"][0], BEDRIJF.attributes["vestigingsnummer"][0]
    naam = expect_status(kvk_basisprofiel(http, urls["api-proxy"], kvk), HTTPStatus.OK).json()["naam"]
    profiel = expect_status(kvk_vestigingsprofiel(http, urls["api-proxy"], vestiging), HTTPStatus.OK).json()
    page.context.clear_cookies()
    portal_login(page, podiumd_env, "eherkenning", BEDRIJF, "/mijn-profiel/")
    page.goto(f"{portal}/mijn-profiel/")
    main = page.locator("main")
    for text in (kvk, vestiging, naam, profiel["eersteHandelsnaam"]):
        expect(main).to_contain_text(text)
