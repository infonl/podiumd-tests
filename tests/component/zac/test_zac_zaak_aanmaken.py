"""ZAC's zaak aanmaken screen in a browser: the zaak gets what the behandelaar picked there.

The zaaktype is a throwaway one in ZAC's own catalogus, which the screen offers; the suite's Open Zaak clients have no
rights on the zaken of that catalogus, so the zaak is read through ZAC's REST API, which reads it from Open Zaak.
"""

from __future__ import annotations

import re

from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import cast

import pytest

from playwright.sync_api import expect

from podiumd_tests.basisregistraties import BAG_DAM
from podiumd_tests.basisregistraties import BAG_DAM_ZOEKTEKST
from podiumd_tests.basisregistraties import EREBOS
from podiumd_tests.basisregistraties import KVK_TEST_HOOFDVESTIGING
from podiumd_tests.basisregistraties import KVK_TEST_NUMMER
from podiumd_tests.bootstrap.steps import ADMIN
from podiumd_tests.json_data import section
from podiumd_tests.seed.zac_zaaktype import zac_as_admin
from podiumd_tests.sources import regressietestscript
from podiumd_tests.workloads import skip_older_than
from podiumd_tests.zac import created_zaak
from podiumd_tests.zac import forget_zaak_at_cleanup
from podiumd_tests.zac import read_zaak
from podiumd_tests.zac_bag import zaak_bag_objecten
from podiumd_tests.zac_screens import admin_login

if TYPE_CHECKING:
    from collections.abc import Iterable

    import requests

    from playwright.sync_api import Page

    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [
    pytest.mark.component,
    pytest.mark.ui,
    # The throwaway zaaktype in ZAC's catalogus is deleted, with its zaken, by a Django snippet.
    pytest.mark.requires("zac", "openzaak", "keycloak", "pabc", "cluster"),
    # Tests that read every zaaktype of ZAC's catalogus.
    pytest.mark.xdist_group("zac-catalogus"),
]


def _choose_persoon(page: Page) -> None:
    """Find EREBOS by BSN in the initiator panel and select them."""
    page.get_by_role("button", name="Initiator koppelen").click()
    page.get_by_role("textbox", name="BSN").fill(EREBOS)
    page.locator("zac-persoon-zoek").get_by_role("button", name="Zoeken").click()
    page.get_by_role("row").filter(has_text=EREBOS).get_by_role("button", name="Selecteren").click()
    expect(page.get_by_role("button", name="Initiator ontkoppelen")).to_be_visible()


def _choose_bedrijf(page: Page) -> None:
    """Find KVK_TEST_NUMMER by KvK-nummer in the initiator panel and select its hoofdvestiging."""
    page.get_by_role("button", name="Initiator koppelen").click()
    page.get_by_role("tab", name="Bedrijf").click()
    zoek = page.locator("zac-bedrijf-zoek")
    zoek.get_by_role("textbox", name="KvK-nummer").fill(KVK_TEST_NUMMER)
    zoek.get_by_role("button", name="Zoeken").click()
    zoek.get_by_role("row").filter(has_text=KVK_TEST_HOOFDVESTIGING).get_by_role("button", name="Selecteren").click()
    expect(page.get_by_role("button", name="Initiator ontkoppelen")).to_be_visible()


# The ZAC release whose zaak aanmaken screen names its initiator and BAG buttons (aria-label).
NAMED_BUTTONS = (5, 12, 0)


# Per initiator: how the screen selects it, and the initiatorIdentificatie ZAC stores for it.
INITIATORS = {
    "persoon": (_choose_persoon, {"type": "BSN", "bsn": EREBOS}),
    "bedrijf": (
        _choose_bedrijf,
        {"type": "VN", "kvkNummer": KVK_TEST_NUMMER, "vestigingsnummer": KVK_TEST_HOOFDVESTIGING},
    ),
}


def _choose_bag_object(page: Page, zoektekst: str, identificatie: str) -> None:
    """Search the BAG in the BAG object panel, link the result with this identificatie and close the panel."""
    page.get_by_role("button", name="BAG object koppelen").click()
    search = page.get_by_role("textbox", name="BAG objecten")
    search.fill(zoektekst)
    search.press("Enter")
    page.get_by_role("row").filter(has_text=identificatie).get_by_role("button", name="Koppelen").click()
    page.get_by_role("heading", name="BAG object koppelen").get_by_role("button").first.click()


def _open_aanmaken(page: Page, env: Environment, zac_url: str, zaaktype: str) -> None:
    """Log in as the test admin, open the zaak aanmaken screen and choose the zaaktype; skips before NAMED_BUTTONS."""
    skip_older_than(env, "zac", NAMED_BUTTONS, "the zaak aanmaken screen's icon buttons have no names")
    admin_login(page, env)
    page.goto(f"{zac_url}/zaken/create")
    _choose_option(page, "Zaaktype", zaaktype)


def _choose_option(page: Page, combobox: str, option: str) -> None:
    page.get_by_role("combobox", name=combobox).click()
    page.get_by_role("option", name=option, exact=True).click()


def _aanmaken(page: Page, zac_url: str, omschrijving: str) -> tuple[JsonObject, JsonObject]:
    """Check that Aanmaken needs an omschrijving, fill it in and choose Aanmaken; the zaak the screen sent, and
    ZAC's answer."""
    aanmaken = page.get_by_role("button", name="Aanmaken")
    expect(aanmaken).to_be_disabled()
    page.get_by_role("textbox", name="Omschrijving").fill(omschrijving)
    with page.expect_response(lambda r: r.url == f"{zac_url}/rest/zaken/zaak" and r.request.method == "POST") as sent:
        aanmaken.click()
    assert sent.value.status == HTTPStatus.OK, sent.value.text()
    request = cast("JsonObject", sent.value.request.post_data_json)
    return section(request, "zaak"), cast("JsonObject", sent.value.json())


