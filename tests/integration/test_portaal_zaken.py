"""Chain: a zaak in Open Zaak shows in the inwoner's or company's Mijn zaken in Open Inwoner.

Ported from TA interaction 21, 31, 111, 141, 162 and 164, regression 61, 95, 123 and 143. Open Inwoner reaches
Open Zaak through the API group of wiring W4 (no zaken cache), the pages are W5, the logins W1;
upload and questions need the zaaktype configuration (bootstrap openinwoner-zaaktype-config).
"""

from __future__ import annotations

import re

from datetime import date
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from playwright.sync_api import expect

from podiumd_tests import basisregistraties
from podiumd_tests import defects
from podiumd_tests import openinwoner as oi
from podiumd_tests.bootstrap import steps
from podiumd_tests.bootstrap.bpmn import complete_intake
from podiumd_tests.bootstrap.openinwoner import OI_SETTINGS
from podiumd_tests.bootstrap.openinwoner import OPENZAAK_CONFIG
from podiumd_tests.browser import browser_session
from podiumd_tests.json_data import json_lines
from podiumd_tests.json_data import section
from podiumd_tests.mailpit import received_message
from podiumd_tests.responses import expect_status
from podiumd_tests.security import MARKUP
from podiumd_tests.seed import catalogi
from podiumd_tests.seed import openklant as klanten
from podiumd_tests.seed.openzaak import ZAKEN
from podiumd_tests.seed.openzaak import clean_up_new_documents
from podiumd_tests.seed.openzaak import close_zaak
from podiumd_tests.seed.openzaak import link_document
from podiumd_tests.seed.openzaak import make_document
from podiumd_tests.seed.openzaak import make_rol
from podiumd_tests.seed.openzaak import make_status
from podiumd_tests.seed.openzaak import today
from podiumd_tests.seed.openzaak import zaaktype_parts
from podiumd_tests.sources import REGISTRATIE_BEDRIJVEN
from podiumd_tests.wait import is_never
from podiumd_tests.wait import wait_until
from podiumd_tests.workloads import scaled
from podiumd_tests.workloads import workload_ref
from podiumd_tests.zac import send_mail
from podiumd_tests.zac_betrokkenen import make_person_initiator
from podiumd_tests.zac_betrokkenen import wijzig_initiator
from podiumd_tests.zac_documents import zaak_documents

if TYPE_CHECKING:
    from collections.abc import Callable

    import requests

    from playwright.sync_api import Locator
    from playwright.sync_api import Page

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.openzaak import ZaaktypeParts
    from podiumd_tests.seed.registry import ResourceRegistry


pytestmark = [
    pytest.mark.integration,
    pytest.mark.flow("mijn-zaken"),
    pytest.mark.ui,
    pytest.mark.requires("openinwoner", "openzaak", "keycloak"),
]

# The EICAR anti-virus test file: every virus scanner reports it, it is no malware.
EICAR = rb"X5O!P%@AP[4\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
MAIL_TIMEOUT = 60
# Answers that give a document away to no one.
REFUSED = frozenset((HTTPStatus.FORBIDDEN, HTTPStatus.NOT_FOUND))
# An accepted upload reaches the zaak in Open Zaak within this time.
UPLOAD_TIMEOUT = 30
# The Documenten API's maximum length of an informatieobject's titel.
TITEL_MAX_LENGTH = 200
# Mijn zaken's timeout for its list in the test of a stalled list.
LIST_STALL_MS = 3000
# Sets the timeout of every XMLHttpRequest the page sends, after htmx set its own.
SHORTER_XHR_TIMEOUT = """
const send = XMLHttpRequest.prototype.send;
XMLHttpRequest.prototype.send = function (body) { this.timeout = %d; return send.call(this, body); };
"""


@pytest.fixture(scope="module", name="virus_scan")
def fixture_virus_scan(podiumd_env: Environment) -> None:
    """Skips unless Open Inwoner scans uploads with ClamAV."""
    if not oi.is_virus_scan_enabled(podiumd_env):
        pytest.skip(
            "Open Inwoner scans no uploads: set profile setting clamav and run bootstrap step openinwoner-virus-scan"
        )


# Search can be switched off by test_portaal_zoeken; it runs on the same worker.
@pytest.mark.xdist_group("openinwoner-search")
@pytest.mark.tc("OI-091", "OI-096")
@pytest.mark.source("draaiboek OI-091", "The portal can be searched on zaaknummer.")
@pytest.mark.scenario("""
    Given an inwoner with a zaak in Open Zaak is logged in to Open Inwoner
    When the inwoner searches on the zaaknummer
    Then the portal opens that zaak
""")
def test_search_on_a_zaaknummer_opens_the_zaak(
    page: Page,
    podiumd_env: Environment,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    parts: ZaaktypeParts,
    need_bootstrap: Callable[..., None],
) -> None:
    """A logged-in inwoner who searches on the number of one of their zaken lands on that zaak."""
    need_bootstrap(steps.INWONER.name, *oi.MIJN_ZAKEN_WIRING, "openinwoner-cms-pages")
    zaak = oi.portal_zaak(openzaak, registry, parts)
    oi.mijn_zaken_login(page, podiumd_env)
    page.goto(f"{podiumd_env.profile.urls['openinwoner']}/search/?query={zaak['identificatie']}")
    expect(page).to_have_url(re.compile(str(zaak["uuid"])))


# The status filter's values: its Dutch labels.
LOPEND, AFGEROND = "Lopende zaken", "Afgeronde zaken"
# Playwright's descriptors without default_browser_type: the suite runs Chromium.
PHONES = {
    "iPhone 13": {
        "viewport": {"width": 390, "height": 664},
        "device_scale_factor": 3,
        "is_mobile": True,
        "has_touch": True,
        "user_agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 15_0 like Mac OS X) AppleWebKit/605.1.15"
        " (KHTML, like Gecko) Version/26.6 Mobile/15E148 Safari/604.1",
    },
    "Pixel 5": {
        "viewport": {"width": 393, "height": 727},
        "device_scale_factor": 2.75,
        "is_mobile": True,
        "has_touch": True,
        "user_agent": "Mozilla/5.0 (Linux; Android 11; Pixel 5) AppleWebKit/537.36 (KHTML, like Gecko)"
        " Chrome/153.0.8010.12 Mobile Safari/537.36",
    },
}


