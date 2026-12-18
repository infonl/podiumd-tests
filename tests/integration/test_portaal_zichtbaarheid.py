"""Chain: Open Inwoner's settings decide which zaken Mijn zaken lists and what a zaak's page offers.

Open Inwoner reaches Open Zaak through the API group of wiring W4 (no zaken cache).
"""

from __future__ import annotations

from datetime import UTC
from datetime import datetime
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from playwright.sync_api import expect

from podiumd_tests.bootstrap.steps import INWONER
from podiumd_tests.browser import browser_session
from podiumd_tests.openinwoner import LIST_TIMEOUT_MS
from podiumd_tests.openinwoner import LOGINS
from podiumd_tests.openinwoner import MIJN_ZAKEN_WIRING
from podiumd_tests.openinwoner import OI_MANUAL
from podiumd_tests.openinwoner import OI_TESTSCRIPT
from podiumd_tests.openinwoner import PORTAAL
from podiumd_tests.openinwoner import WHO
from podiumd_tests.openinwoner import configure_zaaktype
from podiumd_tests.openinwoner import mijn_zaken_link
from podiumd_tests.openinwoner import mijn_zaken_login
from podiumd_tests.openinwoner import open_zaak_status
from podiumd_tests.openinwoner import portal_zaak
from podiumd_tests.seed.catalogi import ZaaktypeTypes
from podiumd_tests.seed.catalogi import make_published_zaaktype
from podiumd_tests.seed.openzaak import zaaktype_parts

if TYPE_CHECKING:
    from collections.abc import Callable

    from playwright.sync_api import Page

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.openzaak import ZaaktypeParts
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [
    pytest.mark.integration,
    pytest.mark.flow("mijn-zaken"),
    pytest.mark.requires("openinwoner", "openzaak", "keycloak"),
]


@pytest.mark.tc("OI-015", "OI-069")
@pytest.mark.ui
@pytest.mark.parametrize("who", WHO)
@pytest.mark.source(
    OI_MANUAL,
    "14.1.8: Mijn zaken shows a zaak of an extern zaaktype, up to the maximum vertrouwelijkheid and from its"
    " zaaktype's Toon zaken vanaf (14.10.1); 14.3.1, 14.3.2: without Toon zaken die geen status hebben and with the"
    " maximum openbaar, no zaak without status and no beperkt openbare zaak.",
)
@pytest.mark.source(
    PORTAAL,
    "Informatie waar een bedrijf geen recht op heeft om te zien, zijn niet zichtbaar (bijv. interne zaken, zoals"
    " incassotrajecten)",
)
@pytest.mark.source(
    OI_TESTSCRIPT,
    "F7 Stel bij een zaaktypeconfiguratie 'Show cases from date' in. Controleer 'Mijn zaken', zoekresultaten en de"
    " directe link naar een zaak van vóór die datum.",
)
@pytest.mark.scenario("""
    Given Open Inwoner shows zaken with a status, up to openbaar
    And an openbare zaak with a status of an inwoner or company
    And their zaken without status, beperkt openbaar, vertrouwelijk, of an intern zaaktype or before Toon zaken vanaf
    When the inwoner or company searches Mijn zaken for each zaaknummer
    Then Mijn zaken lists the first zaak and none of the others
    And the portal refuses a direct link to each of the others
""")
def test_mijn_zaken_lists_only_zaken_the_inwoner_may_see(  # fixtures and a parameter
    page: Page,
    podiumd_env: Environment,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    parts: ZaaktypeParts,
    selectielijst_zaaktype: JsonObject,
    need_bootstrap: Callable[..., None],
    who: str,
) -> None:
    """Mijn zaken lists an openbare zaak with a status, not one without status, above openbaar, intern or early."""
    identity = LOGINS[who][0]
    need_bootstrap(identity.name, *MIJN_ZAKEN_WIRING)
    types = ZaaktypeTypes(informatieobjecttypen=(parts.informatieobjecttype,))
    intern = make_published_zaaktype(
        podiumd_env, openzaak, registry, selectielijst_zaaktype, types, indicatieInternOfExtern="intern"
    )
    later = make_published_zaaktype(podiumd_env, openzaak, registry, selectielijst_zaaktype, types)
    tomorrow = (datetime.now(tz=UTC).date() + timedelta(days=1)).isoformat()
    configure_zaaktype(podiumd_env, registry, str(later["identificatie"]), zaaktype={"zaken_visible_from": tomorrow})
    hidden = {
        "intern zaaktype": portal_zaak(openzaak, registry, zaaktype_parts(openzaak, intern), identity),
        "without status": portal_zaak(openzaak, registry, parts, identity, first_status=False),
        # Above openbaar, the maximum bootstrap sets.
        "beperkt openbaar": portal_zaak(
            openzaak, registry, parts, identity, vertrouwelijkheidaanduiding="beperkt_openbaar"
        ),
        "vertrouwelijk": portal_zaak(openzaak, registry, parts, identity, vertrouwelijkheidaanduiding="vertrouwelijk"),
        "before Toon zaken vanaf": portal_zaak(openzaak, registry, zaaktype_parts(openzaak, later), identity),
    }
    shown = portal_zaak(openzaak, registry, parts, identity)
    # A browser login: a first eHerkenning login completes a registration form.
    mijn_zaken_login(page, podiumd_env, who)
    portal = browser_session(page, podiumd_env)
    link = mijn_zaken_link(portal, podiumd_env, shown)
    assert link, f"Mijn zaken does not list zaak {shown['identificatie']}"
    assert [reason for reason, zaak in hidden.items() if mijn_zaken_link(portal, podiumd_env, zaak)] == []
    opened = {
        reason: portal.get(link.replace(str(shown["uuid"]), str(zaak["uuid"]))).status_code
        for reason, zaak in hidden.items()
    }
    assert {reason: status for reason, status in opened.items() if status == HTTPStatus.OK} == {}, opened


