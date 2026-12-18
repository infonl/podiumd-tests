"""KISS as the klantcontactmedewerker: a session with the KCC role, and klantcontacten through KISS.

Ported from TA smoke 06 and 113, and regression 12 and 100.
"""

from __future__ import annotations

from datetime import UTC
from datetime import datetime
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from playwright.sync_api import expect

from podiumd_tests.auth.keycloak_admin import user_email
from podiumd_tests.bootstrap.kiss import KANALEN
from podiumd_tests.bootstrap.kiss import KANALEN_BEHEER
from podiumd_tests.bootstrap.steps import KCC
from podiumd_tests.bootstrap.steps import KISS_KENNISBANK
from podiumd_tests.json_data import entries
from podiumd_tests.json_data import section
from podiumd_tests.kcc import KENNIS_URL
from podiumd_tests.kcc import KISS_KLANTINTERACTIES
from podiumd_tests.kcc import kcc_login
from podiumd_tests.kcc import kiss_betrokkene
from podiumd_tests.kcc import kiss_contactmomentdetails
from podiumd_tests.kcc import kiss_contactmomenten
from podiumd_tests.kcc import kiss_klant
from podiumd_tests.kcc import kiss_klantcontact
from podiumd_tests.kcc import kiss_partijen
from podiumd_tests.kcc import kiss_rapportage
from podiumd_tests.kcc import kiss_search_hits
from podiumd_tests.kcc import post_kiss_klantcontact
from podiumd_tests.responses import expect_status
from podiumd_tests.responses import get_entries
from podiumd_tests.seed.openklant import clean_up_klantcontacten
from podiumd_tests.seed.openklant import klantcontact_body
from podiumd_tests.seed.openklant import klantcontacten_about
from podiumd_tests.sources import regressietestscript

if TYPE_CHECKING:
    from collections.abc import Callable

    import requests

    from playwright.sync_api import Page

    from podiumd_tests.bootstrap.keycloak import KeycloakUser
    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.credentials import SecretResolver
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [pytest.mark.component, pytest.mark.ui, pytest.mark.core, pytest.mark.requires("kiss", "keycloak")]

# KISS names the medewerker by the token's email claim, else by preferred_username, which kiss-4 makes it use.
KCC_IDS = (user_email(KCC.username), KCC.username)


def _is_the_kcc_medewerker(actor: JsonObject) -> bool:
    return section(actor, "actoridentificator").get("objectId") in KCC_IDS


@pytest.fixture(name="kiss")
def fixture_kiss(page: Page, podiumd_env: Environment, need_bootstrap: Callable[..., None]) -> requests.Session:
    """KISS in the KCC test user's session."""
    need_bootstrap(KCC.name)
    return kcc_login(page, podiumd_env, "kiss")


@pytest.mark.tc("KI-003")
@pytest.mark.source(
    "TA smoke/113-kiss-kcc-login-flow.spec.ts",
    "Checks the KCC employee's login on KISS and that the BFF routes answer after it.",
)
@pytest.mark.scenario("""
    Given the KCC medewerker is logged in to KISS
    When KISS is asked who is logged in
    Then KISS knows the user as logged in and as klantcontactmedewerker
""")
def test_kcc_user_is_a_klantcontactmedewerker(kiss: requests.Session, urls: dict[str, str]) -> None:
    """KISS knows the logged-in user as a klantcontactmedewerker (TA smoke 113)."""
    me = expect_status(kiss.get(f"{urls['kiss']}/api/me"), HTTPStatus.OK).json()
    assert me["isLoggedIn"]
    assert me["isKcm"]


@pytest.mark.tc("KI-005")
@pytest.mark.source(regressietestscript("Contact"), "Iemand met de rol Kennisbank kan succesvol inloggen.")
@pytest.mark.scenario("""
    Given a medewerker with only the KISS role Kennisbank
    When the medewerker logs in to KISS
    Then KISS knows the medewerker as logged in, not as klantcontactmedewerker
    And the medewerker can search the sources
    And KISS refuses the medewerker klantcontacten and the beheer of kanalen
""")
def test_kennisbank_user_may_only_search(
    kiss_session: Callable[[KeycloakUser], requests.Session], urls: dict[str, str]
) -> None:
    """A Kennisbank-only user is no klantcontactmedewerker: KISS allows the search, refuses klantcontact and beheer."""
    kiss, api = kiss_session(KISS_KENNISBANK), f"{urls['kiss']}/api"
    me = expect_status(kiss.get(f"{api}/me"), HTTPStatus.OK).json()
    assert (me["isLoggedIn"], me["isKcm"]) == (True, False)
    kiss_search_hits(kiss, urls["kiss"], "podiumd")
    refused = {
        path: kiss.get(f"{urls['kiss']}{path}").status_code
        for path in (f"{KISS_KLANTINTERACTIES}/klantcontacten", KANALEN_BEHEER)
    }
    assert set(refused.values()) <= {HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN}, refused