# A vestiging of the company that logs in without vestigingsnummer; others' zaken have the login's own rol.
OTHER_VESTIGING = {"bedrijf-kvk": basisregistraties.KVK_VOF_NEVENVESTIGING}
# A company's eHerkenning login without vestigingsnummer, as in the PvD RFC.
WITHOUT_VESTIGING = (
    REGISTRATIE_BEDRIJVEN,
    "Logged in with eHerkenning without vestigingsnummer, a company sees its own zaken and its vestigingen's.",
)


@pytest.mark.parametrize("who", ["inwoner", "bedrijf", "bedrijf-kvk"])
@pytest.mark.parametrize(
    "screen",
    [
        pytest.param("desktop", marks=pytest.mark.core),
        *(pytest.param(name, marks=pytest.mark.browser_context_args(**args)) for name, args in PHONES.items()),
    ],
)
@pytest.mark.source(
    "TA interaction/21-portaal-mijn-zaken-ui.spec.ts",
    "A logged-in inwoner sees their own zaak on the portal's Mijn zaken.",
)
@pytest.mark.source(
    "TA regression/95-portaal-filtering.spec.ts",
    "Mijn zaken and its content endpoint load for a DigiD-logged-in inwoner.",
)
@pytest.mark.source(
    "TA regression/61-mobile-mijn-zaken.spec.ts",
    "Mijn zaken renders correctly on mobile viewports (iPhone 13, Pixel 5).",
)
@pytest.mark.source(
    "TA regression/110-portaal-anoniem-en-mobile.spec.ts", "A citizen can use the zaken overview in the mobile view."
)
@pytest.mark.source(
    "TA interaction/10-cross-component-zaak-portaal.spec.ts",
    "A zaak with the inwoner's BSN as initiator is found by the rol filter the portal uses.",
)
@pytest.mark.source(*WITHOUT_VESTIGING)
@pytest.mark.scenario("""
    Given an inwoner or company with a zaak in Open Zaak; of a company without vestigingsnummer, one of a vestiging
    When the inwoner or company logs in to Open Inwoner with DigiD or eHerkenning on a desktop or phone screen
    Then Mijn zaken lists the zaak
    And the page fits the width of the screen
""")
def test_inwoners_zaak_is_in_mijn_zaken(  # fixtures and parameters
    page: Page,
    podiumd_env: Environment,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    parts: ZaaktypeParts,
    need_bootstrap: Callable[..., None],
    screen: str,
    who: str,
) -> None:
    """Mijn zaken lists the zaak and fits the screen (TA int-21, reg-95, 61)."""
    identity = oi.LOGINS[who][0]
    need_bootstrap(identity.name, *oi.MIJN_ZAKEN_WIRING)
    zaak = oi.portal_zaak(openzaak, registry, parts, identity, vestigingsnummer=OTHER_VESTIGING.get(who, ""))
    oi.mijn_zaken_login(page, podiumd_env, who)
    expect_listed(page, zaak)
    overflow = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
    assert overflow <= 0, f"{screen}: page {overflow}px wider than the screen"


@pytest.mark.tc("OI-006", "OI-060")
@pytest.mark.parametrize(
    "who",
    [
        *oi.WHO,
        pytest.param(
            "bedrijf-kvk",
            marks=pytest.mark.xfail(
                strict=True,
                raises=defects.DefectSymptomError,
                reason="[open-inwoner-11] Open Inwoner 2.5.1: an eHerkenning login without vestigingsnummer lists the"
                " company's zaken by nietNatuurlijkPersoon.kvkNummer, but the search of Mijn zaken and the detail"
                " check the rol's innNnpId only (fetch_roles_for_zaak_and_kvk_or_rsin); not yet reported upstream",
            ),
        ),
    ],
)
@pytest.mark.source(
    "TA interaction/141-bedrijf-eherkenning-mijn-zaken.spec.ts",
    "After an eHerkenning login a company sees its zaak in Mijn zaken.",
)
@pytest.mark.source(
    oi.PORTAAL, "Na het inloggen kan de burger alle zaken van de burger inzien: lopende en afgeronde zaken"
)
@pytest.mark.source(
    oi.PORTAAL, "Na het inloggen kan de bedrijf alle zaken van de bedrijf inzien: lopende en afgeronde zaken"
)
@pytest.mark.source(oi.OI_TESTSCRIPT, "B8 Ga in de zakenlijst naar pagina 2 of hoger en herlaad de pagina.")
@pytest.mark.source(*WITHOUT_VESTIGING)
@pytest.mark.scenario("""
    Given an open and a closed zaak in Open Zaak of an inwoner, a company's vestiging or a company; a second page
    And the company's open zaak has a rol for its KvK-nummer only, its closed zaak for one of its vestigingen
    When the inwoner or company logs in with DigiD or eHerkenning, the company without vestigingsnummer
    And searches Mijn zaken for each zaaknummer
    Then Mijn zaken lists both zaken
    When the inwoner or company goes to the second page of Mijn zaken and reloads it
    Then Mijn zaken still shows the second page
""")
def test_open_and_closed_zaken_are_in_mijn_zaken(  # fixtures and a parameter
    page: Page,
    podiumd_env: Environment,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    parts: ZaaktypeParts,
    need_bootstrap: Callable[..., None],
    who: str,
) -> None:
    """Mijn zaken lists open and closed zaken; a reload keeps its second page (TA int-141)."""
    identity = oi.LOGINS[who][0]
    need_bootstrap(identity.name, *oi.MIJN_ZAKEN_WIRING)
    lopend = oi.portal_zaak(openzaak, registry, parts, identity)
    closed = oi.portal_zaak(openzaak, registry, parts, identity, vestigingsnummer=OTHER_VESTIGING.get(who, ""))
    afgerond = close_zaak(openzaak, closed, parts)
    # Mijn zaken lists the newest startdatum first: these zaken start a day earlier, so the zaken that tests on
    # other workers create for the same identity stay on the first page.
    earlier = (date.fromisoformat(today()) - timedelta(days=1)).isoformat()
    for _ in range(oi.PAGE_SIZE - 1):
        oi.portal_zaak(openzaak, registry, parts, identity, startdatum=earlier)
    oi.mijn_zaken_login(page, podiumd_env, who)
    portal = browser_session(page, podiumd_env)
    missing = [
        str(zaak["identificatie"]) for zaak in (lopend, afgerond) if not oi.mijn_zaken_link(portal, podiumd_env, zaak)
    ]
    with defects.symptom():
        assert missing == [], "Mijn zaken does not list these zaken"
    page.locator("a.pagination__link", has_text=re.compile(r"^\s*2\s*$")).first.click(timeout=oi.LIST_TIMEOUT_MS)
    expect(page).to_have_url(re.compile(r"[?&]page=2\b"))
    page.reload()
    expect(page.locator(".pagination__item--active")).to_contain_text("2", timeout=oi.LIST_TIMEOUT_MS)


