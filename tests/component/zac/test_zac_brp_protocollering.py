"""ZAC's BRP protocollering headers, as ZAC's log shows them for each BRP call."""

from __future__ import annotations

import time

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from podiumd_tests.basisregistraties import EREBOS
from podiumd_tests.basisregistraties import BrpCall
from podiumd_tests.basisregistraties import wait_for_brp_call
from podiumd_tests.json_data import section
from podiumd_tests.responses import expect_status
from podiumd_tests.seed.zac_zaaktype import make_zac_zaaktype
from podiumd_tests.zac import logged_in_user
from podiumd_tests.zac import person_key
from podiumd_tests.zac import person_lookup
from podiumd_tests.zac import save_zaakafhandelparameters
from podiumd_tests.zac import search_personen
from podiumd_tests.zac import zaaktype_header
from podiumd_tests.zac_brp import RAADPLEEG
from podiumd_tests.zac_brp import ZAC_LOG
from podiumd_tests.zac_brp import ZOEK_NAAM_GEBOORTEDATUM
from podiumd_tests.zac_brp import Protocollering
from podiumd_tests.zac_brp import protocollering
from podiumd_tests.zac_brp import zaaktype_waarden

if TYPE_CHECKING:
    import requests

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [
    pytest.mark.component,
    pytest.mark.requires("zac", "keycloak", "cluster"),
    pytest.mark.source(
        "upstream infonl/dimpact-zaakafhandelcomponent docs/manuals/brp-guide",
        "The doelbinding and verwerkingregister come from the zaaktype's configuration, else from the defaults; "
        "the verwerkingregister is suffixed with the zaaktype omschrijving.",
    ),
]

# A search by geslachtsnaam and geboortedatum: Kierkegaard of the BRP test set.
ZOEKVRAAG = {"geslachtsnaam": "Kierkegaard", "geboortedatum": "1931-07-06"}


@pytest.fixture(name="settings")
def fixture_settings(podiumd_env: Environment) -> Protocollering:
    """Return ZAC's BRP protocollering settings; skips where ZAC's log does not show the headers."""
    return protocollering(podiumd_env)


@pytest.fixture(name="per_zaaktype")
def fixture_per_zaaktype(podiumd_env: Environment, settings: Protocollering) -> Protocollering:
    """Return ZAC's BRP protocollering settings; skips unless ZAC has a doelbinding per zaaktype."""
    if not settings.is_on("BRP_DOELBINDING_PER_ZAAKTYPE"):
        pytest.skip(f"BRP_DOELBINDING_PER_ZAAKTYPE is not true on {podiumd_env.profile.name}")
    return settings


@pytest.mark.scenario("""
    Given ZAC sends BRP protocollering headers
    When a medewerker searches a person and looks one up by BSN, for no zaaktype
    Then ZAC sends the default zoek- and raadpleegdoelbinding and the default verwerkingsregister
    And it names the medewerker as gebruiker, and the configured OIN and toepassing
""")
def test_brp_call_without_zaaktype_has_the_default_doelbinding(
    podiumd_env: Environment, zac: requests.Session, urls: dict[str, str], settings: Protocollering
) -> None:
    """A BRP call without X-ZAAKTYPE-UUID sends BRP_DOELBINDING_ZOEKMET or _RAADPLEEGMET and BRP_VERWERKINGSREGISTER."""
    zac_url, user = urls["zac"], str(logged_in_user(zac, urls["zac"])["id"])
    started = time.monotonic()
    expect_status(search_personen(zac, zac_url, **ZOEKVRAAG), HTTPStatus.OK)
    person_lookup(zac, zac_url, EREBOS)
    zoek = settings.headers(settings.variables["BRP_DOELBINDING_ZOEKMET"], user)
    wait_for_brp_call(podiumd_env, ZAC_LOG, started, BrpCall(ZOEK_NAAM_GEBOORTEDATUM, zoek))
    raadpleeg = settings.headers(settings.variables["BRP_DOELBINDING_RAADPLEEGMET"], user)
    wait_for_brp_call(podiumd_env, ZAC_LOG, started, BrpCall(RAADPLEEG, raadpleeg))


@pytest.mark.requires("openzaak", "pabc")
@pytest.mark.scenario("""
    Given a zaaktype without BRP doelbindingen
    When a medewerker looks up a person by BSN for that zaaktype
    Then ZAC sends the default raadpleegdoelbinding and the verwerkingsregister extended with the zaaktype
    When the beheerder gives the zaaktype a zoek- and raadpleegdoelbinding and a verwerkingsregister
    And the medewerker searches a person, looks one up by BSN and opens the person, for that zaaktype
    Then ZAC sends the zaaktype's doelbinding for each and its verwerkingsregister extended with the zaaktype
""")
def test_brp_call_for_a_zaaktype_has_its_doelbinding(
    podiumd_env: Environment,
    zac: requests.Session,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    urls: dict[str, str],
    test_zaaktype: JsonObject,
    per_zaaktype: Protocollering,
) -> None:
    """With X-ZAAKTYPE-UUID: the zaaktype's zoekWaarde, raadpleegWaarde and verwerkingregisterWaarde, else defaults."""
    zac_url, user = urls["zac"], str(logged_in_user(zac, urls["zac"])["id"])
    settings = per_zaaktype
    waarden = zaaktype_waarden(zac, zac_url, settings)
    parameters = make_zac_zaaktype(podiumd_env, openzaak, registry, test_zaaktype)
    zaaktype = section(parameters, "zaaktype")
    uuid, omschrijving = str(zaaktype["uuid"]), str(zaaktype["omschrijving"])
    started = time.monotonic()
    person_lookup(zac, zac_url, EREBOS, uuid)
    default = settings.variables["BRP_DOELBINDING_RAADPLEEGMET"]
    expected = BrpCall(RAADPLEEG, settings.headers(default, user, zaaktype=omschrijving))
    wait_for_brp_call(podiumd_env, ZAC_LOG, started, expected)

    doelbindingen = {**section(parameters, "brpDoelbindingen"), **waarden}
    save_zaakafhandelparameters(zac, zac_url, {**parameters, "brpDoelbindingen": doelbindingen})
    started = time.monotonic()
    expect_status(search_personen(zac, zac_url, uuid, **ZOEKVRAAG), HTTPStatus.OK)
    person_lookup(zac, zac_url, EREBOS, uuid)
    person = f"{zac_url}/rest/klanten/person/{person_key(zac, zac_url, EREBOS)}"
    expect_status(zac.get(person, headers=zaaktype_header(uuid)), HTTPStatus.OK)
    register = waarden["verwerkingregisterWaarde"]
    zoek = settings.headers(waarden["zoekWaarde"], user, register, omschrijving)
    wait_for_brp_call(podiumd_env, ZAC_LOG, started, BrpCall(ZOEK_NAAM_GEBOORTEDATUM, zoek))
    raadpleeg = settings.headers(waarden["raadpleegWaarde"], user, register, omschrijving)
    # The lookup and the person's details.
    wait_for_brp_call(podiumd_env, ZAC_LOG, started, BrpCall(RAADPLEEG, raadpleeg), times=2)