@pytest.mark.tc("KI-001")
@pytest.mark.source(
    "TA smoke/06-kiss-bff-healthz.spec.ts",
    "KISS smoke test: the BFF answers and the homepage renders; a precondition for every KISS case.",
)
@pytest.mark.source(
    "TA regression/100-kiss-frontend-basis.spec.ts",
    "Checks KISS's frontend and the BFF routes a KCC employee meets, such as /api/me, without a login.",
)
@pytest.mark.source(
    "external Dimpact-Samenwerking/testscripts 113-kiss-kcc-login-flow.spec.ts",
    "KISS's search pages open only during a contactmoment; opened directly, KISS sends the medewerker back to /.",
)
@pytest.mark.scenario("""
    Given the KCC medewerker is logged in to KISS
    When the medewerker opens KISS's home page
    Then the page shows the Zoeken button and the Uitloggen link
    When the medewerker starts a new contactmoment
    Then KISS's menu opens the pages Personen, Bedrijven, Zaken and Contactverzoeken
""")
@pytest.mark.usefixtures("kiss")  # logs the page in
def test_kiss_renders_for_the_kcc_user(page: Page, urls: dict[str, str]) -> None:
    """KISS renders its search and navigation, and during a contactmoment each search page of its menu."""
    page.goto(f"{urls['kiss']}/")
    expect(page.get_by_role("banner").get_by_role("button", name="Zoeken")).to_be_visible()
    expect(page.get_by_role("link", name="Uitloggen")).to_be_visible()
    page.get_by_role("button", name="Nieuw contactmoment").click()
    menu = page.get_by_role("banner").get_by_role("navigation")
    # A new contactmoment opens Personen, whose link then takes no click.
    for name in ("Personen", "Bedrijven", "Zaken", "Contactverzoeken"):
        if name != "Personen":
            menu.get_by_role("link", name=name, exact=True).click()
        expect(page).to_have_url(f"{urls['kiss']}/{name.lower()}")
        expect(page.get_by_role("main").get_by_role("heading", name=name, level=1)).to_be_visible()


@pytest.mark.xfail(
    strict=True,
    reason="[kiss-4] KISS 3.2.0 (.NET 8) reads the claim email, which the token handler renames to ClaimTypes.Email, "
    "so it uses preferred_username as the medewerker's e-mail address; not yet reported upstream",
)
@pytest.mark.source(
    "podiumd-tests",
    "KISS names the medewerker by e-mail address on the actor of each contactmoment and in its own details.",
)
@pytest.mark.scenario("""
    Given the KCC medewerker, whose username is not an e-mail address, is logged in to KISS
    When KISS is asked who is logged in
    Then KISS knows the medewerker by their e-mail address
""")
def test_kiss_knows_the_medewerker_by_email(kiss: requests.Session, urls: dict[str, str]) -> None:
    """KISS's /api/me has the e-mail address from the Keycloak token, not the username."""
    me = expect_status(kiss.get(f"{urls['kiss']}/api/me"), HTTPStatus.OK).json()
    assert me["email"] == user_email(KCC.username)


# KISS's frontend cuts the onderwerp (VAC title and specifieke vraag) to this length, ending in "...".
ONDERWERP_MAX = 200


@pytest.mark.source(
    "TA regression/12-kiss-bff-kcc-flow.spec.ts",
    "A KCC employee logs in through Keycloak and registers a klantcontact in Open Klant through KISS's BFF.",
)
@pytest.mark.source(
    "upstream KISS-frontend Kiss.Bff.EndToEndTest VraagScenarios",
    "A long VAC title and specifieke vraag are cut to fit the onderwerp of the saved klantcontact.",
)
@pytest.mark.scenario("""
    Given the KCC medewerker is logged in to KISS
    When the medewerker saves a contactmoment whose onderwerp KISS cut to its maximum length
    Then Open Klant has the contactmoment with that onderwerp in full
""")
def test_onderwerp_of_maximum_length_is_kept_whole(
    kiss: requests.Session, urls: dict[str, str], openklant: ApiClient, registry: ResourceRegistry
) -> None:
    """An onderwerp of ONDERWERP_MAX characters is saved unchanged through postklantcontacten."""
    specifiek = f" ({registry.tagged('vraag')})"
    onderwerp = (
        f"{registry.tagged('vac').ljust(ONDERWERP_MAX, 'x')[: ONDERWERP_MAX - len(specifiek) - 3]}...{specifiek}"
    )
    body = klantcontact_body(registry, onderwerp=onderwerp)
    assert kiss_klantcontact(kiss, urls["kiss"], openklant, registry, body)["onderwerp"] == onderwerp