@pytest.fixture(name="status_filter")
def fixture_status_filter(
    podiumd_env: Environment, registry: ResourceRegistry, need_bootstrap: Callable[..., None]
) -> None:
    """Mijn zaken's status filter switched on."""
    # Checked before the switch: afterwards the step's status is missing until the cleanup.
    need_bootstrap(OI_SETTINGS.name)
    old = oi.set_config_fields(podiumd_env, OPENZAAK_CONFIG, zaken_filter_enabled=True)
    registry.add("Open Inwoner's OpenZaakConfig", lambda: oi.set_config_fields(podiumd_env, OPENZAAK_CONFIG, **old))


# Switches the status filter on for every inwoner and company.
@pytest.mark.destructive
@pytest.mark.parametrize(
    "who",
    [
        pytest.param("inwoner", marks=pytest.mark.tc("OI-017", "OI-018")),
        pytest.param("bedrijf", marks=pytest.mark.tc("OI-071", "OI-072")),
    ],
)
@pytest.mark.parametrize(
    "screen", ["desktop", pytest.param("Pixel 5", marks=pytest.mark.browser_context_args(**PHONES["Pixel 5"]))]
)
@pytest.mark.source(oi.PORTAAL, "Een burger kan met een PC filteren in zijn zakenoverzicht.")
@pytest.mark.source(oi.PORTAAL, "Een bedrijf kan met een PC filteren in zijn zakenoverzicht.")
@pytest.mark.source(oi.PORTAAL, "Een burger kan in mobiele weergave filteren in zijn zakenoverzicht.")
@pytest.mark.source(oi.PORTAAL, "Een bedrijf kan in mobiele weergave filteren in zijn zakenoverzicht.")
@pytest.mark.scenario("""
    Given Open Inwoner's status filter switched on
    And an open and a closed zaak in Open Zaak of an inwoner or company
    When the inwoner or company logs in with DigiD or eHerkenning on a desktop or phone screen
    Then Mijn zaken offers the status filter
    And filtering on Lopende zaken lists only the open zaak, on Afgeronde zaken only the closed one
""")
@pytest.mark.usefixtures("status_filter")
def test_mijn_zaken_filters_on_status(  # fixtures and parameters
    page: Page,
    podiumd_env: Environment,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    parts: ZaaktypeParts,
    need_bootstrap: Callable[..., None],
    screen: str,
    who: str,
) -> None:
    """Mijn zaken's status filter lists only open or only closed zaken, on a desktop and a phone screen."""
    identity = oi.LOGINS[who][0]
    need_bootstrap(identity.name, *oi.MIJN_ZAKEN_WIRING)
    lopend = oi.portal_zaak(openzaak, registry, parts, identity)
    afgerond = close_zaak(openzaak, oi.portal_zaak(openzaak, registry, parts, identity), parts)
    oi.mijn_zaken_login(page, podiumd_env, who)
    mijn_zaken = f"{podiumd_env.profile.urls['openinwoner']}{oi.MIJN_ZAKEN}"
    if screen == "desktop":
        expect(page.locator("#selectButton").first).to_be_visible()
        page.goto(f"{mijn_zaken}?status={LOPEND}")
    else:
        oi.filter_on_a_phone(page, LOPEND)
    expect_only_listed(page, lopend, afgerond)
    page.goto(f"{mijn_zaken}?status={AFGEROND}")
    expect_only_listed(page, afgerond, lopend)


@pytest.mark.tc("OI-056", "OI-057")
@pytest.mark.parametrize("who", ["inwoner", "bedrijf"])
@pytest.mark.source(
    "podiumd-tests",
    "A gemachtigde recorded as a rol of the zaak sees it; DigiD Machtigen itself (OI-016, OI-070) is out of scope.",
)
@pytest.mark.scenario("""
    Given a zaak in Open Zaak of another inwoner
    And the inwoner or company is its gemachtigde
    When the gemachtigde logs in to Open Inwoner with DigiD or eHerkenning
    Then Mijn zaken lists the zaak
""")
def test_gemachtigde_sees_the_zaak_in_mijn_zaken(
    page: Page,
    podiumd_env: Environment,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    parts: ZaaktypeParts,
    need_bootstrap: Callable[..., None],
    who: str,
) -> None:
    """Mijn zaken lists a zaak where the logged-in identity is belanghebbende, gemachtigde of the initiator.

    Open Inwoner 2.5.0 has no DigiD Machtigen login; it lists every zaak with a rol of the logged-in identity.
    Open Zaak allows one initiator per zaak.
    """
    need_bootstrap(oi.LOGINS[who][0].name, *oi.MIJN_ZAKEN_WIRING)
    zaak = oi.portal_zaak(openzaak, registry, parts, oi.LOGINS[who][0], "belanghebbende", "gemachtigde")
    initiator = parts.roltypen["initiator"]
    make_rol(openzaak, registry, zaak, initiator, "natuurlijk_persoon", "machtiginggever", inpBsn=klanten.random_bsn())
    oi.mijn_zaken_login(page, podiumd_env, who)
    expect_listed(page, zaak)