def _stored(zac: requests.Session, zac_url: str, zaak: JsonObject, initiator_keys: Iterable[str]) -> JsonObject:
    """The zaak's omschrijving, toelichting, communicatiekanaal, groep, behandelaar, initiator and BAG objects, as ZAC
    reads them."""
    stored = read_zaak(zac, zac_url, str(zaak["uuid"]))
    initiator = section(stored, "initiatorIdentificatie")
    linked = zaak_bag_objecten(zac, zac_url, zaak)
    return {
        **{field: stored.get(field) for field in ("omschrijving", "toelichting", "communicatiekanaal")},
        "groep": section(stored, "groep").get("id"),
        "behandelaar": section(stored, "behandelaar").get("id"),
        "initiator": {key: initiator.get(key) for key in initiator_keys},
        "bagObjecten": [section(item, "zaakobject").get("identificatie") for item in linked],
    }


@pytest.mark.tc("ZAC-005", "ZAC-006", "ZAC-007", "ZAC-011", "ZAC-019", "ZAC-021", "ZAC-022", "ZAC-023")
@pytest.mark.source(
    "external Dimpact-Samenwerking/testscripts 186-zac-ui-zaak-aanmaken",
    "Zaak aanmaken via het scherm: a BAG object chosen in the screen was not sent, which tests posting straight to"
    " Open Zaak missed; the zaak opens with status Intake and the data matches.",
)
@pytest.mark.source(
    "ZAC src/e2e/bdd/@zaak/@cmmn/zaak-aanmaken.feature",
    "A behandelaar creates a zaak with a persoon or a bedrijf as initiator; it lands with the groep of the"
    " zaakafhandelparameters (journey J2).",
)
@pytest.mark.source(regressietestscript("ZAC"), "Er moet een omschrijving ingevuld worden")
@pytest.mark.source(regressietestscript("ZAC"), "De zaak wordt, na afronding (van het aanmaken van de zaak) geopend.")
@pytest.mark.source(regressietestscript("ZAC"), "obv inrichting wordt de zaak aan een groep toegewezen")
@pytest.mark.source(
    regressietestscript("ZAC"),
    "De zaak wordt, wanneer dit zo ingericht is aan een behandelaar toegewezen. Groep is verplicht; Behandelaar"
    " (persoon) is optioneel",
)
@pytest.mark.parametrize("initiator", sorted(INITIATORS))
@pytest.mark.scenario("""
    Given a zaaktype with the BRP and KvK koppeling, a default groep and the test admin as default behandelaar
    And the test admin logged in to ZAC in a browser
    When the behandelaar fills in the zaak aanmaken screen: the zaaktype, a person from the BRP or a company from the KvK as initiator, an adres from the BAG, communicatiekanaal E-mail and a toelichting
    Then Aanmaken stays disabled until the behandelaar fills in an omschrijving
    When the behandelaar fills in the omschrijving and chooses Aanmaken
    Then the screen sends the zaaktype's default groep and behandelaar, which the behandelaar left as they were
    And ZAC opens the new zaak with status Intake
    And Open Zaak holds the zaak with the omschrijving, toelichting, communicatiekanaal, default groep and behandelaar, the initiator and the adres as BAG object
""")
def test_zaak_aanmaken_screen_sends_what_the_behandelaar_chose(  # fixtures
    page: Page,
    podiumd_env: Environment,
    urls: dict[str, str],
    zac_scherm_zaaktype: JsonObject,
    registry: ResourceRegistry,
    initiator: str,
) -> None:
    """The zaak the screen creates has the chosen fields, initiator and BAG object and the default groep; Aanmaken
    needs an omschrijving."""
    zac_url, zaaktype = urls["zac"], section(zac_scherm_zaaktype, "zaaktype")
    groep, (choose_initiator, identificatie) = str(zac_scherm_zaaktype["defaultGroepId"]), INITIATORS[initiator]
    omschrijving, toelichting = registry.tagged("zac-scherm"), registry.tagged("toelichting")
    _open_aanmaken(page, podiumd_env, zac_url, str(zaaktype["omschrijving"]))
    choose_initiator(page)
    _choose_bag_object(page, podiumd_env.profile.settings.get("bag_zoektekst", BAG_DAM_ZOEKTEKST), BAG_DAM)
    _choose_option(page, "Communicatiekanaal", "E-mail")
    page.get_by_role("textbox", name="Toelichting").fill(toelichting)
    sent, answer = _aanmaken(page, zac_url, omschrijving)
    assert section(sent, "groep").get("id") == groep, sent.get("groep")
    assert section(sent, "behandelaar").get("username") == ADMIN.username, sent.get("behandelaar")
    # A login after the zaaktype was made: ZAC reads the rights on a zaaktype from PABC at login.
    zac = zac_as_admin(podiumd_env)
    zaak = created_zaak(zac, zac_url, answer)
    forget_zaak_at_cleanup(podiumd_env, registry, zaak)
    expect(page).to_have_url(re.compile(f"/zaken/{zaak['identificatie']}$"))
    expect(page.get_by_role("tabpanel", name="Gegevens")).to_contain_text(re.compile(r"Status\s*Intake"))
    assert _stored(zac, zac_url, zaak, identificatie) == {
        "omschrijving": omschrijving,
        "toelichting": toelichting,
        "communicatiekanaal": "E-mail",
        "groep": groep,
        "behandelaar": ADMIN.username,
        "initiator": identificatie,
        "bagObjecten": [BAG_DAM],
    }