@pytest.mark.xfail(
    strict=True,
    reason="[kiss-5] KISS 3.2.0 answers 500 when Open Klant refuses a klantcontact (postklantcontacten calls "
    "EnsureSuccessStatusCode); not yet reported upstream",
)
@pytest.mark.source(
    "podiumd-tests",
    "KISS's frontend cuts the onderwerp to Open Klant's maximum; KISS's API must pass on Open Klant's refusal.",
)
@pytest.mark.scenario("""
    Given the KCC medewerker is logged in to KISS
    When the medewerker saves a contactmoment whose onderwerp is one character longer than Open Klant allows
    Then KISS refuses it as a bad request
    And Open Klant has no contactmoment with that onderwerp
""")
def test_onderwerp_above_the_maximum_length_is_refused(
    kiss: requests.Session, urls: dict[str, str], openklant: ApiClient, registry: ResourceRegistry
) -> None:
    """postklantcontacten passes on Open Klant's 400 for an onderwerp of ONDERWERP_MAX + 1 characters."""
    onderwerp = registry.tagged("te-lang").ljust(ONDERWERP_MAX + 1, "x")
    clean_up_klantcontacten(openklant, registry, onderwerp)
    response = post_kiss_klantcontact(kiss, urls["kiss"], klantcontact_body(registry, onderwerp=onderwerp))
    expect_status(response, HTTPStatus.BAD_REQUEST)
    assert klantcontacten_about(openklant, onderwerp) == []


@pytest.mark.source(
    "upstream KISS-frontend Kiss.Bff.EndToEndTest AfhandelingFormScenarios",
    "KISS saves a contactmoment through its own route, which names the logged-in medewerker as actor.",
)
@pytest.mark.scenario("""
    Given the KCC medewerker is logged in to KISS
    When the medewerker saves a contactmoment as KISS's frontend does
    Then Open Klant has the contactmoment with the medewerker as its actor
""")
def test_contactmoment_saved_in_kiss_names_the_medewerker(
    kiss: requests.Session, urls: dict[str, str], openklant: ApiClient, registry: ResourceRegistry
) -> None:
    """POST /api/postklantcontacten links the KCC user's medewerker actor."""
    body = klantcontact_body(registry, onderwerp=registry.tagged("kiss-medewerker"))
    saved = kiss_klantcontact(kiss, urls["kiss"], openklant, registry, body)
    actoren = [openklant.get(str(actor["url"])) for actor in entries(saved.get("hadBetrokkenActoren"))]
    assert [(actor.get("soortActor"), _is_the_kcc_medewerker(actor)) for actor in actoren] == [("medewerker", True)]


@pytest.mark.tc("KI-010", "KI-016", "KI-026", "KI-027")
@pytest.mark.parametrize("soort", ["persoon", "organisatie"])
@pytest.mark.source(
    "upstream KISS-frontend Kiss.Bff.EndToEndTest ContactMomentCreation",
    "A contactmoment for a person (BSN) or a vestiging shows on that klant's Contactmomenten tab.",
)
@pytest.mark.scenario("""
    Given a person with a BSN or a company's vestiging, new to Open Klant
    When the KCC medewerker saves a contactmoment for that klant in KISS
    Then KISS finds the klant by the BSN, or by the vestigingsnummer and KvK-nummer
    And KISS lists the contactmoment on the klant's Contactmomenten tab
""")
def test_contactmoment_for_a_klant_is_listed_for_that_klant(  # fixtures
    kiss: requests.Session,
    urls: dict[str, str],
    openklant: ApiClient,
    registry: ResourceRegistry,
    soort: str,
) -> None:
    """A klant created as KISS does is found by its numbers; its betrokkenen lead to the contactmoment."""
    partij, nummers = kiss_klant(kiss, urls["kiss"], openklant, registry, soort)
    assert [found.get("url") for found in kiss_partijen(kiss, urls["kiss"], nummers)] == [partij["url"]]
    body = klantcontact_body(registry, onderwerp=registry.tagged(f"kiss-{soort}"))
    saved = kiss_klantcontact(kiss, urls["kiss"], openklant, registry, body)
    kiss_betrokkene(kiss, urls["kiss"], saved, partij)
    assert kiss_contactmomenten(kiss, urls["kiss"], partij) == [saved["uuid"]]