@pytest.mark.tc("OI-014", "OI-068")
@pytest.mark.parametrize("who", oi.WHO)
@pytest.mark.source(
    "draaiboek OI-014, OI-068",
    "Every zaak shown in the portal has the correct status, exactly matching its status in ZAC.",
)
@pytest.mark.scenario("""
    Given a zaak in Open Zaak of an inwoner or company that got a second status
    When the inwoner or company opens the zaak in Mijn zaken
    Then the zaak shows its current status
""")
def test_zaak_shows_its_current_status(
    page: Page,
    podiumd_env: Environment,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    parts: ZaaktypeParts,
    need_bootstrap: Callable[..., None],
    who: str,
) -> None:
    """The zaak's status page shows the status Open Zaak (and so ZAC) has now, not an earlier one."""
    need_bootstrap(oi.LOGINS[who][0].name, *oi.MIJN_ZAKEN_WIRING)
    zaak = oi.portal_zaak(openzaak, registry, parts, oi.LOGINS[who][0])
    current = parts.statustypen[1]
    make_status(openzaak, zaak, str(current["url"]))
    oi.open_zaak_status(page, podiumd_env, zaak, who)
    # The status page loads the zaak's data after the page itself, like the list. The timeline names every
    # statustype; only the current one has class status--current.
    current_item = page.locator(".status-list__list-item.status--current")
    expect(current_item).to_contain_text(str(current["omschrijving"]), timeout=oi.LIST_TIMEOUT_MS)


@pytest.mark.tc("OI-012", "OI-066")
@pytest.mark.parametrize("who", oi.WHO)
@pytest.mark.source(
    oi.PORTAAL,
    "Alle beschikbare documenten van een relevante zaak, uit ZAC zijn zichtbaar in Portaal (Zaken van bedrijf zien)",
)
@pytest.mark.source(
    "TA regression/143-portaal-document-download.spec.ts",
    "An inwoner downloads a document of their own zaak, proving the download works end to end.",
)
@pytest.mark.source(
    "TA interaction/31-document-portaal-ui.spec.ts",
    "Documents of a zaak are visible to the logged-in inwoner on the zaak's detail page.",
)
@pytest.mark.source(
    oi.OI_MANUAL,
    "14.3.1: documents show only with a visible status (definitief and gearchiveerd by default) and up to the"
    " documents' maximum vertrouwelijkheid (openbaar, 14.3.2).",
)
@pytest.mark.scenario("""
    Given a zaak in Open Zaak of an inwoner or company with a definitief openbaar document
    And a document in bewerking, a beperkt openbaar one and a vertrouwelijk one
    When the inwoner or company opens the zaak in Mijn zaken
    Then the zaak shows the definitief document
    And it downloads with its content
    And the zaak shows neither other document, and the portal refuses to download them
    And neither a document of another inwoner's zaak, nor that zaak, gives its content through the download link
""")
def test_zaak_document_can_be_downloaded(  # fixtures and a parameter
    page: Page,
    podiumd_env: Environment,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    parts: ZaaktypeParts,
    need_bootstrap: Callable[..., None],
    who: str,
) -> None:
    """Definitief openbaar documents are on the zaak's status page and download (TA int-31, reg-143)."""
    need_bootstrap(oi.LOGINS[who][0].name, *oi.MIJN_ZAKEN_WIRING)
    zaak = oi.portal_zaak(openzaak, registry, parts, oi.LOGINS[who][0])
    inhoud = registry.tagged("documentinhoud")
    document = make_document(openzaak, registry, parts.informatieobjecttype, inhoud, status="definitief")
    link_document(openzaak, registry, zaak, document)
    hidden = [
        make_document(openzaak, registry, parts.informatieobjecttype, titel=registry.tagged(titel), **fields)
        for titel, fields in (
            ("in-bewerking", {"status": "in_bewerking"}),
            ("beperkt-openbaar", {"status": "definitief", "vertrouwelijkheidaanduiding": "beperkt_openbaar"}),
            ("vertrouwelijk", {"status": "definitief", "vertrouwelijkheidaanduiding": "vertrouwelijk"}),
        )
    ]
    for other in hidden:
        link_document(openzaak, registry, zaak, other)
    oi.open_zaak_status(page, podiumd_env, zaak, who)
    # The status page loads the zaak's documents after the page itself ("Gegevens laden...").
    expect(page.get_by_text(str(document["titel"])).first).to_be_visible(timeout=oi.LIST_TIMEOUT_MS)
    for other in hidden:
        expect(page.get_by_text(str(other["titel"]))).to_have_count(0)
    document_uuid = str(document["url"]).rsplit("/", 1)[-1]
    href = page.locator(f'a[href*="{document_uuid}"]').first.get_attribute("href")  # noqa: B907  # CSS selector
    assert href, "no download link for the document"
    portal = browser_session(page, podiumd_env)
    download_url = re.sub(r"^/", f"{podiumd_env.profile.urls['openinwoner']}/", href)
    assert inhoud in portal.get(download_url).text
    for other in hidden:
        refused = portal.get(download_url.replace(document_uuid, str(other["url"]).rsplit("/", 1)[-1]))
        assert refused.status_code == HTTPStatus.FORBIDDEN, f"{other['titel']}: {refused.status_code}"
    _foreign_document_is_refused(openzaak, registry, parts, portal, (download_url, zaak, document_uuid))


def _foreign_document_is_refused(
    openzaak: ApiClient,
    registry: ResourceRegistry,
    parts: ZaaktypeParts,
    portal: requests.Session,
    own: tuple[str, JsonObject, str],
) -> None:
    """A definitief openbaar document of another inwoner's zaak downloads neither via the own zaak nor via its own.

    own: the download URL of the own zaak's document, that zaak and that document's uuid.
    """
    download_url, zaak, document_uuid = own
    other_zaak = oi.portal_zaak(openzaak, registry, parts, steps.INWONER2)
    inhoud = registry.tagged("vreemd")
    foreign = make_document(openzaak, registry, parts.informatieobjecttype, inhoud, status="definitief")
    link_document(openzaak, registry, other_zaak, foreign)
    via_own = download_url.replace(document_uuid, str(foreign["url"]).rsplit("/", 1)[-1])
    for url in (via_own, via_own.replace(str(zaak["uuid"]), str(other_zaak["uuid"]))):
        response = portal.get(url)
        assert response.status_code in REFUSED, f"{url}: {response.status_code}"
        assert inhoud not in response.text, url