# The parts of a zaak's status page that the settings switch.
CONTACT_FORM = "#contact-form"
UPLOAD = "#document-upload"
# Uploads through an external system; Open Inwoner's admin refuses it together with uploads of an informatieobjecttype.
EXTERNAL_UPLOAD = {
    "zaaktype": {"document_upload_enabled": True, "external_document_upload_url": "https://upload.example.invalid/"},
    "iot": {"document_upload_enabled": False},
}


@pytest.mark.ui
@pytest.mark.parametrize(
    ("settings", "hidden"),
    [
        pytest.param({"zaaktype": {"contact_form_enabled": False}}, CONTACT_FORM, id="zaaktype"),
        pytest.param({"iot": {"document_upload_enabled": False}}, UPLOAD, id="informatieobjecttype"),
        pytest.param({"statustype": {"document_upload_enabled": False}}, UPLOAD, id="statustype"),
        pytest.param(EXTERNAL_UPLOAD, UPLOAD, id="external-upload"),
    ],
)
@pytest.mark.source(
    OI_MANUAL,
    "14.10.1, 14.10.2: the contact form is switched on per zaaktype, uploads per informatieobjecttype, and a"
    " statustype can switch uploads off for zaken with that status.",
)
@pytest.mark.source(
    OI_MANUAL, "14.10.1: with uploads through a URL the zaak's page offers a button to the external system."
)
@pytest.mark.scenario("""
    Given a zaaktype with its contact form off, its uploads off by informatieobjecttype or status, or an upload URL
    And an inwoner's zaak of it
    When the inwoner opens the zaak in Mijn zaken
    Then the zaak offers no contact form, or no upload form
    And with an upload URL a button to it
    And it still offers the other
""")
def test_zaak_page_offers_only_what_the_zaaktype_switches_on(
    page: Page,
    podiumd_env: Environment,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    parts: ZaaktypeParts,
    selectielijst_zaaktype: JsonObject,
    need_bootstrap: Callable[..., None],
    settings: dict[str, dict[str, object]],
    hidden: str,
) -> None:
    """The contact form follows the zaaktype's setting, the upload those of its informatieobjecttype and statustype.

    An external upload URL replaces the upload form with a button to it.
    """
    need_bootstrap(INWONER.name, *MIJN_ZAKEN_WIRING, "openinwoner-openklant")
    types = ZaaktypeTypes(informatieobjecttypen=(parts.informatieobjecttype,))
    zaaktype = make_published_zaaktype(podiumd_env, openzaak, registry, selectielijst_zaaktype, types)
    # notify configures the statustypen; off, the portal mails nothing about the zaak.
    configure_zaaktype(podiumd_env, registry, str(zaaktype["identificatie"]), notify=False, **settings)
    zaak = portal_zaak(openzaak, registry, zaaktype_parts(openzaak, zaaktype))
    open_zaak_status(page, podiumd_env, zaak)
    shown = UPLOAD if hidden == CONTACT_FORM else CONTACT_FORM
    expect(page.locator(shown)).to_be_visible(timeout=LIST_TIMEOUT_MS)
    expect(page.locator(hidden)).to_have_count(0)
    url = settings.get("zaaktype", {}).get("external_document_upload_url")
    if url:
        expect(page.locator(f'a[href="{url}"]')).to_contain_text("Document uploaden")  # noqa: B907  # CSS selector