@pytest.mark.source(
    "upstream KISS-frontend Kiss.Bff.EndToEndTest AfhandelingFormScenarios",
    "KISS keeps a contactmoment's gespreksresultaat, afdeling and vraag in its own database.",
)
@pytest.mark.scenario("""
    Given a contactmoment the KCC medewerker saved in KISS
    When KISS stores its gespreksresultaat, afdeling and vraag
    Then KISS gives them back for that contactmoment, with the medewerker who registered it
""")
def test_kiss_keeps_the_contactmoment_details(
    kiss: requests.Session, urls: dict[str, str], openklant: ApiClient, registry: ResourceRegistry
) -> None:
    """PUT /api/contactmomentdetails is read back by GET; KISS adds the medewerker."""
    saved = kiss_klantcontact(kiss, urls["kiss"], openklant, registry, klantcontact_body(registry))
    fields = {
        "gespreksresultaat": "Afgehandeld",
        "verantwoordelijkeAfdeling": registry.tagged("afdeling"),
        "vraag": "podiumd-tests",
        "specifiekeVraag": registry.tagged("vraag"),
    }
    details = kiss_contactmomentdetails(kiss, urls["kiss"], saved, **fields)
    kept = {key: details.get(key) for key in ("gespreksresultaat", "verantwoordelijkeAfdeling", "specifiekeVraag")}
    assert kept == {key: fields[key] for key in kept}
    assert details.get("emailadresKcm") in KCC_IDS


@pytest.mark.source(
    "upstream KISS-frontend Kiss.Bff.EndToEndTest VraagScenarios",
    "The VACs and kennisartikelen looked at during a vraag are saved as its gerelateerde bronnen.",
)
@pytest.mark.source(
    "PC Koppelingen gemeentelijk landschap, intake en activatie van Contact",
    "A page of a crawled website can be linked to a contactmoment like a VAC or kennisartikel.",
)
@pytest.mark.scenario("""
    Given a contactmoment the KCC medewerker saved in KISS
    And the medewerker looked at a VAC, a kennisartikel and a website page for the vraag
    When KISS stores the contactmoment's details
    Then KISS's managementinformatie reports all three as its bronnen
""")
def test_kiss_reports_the_bronnen_of_a_contactmoment(
    kiss: requests.Session,
    http: requests.Session,
    urls: dict[str, str],
    openklant: ApiClient,
    registry: ResourceRegistry,
    credentials: SecretResolver,
) -> None:
    """GET /api/contactmomentendetails has the bronnen that PUT /api/contactmomentdetails stored."""
    key = credentials.optional("kiss_managementinformatie_key")
    if key is None:
        pytest.skip(
            "secret kiss_managementinformatie_key missing: add KISS's MANAGEMENTINFORMATIE_API_KEY to the profile"
        )
    start = datetime.now(UTC) - timedelta(minutes=1)
    saved = kiss_klantcontact(kiss, urls["kiss"], openklant, registry, klantcontact_body(registry))
    bronnen = [
        {"soort": "VAC", "titel": registry.tagged("vac"), "url": f"{KENNIS_URL}vac"},
        {"soort": "Kennisbank", "titel": registry.tagged("kennisartikel"), "url": f"{KENNIS_URL}kennis"},
        {"soort": "Website", "titel": registry.tagged("website"), "url": f"{KENNIS_URL}website"},
    ]
    kiss_contactmomentdetails(kiss, urls["kiss"], saved, vraag="podiumd-tests", bronnen=bronnen)
    report = kiss_rapportage(http, urls["kiss"], key, start, datetime.now(UTC) + timedelta(minutes=1))
    assert next(r for r in report if r["id"] == saved["url"])["bronnen"] == bronnen


@pytest.mark.tc("KI-032")
@pytest.mark.parametrize("kanaal", KANALEN)
@pytest.mark.source(
    "draaiboek KI-032",
    "A klantcontact on kanaal Balie, Telefoon or Internet arrives in Open Klant exactly as registered.",
)
@pytest.mark.scenario("""
    Given the KCC medewerker is logged in to KISS
    And KISS offers the kanaal (Balie, Telefoon or Internet)
    When the medewerker registers a klantcontact on that kanaal through KISS
    Then the klantcontact is in Open Klant on exactly that kanaal
""")
def test_klantcontact_keeps_the_kanaal_chosen_in_kiss(  # noqa: FNE008  # the name is the test id
    kiss: requests.Session,
    urls: dict[str, str],
    openklant: ApiClient,
    registry: ResourceRegistry,
    need_bootstrap: Callable[..., None],
    kanaal: str,
) -> None:
    """A klantcontact registered through KISS on a kanaal KISS offers lands in Open Klant on exactly that kanaal."""
    need_bootstrap("kiss-kanalen")
    offered = {str(k["naam"]) for k in get_entries(kiss, f"{urls['kiss']}/api/KanalenContactmomentKeuzelijst")}
    if kanaal not in offered:
        pytest.skip(
            f"KISS offers no kanaal {kanaal}: add it in KISS (Beheer, Kanalen) or set profile setting kiss_kanalen"
        )
    body = klantcontact_body(registry, kanaal=kanaal, onderwerp=registry.tagged(f"kanaal-{kanaal.lower()}"))
    assert kiss_klantcontact(kiss, urls["kiss"], openklant, registry, body)["kanaal"] == kanaal