@pytest.mark.tc("OI-009", "OI-063")
@pytest.mark.core
@pytest.mark.parametrize("who", oi.WHO)
@pytest.mark.source(
    "TA interaction/162-portaal-document-upload-e2e.spec.ts",
    "An inwoner uploads a file in the portal and the document appears on the zaak in Open Zaak.",
)
@pytest.mark.source(
    "TA interaction/111-portaal-documenten-uploaden.spec.ts",
    "Documents can be uploaded from the portal's zaak detail page.",
)
@pytest.mark.source(
    oi.PORTAAL,
    "Documenten zijn te uploaden vanuit Portaal: De documenten van een zaak in ZAC komen in ZAC in de juiste zaak"
    " terecht (Zaken van bedrijf zien)",
)
@pytest.mark.source(oi.OI_TESTSCRIPT, "B4 Open de keuzelijst bij het uploaden van een document.")
@pytest.mark.source(oi.OI_MANUAL, "14.10.1: a zaak with an einddatum offers no document upload.")
@pytest.mark.scenario("""
    Given a zaak in Open Zaak of an inwoner or company, whose zaaktype takes uploads of two document types
    When the inwoner or company opens the zaak in Mijn zaken
    Then the upload offers the two document types, each by its omschrijving only
    When the inwoner or company uploads a file on the zaak
    Then the file is a document of the zaak in Open Zaak
    When the zaak is closed
    Then the zaak in Mijn zaken offers no upload
""")
def test_uploaded_document_reaches_the_zaak(  # fixtures and a parameter
    page: Page,
    podiumd_env: Environment,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    parts: ZaaktypeParts,
    selectielijst_zaaktype: JsonObject,
    need_bootstrap: Callable[..., None],
    who: str,
) -> None:
    """The upload names each document type by its omschrijving; an uploaded file becomes a document of the zaak.

    TA int-111, int-162. Open Inwoner offers the choice of document type only for more than one, and no upload once
    the zaak has an einddatum.
    """
    identity = oi.LOGINS[who][0]
    need_bootstrap(identity.name, *oi.MIJN_ZAKEN_WIRING, "openinwoner-zaaktype-config")
    catalogus = str(selectielijst_zaaktype["catalogus"])
    tweede = catalogi.publish(openzaak, catalogi.make_concept_iot(podiumd_env, openzaak, registry, catalogus))
    types = catalogi.ZaaktypeTypes(informatieobjecttypen=(parts.informatieobjecttype, str(tweede["url"])))
    zaaktype = catalogi.make_published_zaaktype(podiumd_env, openzaak, registry, selectielijst_zaaktype, types)
    oi.configure_zaaktype(podiumd_env, registry, str(zaaktype["identificatie"]))
    oi.configure_informatieobjecttype(
        podiumd_env, registry, str(zaaktype["identificatie"]), str(tweede["omschrijving"])
    )
    own = zaaktype_parts(openzaak, zaaktype)
    zaak = oi.portal_zaak(openzaak, registry, own, identity)
    clean_up_new_documents(openzaak, registry, zaak)
    bestand = f"{registry.tagged('upload')}.txt"
    oi.open_zaak_status(page, podiumd_env, zaak, who)
    soorten = page.locator('#document-upload select[name="type"] option')
    expect(soorten).to_have_count(2, timeout=oi.LIST_TIMEOUT_MS)
    omschrijvingen = {str(openzaak.get(url)["omschrijving"]) for url in types.informatieobjecttypen}
    assert {text.strip() for text in soorten.all_inner_texts()} == omschrijvingen
    oi.upload_document(page, bestand, bestand.encode())
    found = wait_until(
        lambda: documents_of(openzaak, zaak), timeout=UPLOAD_TIMEOUT, description=f"document {bestand} on the zaak"
    )
    assert bestand in found
    _expect_no_upload_once_closed(page, openzaak, zaak, own, bestand)


def _expect_no_upload_once_closed(
    page: Page, openzaak: ApiClient, zaak: JsonObject, parts: ZaaktypeParts, bestand: str
) -> None:
    """Close the zaak; its status page, reloaded, lists the uploaded file and offers no upload."""
    close_zaak(openzaak, zaak, parts)
    page.reload()
    # The page loads the zaak's documents after the page itself; it names a document by its titel, the file's stem.
    expect(page.get_by_text(bestand.removesuffix(".txt")).first).to_be_visible(timeout=oi.LIST_TIMEOUT_MS)
    expect(page.locator("#document-upload")).to_have_count(0)


@pytest.mark.requires("cluster")
@pytest.mark.tc("OI-010", "OI-064")
@pytest.mark.parametrize("who", oi.WHO)
@pytest.mark.source(
    "TA regression/123-portaal-clamav-eicar-rejectie.spec.ts",
    "The portal refuses harmful uploads through ClamAV's virus scan.",
)
@pytest.mark.usefixtures("virus_scan")
@pytest.mark.scenario("""
    Given Open Inwoner scans uploads for viruses
    And a zaak in Open Zaak of an inwoner or company
    When the inwoner or company uploads a test virus file on the zaak in Mijn zaken
    Then the zaak gets no document
""")
def test_infected_upload_is_refused(
    page: Page,
    podiumd_env: Environment,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    parts: ZaaktypeParts,
    need_bootstrap: Callable[..., None],
    who: str,
) -> None:
    """With ClamAV on, an upload of the EICAR test file does not reach the zaak (TA reg-123)."""
    need_bootstrap(oi.LOGINS[who][0].name, *oi.MIJN_ZAKEN_WIRING, "openinwoner-zaaktype-config")
    zaak = oi.portal_zaak(openzaak, registry, parts, oi.LOGINS[who][0])
    clean_up_new_documents(openzaak, registry, zaak)
    oi.open_zaak_status(page, podiumd_env, zaak, who)
    oi.upload_document(page, f"{registry.tagged('eicar')}.txt", EICAR)
    assert is_never(lambda: documents_of(openzaak, zaak), timeout=UPLOAD_TIMEOUT, description="a document on the zaak")


@pytest.mark.requires("cluster")
@pytest.mark.destructive
@pytest.mark.source(
    "podiumd-tests",
    "Open Inwoner refuses an upload it cannot scan; no source test stops ClamAV.",
)
@pytest.mark.usefixtures("virus_scan")
@pytest.mark.scenario("""
    Given Open Inwoner scans uploads for viruses
    And ClamAV is stopped
    When the inwoner uploads a clean file on a zaak in Mijn zaken
    Then the zaak gets no document
""")
def test_upload_is_refused_while_clamav_is_down(  # fixtures
    page: Page,
    podiumd_env: Environment,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    parts: ZaaktypeParts,
    need_bootstrap: Callable[..., None],
) -> None:
    """Without ClamAV, Open Inwoner does not pass an unscanned upload to the zaak."""
    clamav = workload_ref(podiumd_env, "clamav")
    if clamav is None:
        pytest.skip(f"no ClamAV workload on {podiumd_env.profile.name}")
    need_bootstrap(steps.INWONER.name, *oi.MIJN_ZAKEN_WIRING, "openinwoner-zaaktype-config")
    zaak = oi.portal_zaak(openzaak, registry, parts)
    clean_up_new_documents(openzaak, registry, zaak)
    with scaled(podiumd_env.kube, clamav, 0):
        oi.open_zaak_status(page, podiumd_env, zaak)
        oi.upload_document(page, f"{registry.tagged('ongescand')}.txt", b"geen virus")
    assert is_never(lambda: documents_of(openzaak, zaak), timeout=UPLOAD_TIMEOUT, description="a document on the zaak")


@pytest.mark.tc("INT-018")
@pytest.mark.source(
    "TA regression/178-blacklist-upload.spec.ts",
    "Uploading a file with a blacklisted extension in the portal is refused with a message.",
)
@pytest.mark.scenario("""
    Given an inwoner's zaak in Open Zaak
    When the inwoner chooses an .html file to upload on the zaak in Mijn zaken
    Then the upload button stays disabled
""")
def test_refused_file_type_cannot_be_uploaded(
    page: Page,
    podiumd_env: Environment,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    parts: ZaaktypeParts,
    need_bootstrap: Callable[..., None],
) -> None:
    """The upload form keeps its button disabled for a file type outside the allowed list (.html; TA reg-178)."""
    need_bootstrap(steps.INWONER.name, *oi.MIJN_ZAKEN_WIRING, "openinwoner-zaaktype-config")
    zaak = oi.portal_zaak(openzaak, registry, parts)
    oi.open_zaak_status(page, podiumd_env, zaak)
    expect(oi.choose_document(page, f"{registry.tagged('pagina')}.html", b"<html></html>")).to_be_disabled()


@pytest.mark.requires("cluster")
@pytest.mark.source(
    oi.OI_TESTSCRIPT,
    "B12 Laat een bestandsupload mislukken door een API-fout van de documentenservice en lees het l",
)
@pytest.mark.scenario("""
    Given an inwoner's zaak in Open Zaak
    When the inwoner uploads a file whose name is longer than the Documenten API takes as titel
    Then the Documenten API refuses the document and the zaak gets none
    And Open Inwoner's log names the file and the Documenten API's error
""")
def test_refused_upload_logs_the_api_error(
    page: Page,
    podiumd_env: Environment,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    parts: ZaaktypeParts,
    need_bootstrap: Callable[..., None],
) -> None:
    """An upload the Documenten API refuses is logged with the file name and the API's HTTP error."""
    need_bootstrap(steps.INWONER.name, *oi.MIJN_ZAKEN_WIRING, "openinwoner-zaaktype-config")
    zaak = oi.portal_zaak(openzaak, registry, parts)
    clean_up_new_documents(openzaak, registry, zaak)
    titel = registry.tagged("titel").ljust(TITEL_MAX_LENGTH + 1, "x")
    oi.open_zaak_status(page, podiumd_env, zaak)
    oi.upload_document(page, f"{titel}.txt", b"te lange titel")
    web = podiumd_env.deployment_for("openinwoner")

    def logged() -> list[JsonObject]:
        log = json_lines(podiumd_env.kube.logs(web, since="5m", container=web))
        return [line for line in log if line.get("filename") == f"{titel}.txt"]

    found = wait_until(logged, timeout=UPLOAD_TIMEOUT, description=f"a log line about upload {titel}.txt")
    assert found[0]["event"] == "Failed to upload document for zaak"
    assert "400 Client Error" in str(found[0].get("exception")), found[0]
    assert documents_of(openzaak, zaak) == []


@pytest.mark.source(oi.OI_TESTSCRIPT, "B2 Laat een verzoek met laadindicator een timeout bereiken.")
@pytest.mark.scenario("""
    Given an inwoner logged in to Open Inwoner
    And Mijn zaken waits a few seconds for its list of zaken
    When the list does not come in time
    Then the loading indicator disappears
    And Mijn zaken shows its error message instead of the list
""")
def test_stalled_zaken_list_ends_with_an_error(
    page: Page, podiumd_env: Environment, need_bootstrap: Callable[..., None]
) -> None:
    """When the Mijn zaken list times out, its spinner hides and the page shows its error message."""
    need_bootstrap(steps.INWONER.name, *oi.MIJN_ZAKEN_WIRING)
    oi.mijn_zaken_login(page, podiumd_env)
    mijn_zaken = podiumd_env.profile.urls["openinwoner"] + oi.MIJN_ZAKEN

    # The page's own 90 s timeout, shortened so the test need not wait that long.
    page.add_init_script(SHORTER_XHR_TIMEOUT % LIST_STALL_MS)
    # Left unanswered: the list request stalls until the timeout.
    page.route(re.compile(re.escape(f"{mijn_zaken}content/")), lambda _route: None)
    page.goto(mijn_zaken)
    error = page.locator("#any-error")
    expect(error).to_have_text(str(error.get_attribute("data-error-message")), timeout=LIST_STALL_MS * 5)
    expect(page.locator("#spinner-container")).to_have_class(re.compile(r"\bloader-container--hide\b"))


def expect_listed(page: Page, zaak: JsonObject) -> None:
    """Mijn zaken lists the zaak; it fetches the list from Open Zaak after the page loads, slower with much data."""
    expect(page.get_by_text(str(zaak["identificatie"])).first).to_be_visible(timeout=oi.LIST_TIMEOUT_MS)


def expect_only_listed(page: Page, zaak: JsonObject, other: JsonObject) -> None:
    """Mijn zaken lists the zaak and not the other."""
    expect_listed(page, zaak)
    expect(page.get_by_text(str(other["identificatie"]))).to_have_count(0)


def documents_of(openzaak: ApiClient, zaak: JsonObject) -> list[str]:
    """The file names of the zaak's documents."""
    links = openzaak.list(f"{ZAKEN}/zaakinformatieobjecten", {"zaak": str(zaak["url"])})
    return [str(openzaak.get(str(link["informatieobject"])).get("bestandsnaam")) for link in links]


@pytest.mark.tc("OI-034", "OI-035", "OI-036", "OI-037", "OI-075", "OI-076", "OI-077", "OI-078")
@pytest.mark.core
@pytest.mark.parametrize("who", oi.WHO)
@pytest.mark.source(
    "TA interaction/164-portaal-vraag-stellen-vanuit-zaak.spec.ts",
    "A question asked from the zaak detail page lands in Open Klant as a contactmoment linked to the zaak.",
)
@pytest.mark.source(
    "external Dimpact-Samenwerking/testscripts 164-portaal-vraag-stellen-vanuit-zaak.spec.ts",
    'Open Inwoner names the zaak in the onderwerp of the question: "Vraag voor zaak: <identificatie>".',
)
@pytest.mark.source(
    oi.PORTAAL,
    "Een burger kan bij de zaak terechtkomen door op het ingeschoten contactverzoek te klikken",
)
@pytest.mark.source(oi.PORTAAL, "Een burger kan het contactverzoek zien in het overzicht van de zaak")
@pytest.mark.source(oi.PORTAAL, "Een bedrijf kan een vraag stellen aan de gemeente naar aanleiding van een zaak")
@pytest.mark.source(oi.PORTAAL, "Een bedrijf kan een vraag stellen naar aanleiding van een zaak")
@pytest.mark.source(
    oi.PORTAAL, "Een bedrijf kan bij de zaak terechtkomen door op het ingeschoten contactverzoek te klikken"
)
@pytest.mark.source(oi.PORTAAL, "Een bedrijf kan het contactverzoek zien in het overzicht van de zaak")
@pytest.mark.source(
    oi.OI_TESTSCRIPT,
    "F4 Open de zaakpagina van een zaak met een reactie die naar de vraag én de zaak verwijst.",
)
@pytest.mark.scenario("""
    Given a zaak in Open Zaak of an inwoner or company
    When the inwoner or company asks a question on the zaak in Mijn zaken
    Then Open Klant has one klantcontact about the zaak
    And its onderwerp names the zaaknummer
    And it holds the question and the zaaknummer
    When the inwoner or company opens the question in Mijn vragen and follows its link to the zaak
    Then the zaak opens
    And the zaak lists the question
    When the gemeente answers with a reaction about both the question and the zaak
    Then the zaak still lists the question once, and not the reaction as a question
""")
def test_question_about_a_zaak_reaches_open_klant(  # fixtures and a parameter
    page: Page,
    podiumd_env: Environment,
    openzaak: ApiClient,
    openklant: ApiClient,
    registry: ResourceRegistry,
    parts: ZaaktypeParts,
    need_bootstrap: Callable[..., None],
    who: str,
) -> None:
    """A question asked on the zaak's status page is a klantcontact named after the zaak, listed on and linked to it.

    TA int-164.
    """
    identity = oi.LOGINS[who][0]
    need_bootstrap(identity.name, *oi.MIJN_ZAKEN_WIRING, "openinwoner-zaaktype-config", "openinwoner-openklant")
    zaak = oi.portal_zaak(openzaak, registry, parts, identity)
    # Markup in the question: Mijn vragen and the zaak must show it as text.
    vraag = f"{registry.tagged('zaakvraag')} {MARKUP}"
    dialogs: list[str] = []
    page.on("dialog", lambda dialog: dialogs.append(dialog.message))
    found = oi.ask_on_zaak(page, podiumd_env, openklant, registry, zaak, vraag, who)
    assert len(found) == 1, f"{len(found)} klantcontacten about zaak {zaak['uuid']}"
    asked = openklant.get(found[0])
    # Open Inwoner names the zaak in the onderwerp and appends "Case number: <identificatie>" to the question.
    assert asked.get("onderwerp") == f"Vraag voor zaak: {zaak['identificatie']}"
    assert str(asked.get("inhoud")).startswith(vraag)
    assert str(zaak["identificatie"]) in str(asked.get("inhoud"))
    questions = _follow_question_to_its_zaak(page, podiumd_env, vraag, zaak)
    expect(questions.filter(has_text=vraag)).to_have_count(1, timeout=oi.LIST_TIMEOUT_MS)
    antwoord = _reply_about_question_and_zaak(podiumd_env, openklant, registry, found[0], zaak)
    page.reload()
    expect(questions.filter(has_text=vraag)).to_have_count(1, timeout=oi.LIST_TIMEOUT_MS)
    expect(questions.filter(has_text=antwoord)).to_have_count(0)
    assert dialogs == [], dialogs


def _follow_question_to_its_zaak(page: Page, podiumd_env: Environment, vraag: str, zaak: JsonObject) -> Locator:
    """Open the question in Mijn vragen and follow its link to the zaak; the questions on the zaak's page."""
    page.goto(podiumd_env.profile.urls["openinwoner"] + oi.MIJN_VRAGEN)
    page.locator(".card", has_text=vraag).locator("a").first.click()
    page.locator("#destination_link").click()
    expect(page).to_have_url(re.compile(str(zaak["uuid"])))
    return page.locator(".contactmomenten .card")


def _reply_about_question_and_zaak(
    podiumd_env: Environment, openklant: ApiClient, registry: ResourceRegistry, question: str, zaak: JsonObject
) -> str:
    """Answer the question with a reaction whose onderwerpobjecten name the question and the zaak; its text."""
    partij = section(klanten.expanded(openklant, question, "hadBetrokkenen")[0], "wasPartij")
    antwoord = registry.tagged("zaakantwoord")
    asked = openklant.get(question)
    reply = klanten.make_reply(openklant, registry, asked, partij, kanaal="email", onderwerp=antwoord, inhoud=antwoord)
    klanten.make_onderwerpobject(openklant, registry, reply, str(zaak["uuid"]))
    oi.forget_questions(podiumd_env, str(partij["uuid"]))
    return antwoord


@pytest.mark.tc("OI-007", "OI-061", "ZAC-066")
@pytest.mark.requires("zac", "pabc")
@pytest.mark.parametrize("who", ["bedrijf", "inwoner"])
@pytest.mark.source("draaiboek ZAC-066", "The portal shows zaken from ZAC correctly.")
@pytest.mark.source(
    oi.PORTAAL,
    "Na het inloggen kan de bedrijf alle zaken van de bedrijf inzien: Er worden ZAC zaken èn eSuite zaken getoond",
)
@pytest.mark.scenario("""
    Given a behandelaar starts a zaak of an extern zaaktype in ZAC
    And completes its intake
    And makes the inwoner or the company's vestiging its initiator
    When the inwoner or company logs in to Open Inwoner with DigiD or eHerkenning
    Then Mijn zaken lists the zaak
""")
def test_zaak_started_in_zac_shows_in_mijn_zaken(  # fixtures and a parameter
    page: Page,
    podiumd_env: Environment,
    zac: requests.Session,
    urls: dict[str, str],
    bpmn_zaak: JsonObject,
    zac_group: str,
    need_bootstrap: Callable[..., None],
    who: str,
) -> None:
    """A zaak started in ZAC with the inwoner or vestiging as initiator is listed in its Mijn zaken.

    The BPMN zaaktype is extern, which Open Inwoner requires; the intake gives the zaak a status.
    """
    identity = oi.LOGINS[who][0]
    need_bootstrap(identity.name, *oi.MIJN_ZAKEN_WIRING)
    complete_intake(zac, urls["zac"], bpmn_zaak, (zac_group, steps.ADMIN.username))
    if who == "inwoner":
        make_person_initiator(zac, urls["zac"], bpmn_zaak, basisregistraties.EREBOS)
    else:
        vestiging = {"type": "VN", "kvkNummer": steps.BEDRIJF.attributes["kvk"][0]}
        vestiging["vestigingsnummer"] = steps.BEDRIJF.attributes["vestigingsnummer"][0]
        expect_status(wijzig_initiator(zac, urls["zac"], bpmn_zaak, vestiging, None), HTTPStatus.OK)
    oi.mijn_zaken_login(page, podiumd_env, who)
    expect_listed(page, bpmn_zaak)


@pytest.mark.requires("zac", "pabc", "mailpit")
@pytest.mark.source(
    "podiumd-tests",
    "ZAC team's regression scenarios before PodiumD 4.10 (docs/research/zac-scenario-gaps.md, documenten-mail):"
    " the stored mail PDF of E-mail versturen has the chosen vertrouwelijkheidaanduiding, openbaar ones show in"
    " the portal.",
)
@pytest.mark.scenario("""
    Given a zaak in ZAC of an extern zaaktype with the inwoner as initiator
    When the behandelaar sends two mails from the zaak and keeps them, one openbaar and one vertrouwelijk
    And the inwoner opens the zaak in Mijn zaken
    Then the zaak shows the openbaar mail
    And not the vertrouwelijk mail
""")
def test_only_openbaar_zac_mail_shows_in_the_portal(  # the zaak, its mails and the portal
    page: Page,
    podiumd_env: Environment,
    zac: requests.Session,
    urls: dict[str, str],
    bpmn_zaak: JsonObject,
    zac_group: str,
    zac_mail: Callable[..., JsonObject],
    mailpit: ApiClient,
    registry: ResourceRegistry,
    need_bootstrap: Callable[..., None],
) -> None:
    """Open Inwoner shows a zaak's documents up to its document_max_confidentiality, openbaar by default.

    The intake gives the BPMN zaak the status that Open Inwoner needs to list it.
    """
    need_bootstrap(steps.INWONER.name, *oi.MIJN_ZAKEN_WIRING)
    complete_intake(zac, urls["zac"], bpmn_zaak, (zac_group, steps.ADMIN.username))
    make_person_initiator(zac, urls["zac"], bpmn_zaak, basisregistraties.EREBOS)
    subjects = {}
    for vertrouwelijkheid in ("OPENBAAR", "VERTROUWELIJK"):
        body = zac_mail(
            bpmn_zaak,
            onderwerp=f"{vertrouwelijkheid} {{ZAAK_NUMMER}}",
            createDocumentFromMail=True,
            vertrouwelijkheidaanduiding=vertrouwelijkheid,
        )
        expect_status(send_mail(zac, urls["zac"], bpmn_zaak, body), HTTPStatus.OK, HTTPStatus.NO_CONTENT)
        message = received_message(mailpit, registry, timeout=MAIL_TIMEOUT, to=str(body["ontvanger"]))
        subjects[vertrouwelijkheid] = str(message.get("Subject"))
    kept = {document.get("titel") for document in zaak_documents(zac, urls["zac"], bpmn_zaak)}
    assert set(subjects.values()) <= kept, kept
    oi.open_zaak_status(page, podiumd_env, bpmn_zaak)
    expect(page.get_by_text(subjects["OPENBAAR"]).first).to_be_visible(timeout=oi.LIST_TIMEOUT_MS)
    expect(page.get_by_text(subjects["VERTROUWELIJK"])).to_have_count(0)
