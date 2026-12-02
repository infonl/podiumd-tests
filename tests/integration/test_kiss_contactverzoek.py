"""Chain: a contactverzoek the KCC medewerker registers in KISS is found in KISS and shows in ITA.

KISS's frontend saves it as a klantcontact, a betrokkene with the klant's phone number or e-mail address,
the actoren it is assigned to, and an internetaak (KISS's own routes and its Open Klant proxy).
"""

from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from podiumd_tests.bootstrap.kiss import KANALEN
from podiumd_tests.bootstrap.steps import ITA_GROEP
from podiumd_tests.bootstrap.steps import KCC
from podiumd_tests.ita import answer_body
from podiumd_tests.ita import register_contactmoment
from podiumd_tests.json_data import entries
from podiumd_tests.json_data import section
from podiumd_tests.kcc import expect_ita_group_access_bug
from podiumd_tests.kcc import internetaken_of
from podiumd_tests.kcc import ita_detail_text
from podiumd_tests.kcc import kcc_login
from podiumd_tests.kcc import kiss_actor
from podiumd_tests.kcc import kiss_contactverzoek
from podiumd_tests.kcc import kiss_contactverzoeken
from podiumd_tests.kcc import kiss_contactverzoeken_by_adres
from podiumd_tests.kcc import kiss_klant
from podiumd_tests.kcc import kiss_klantcontacten
from podiumd_tests.kcc import kiss_medewerkers
from podiumd_tests.kcc import kiss_onderwerpobject
from podiumd_tests.kcc import kiss_partijen
from podiumd_tests.kcc import kiss_sync_cronjob
from podiumd_tests.mailpit import own_address
from podiumd_tests.responses import expect_status
from podiumd_tests.seed.objecten import make_object
from podiumd_tests.seed.objecten import objecttype_url
from podiumd_tests.seed.openklant import clean_up_klantcontacten
from podiumd_tests.seed.openklant import klantcontact_body
from podiumd_tests.seed.openklant import random_nummer
from podiumd_tests.seed.openzaak import make_zaak
from podiumd_tests.sources import regressietestscript
from podiumd_tests.wait import wait_until
from podiumd_tests.workloads import run_cronjob

if TYPE_CHECKING:
    from collections.abc import Callable

    import requests

    from playwright.sync_api import Page

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.openzaak import ZaaktypeParts
    from podiumd_tests.seed.registry import ResourceRegistry

KISS_E2E = "upstream KISS-frontend Kiss.Bff.EndToEndTest"
BALIE = KANALEN[0]

pytestmark = [
    pytest.mark.integration,
    pytest.mark.flow("kiss-contactverzoek"),
    pytest.mark.ui,
    pytest.mark.core,
    pytest.mark.requires("kiss", "openklant", "keycloak"),
]


@pytest.fixture(name="kiss")
def fixture_kiss(page: Page, podiumd_env: Environment, need_bootstrap: Callable[..., None]) -> requests.Session:
    """KISS in the KCC test user's session."""
    need_bootstrap(KCC.name)
    page.context.clear_cookies()
    return kcc_login(page, podiumd_env, "kiss")


@pytest.fixture(name="ita")
def fixture_ita(page: Page, podiumd_env: Environment, need_bootstrap: Callable[..., None]) -> requests.Session:
    """ITA in the KCC test user's session, a member of ITA_GROEP."""
    need_bootstrap(KCC.name, "openklant-actor-kcc", "objecten-medewerker-kcc")
    page.context.clear_cookies()
    return kcc_login(page, podiumd_env, "ita")


def _actoren_of(taak: JsonObject) -> list[str]:
    return [str(actor.get("uuid")) for actor in entries(taak.get("toegewezenAanActoren"))]


def _adres(registry: ResourceRegistry, soort: str) -> str:
    """A phone number or e-mail address no other test uses."""
    return own_address(registry) if soort == "email" else f"06{random_nummer()[-8:]}"


@pytest.mark.tc("KI-033", "KI-034", "KI-036")
@pytest.mark.parametrize(
    ("actor", "adres"),
    [("afdeling", "telefoonnummer"), ("afdeling", "email"), ("groep", "telefoonnummer"), ("groep", "email")],
)
@pytest.mark.source(
    f"{KISS_E2E} AnonymousContactVerzoekScenarios",
    "A contactverzoek to an afdeling or groep, with a phone number or e-mail address, is found by that address.",
)
@pytest.mark.source("draaiboek KI-033", "A contactverzoek registered on kanaal Balie arrives in Open Klant exactly.")
@pytest.mark.source(regressietestscript("Contact"), "Registreer Contactverzoek op kanaal 'Balie'")
@pytest.mark.scenario("""
    Given the KCC medewerker is logged in to KISS
    When the medewerker registers a contactverzoek on kanaal Balie for an afdeling or groep
    And the klant leaves a phone number or e-mail address
    Then the contactverzoek is assigned to that afdeling or groep
    And its klantcontact in Open Klant has kanaal Balie
    And KISS's contactverzoek search finds it by that phone number or e-mail address
""")
def test_contactverzoek_from_kiss_is_found_by_the_klants_adres(
    kiss: requests.Session,
    urls: dict[str, str],
    openklant: ApiClient,
    registry: ResourceRegistry,
    actor: str,
    adres: str,
) -> None:
    """postklantcontacten and postinternetaak with an actor; KISS's search by digitaal adres finds the internetaak."""
    eenheid = kiss_actor(kiss, urls["kiss"], openklant, registry, actor, registry.tagged(f"kiss-{actor}-{adres}"))
    klant_adres = _adres(registry, adres)
    taak = kiss_contactverzoek(kiss, urls["kiss"], openklant, registry, [eenheid], klant_adres, kanaal=BALIE)
    assert _actoren_of(taak) == [eenheid["uuid"]]
    assert openklant.get(str(section(taak, "aanleidinggevendKlantcontact")["url"]))["kanaal"] == BALIE
    assert kiss_contactverzoeken_by_adres(kiss, urls["kiss"], klant_adres) == [taak["uuid"]]


@pytest.mark.tc("ITA-035", "KI-070")
@pytest.mark.requires("openzaak")
@pytest.mark.source(
    "draaiboek ITA-035",
    "A contactverzoek submitted through Contact shows all its recorded information on ITA's detail page.",
)
@pytest.mark.source(regressietestscript("Contact"), "Contactverzoek gekoppeld aan OpenZaak/ZAC zaak")
@pytest.mark.scenario("""
    Given the KCC medewerker is logged in to KISS and ITA
    And a zaak in Open Zaak
    When the medewerker registers a contactverzoek about the zaak for their groep in KISS
    Then ITA's detail page shows its onderwerp, vraag, toelichting, the klant's name and the zaak
    And KISS lists the contactverzoek with the zaak
""")
def test_contactverzoek_from_kiss_shows_in_full_in_ita(  # noqa: FNE008  # the name is the test id
    kiss: requests.Session,
    ita: requests.Session,
    urls: dict[str, str],
    openklant: ApiClient,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    request: pytest.FixtureRequest,
    podiumd_env: Environment,
    parts: ZaaktypeParts,
) -> None:
    """A contactverzoek about a zaak registered through KISS for ITA_GROEP shows in full in ITA and with the zaak in KISS."""
    expect_ita_group_access_bug(request, podiumd_env)
    zaak = make_zaak(openzaak, registry, parts.zaaktype)
    groep = kiss_actor(kiss, urls["kiss"], openklant, registry, "groep", ITA_GROEP)
    taak = kiss_contactverzoek(kiss, urls["kiss"], openklant, registry, [groep], _adres(registry, "email"))
    klantcontact = openklant.get(str(taak["aanleidinggevendKlantcontact"]["url"]))  # pyright: ignore[reportIndexIssue]
    kiss_onderwerpobject(kiss, urls["kiss"], klantcontact, zaak)
    detail = ita_detail_text(ita, urls["ita"], taak)
    shown = (klantcontact["onderwerp"], klantcontact["inhoud"], taak["toelichting"], "PodiumD", zaak["identificatie"])
    assert [str(value) for value in shown if str(value) not in detail] == []
    of_zaak = kiss_klantcontacten(
        kiss,
        urls["kiss"],
        onderwerpobject__onderwerpobjectidentificatorObjectId=str(zaak["uuid"]),
        expand="leiddeTotInterneTaken",
    )
    assert internetaken_of(of_zaak) == [taak["uuid"]]


@pytest.mark.tc("ITA-036", "ITA-037", "KI-011", "KI-017", "KI-029")
@pytest.mark.parametrize("soort", ["persoon", "organisatie"])
@pytest.mark.requires("ita", "objecten")
@pytest.mark.source(
    f"{KISS_E2E} AnonymousContactVerzoekPersonCompany",
    "A contactverzoek for a person (BSN) or a vestiging shows on that klant's Contactverzoeken tab.",
)
@pytest.mark.source(
    regressietestscript("ITA"),
    "A contactmoment registered in ITA, closing or not, shows in Contact as a new contactmoment with its answer.",
)
@pytest.mark.scenario("""
    Given a person with a BSN or a company's vestiging, new to Open Klant
    When the KCC medewerker registers a contactverzoek for that klant, an afdeling and the medewerker's groep in KISS
    Then KISS finds the klant by the BSN, or by the vestigingsnummer and KvK-nummer
    And KISS lists the contactverzoek on the klant's Contactverzoeken tab
    When the medewerker registers a contactmoment in ITA without closing, and then one that closes it
    Then KISS lists each as a contactmoment of the klant with its informatie
    And KISS shows the contactverzoek open after the first and verwerkt after the second
""")
def test_contactverzoek_for_a_klant_is_listed_for_that_klant(  # fixtures and a parameter
    kiss: requests.Session,
    ita: requests.Session,
    urls: dict[str, str],
    openklant: ApiClient,
    registry: ResourceRegistry,
    request: pytest.FixtureRequest,
    podiumd_env: Environment,
    soort: str,
) -> None:
    """KISS lists the klant's internetaak, then ITA's answers among the klant's klantcontacten with its status."""
    expect_ita_group_access_bug(request, podiumd_env)
    partij, nummers = kiss_klant(kiss, urls["kiss"], openklant, registry, soort)
    actoren = [
        kiss_actor(kiss, urls["kiss"], openklant, registry, "afdeling", registry.tagged(f"kiss-afdeling-{soort}")),
        kiss_actor(kiss, urls["kiss"], openklant, registry, "groep", ITA_GROEP),
    ]
    taak = kiss_contactverzoek(kiss, urls["kiss"], openklant, registry, actoren, _adres(registry, "email"), partij)
    found = kiss_partijen(kiss, urls["kiss"], nummers)
    assert [klant.get("url") for klant in found] == [partij["url"]]
    assert kiss_contactverzoeken(kiss, urls["kiss"], partij) == [taak["uuid"]]
    onderwerp = registry.tagged(f"ita-antwoord-{soort}")
    clean_up_klantcontacten(openklant, registry, onderwerp)
    for close, status in ((False, "te_verwerken"), (True, "verwerkt")):
        informatie = registry.tagged(f"informatie-{status}-{soort}")
        body = answer_body(
            taak, klantcontact_body(registry, onderwerp=onderwerp, inhoud=informatie), str(partij["uuid"])
        )
        register_contactmoment(ita, urls["ita"], body, close=close)
        listed = kiss_klantcontacten(
            kiss, urls["kiss"], hadBetrokkene__wasPartij__url=str(partij["url"]), expand="leiddeTotInterneTaken"
        )
        assert informatie in [klantcontact.get("inhoud") for klantcontact in listed]
        statussen = [
            internetaak.get("status")
            for klantcontact in listed
            for internetaak in entries(section(klantcontact, "_expand").get("leiddeTotInterneTaken"))
        ]
        assert statussen == [status]


@pytest.mark.tc("KI-035", "KI-037", "KI-039")
@pytest.mark.parametrize("eenheid", ["groep", "afdeling"])
@pytest.mark.requires("kiss", "openklant", "keycloak", "objecten", "ita", "cluster")
@pytest.mark.xdist_group("kiss-sync")  # the sync rewrites the whole index
@pytest.mark.source(
    f"{KISS_E2E} AnonymousContactVerzoekScenarios",
    "A contactverzoek to a medewerker picked from the smoelenboek within an afdeling or groep is assigned to both.",
)
@pytest.mark.source(
    regressietestscript("Contact"), "Kan worden toegewezen aan persoon (subselectie afhankelijk van gekozen afdeling)"
)
@pytest.mark.source(regressietestscript("Contact"), "Bij een medewerker kunnen 2 afdelingen staan")
@pytest.mark.scenario("""
    Given a medewerker of two afdelingen and of the KCC medewerker's groep in the smoelenboek
    When the KCC medewerker finds that medewerker within the groep and within each afdeling in KISS
    And registers a contactverzoek for the medewerker and the groep, or the second afdeling
    Then Open Klant has the contactverzoek assigned to exactly that medewerker and groep or afdeling
    And ITA shows it to the KCC medewerker, a member of the groep, or KISS finds it by the klant's e-mail address
""")
def test_contactverzoek_to_a_medewerker_from_the_smoelenboek(  # fixtures and a parameter
    kiss: requests.Session,
    ita: requests.Session,
    urls: dict[str, str],
    podiumd_env: Environment,
    openklant: ApiClient,
    objecten: ApiClient,
    registry: ResourceRegistry,
    request: pytest.FixtureRequest,
    eenheid: str,
) -> None:
    """KISS finds a smoelenboek entry by groep and each afdeling; the internetaak goes to it and the eenheid."""
    found = expect_status(kiss.get(f"{urls['kiss']}/api/environment/use-medewerkeremail"), HTTPStatus.OK).json()
    if found.get("useMedewerkeremail"):
        pytest.skip("KISS takes a medewerker's e-mail address instead of the smoelenboek (USE_MEDEWERKEREMAIL)")
    expect_ita_group_access_bug(request, podiumd_env)
    identificatie = registry.tagged("medewerker")
    afdelingen = [registry.tagged("afdeling"), registry.tagged("tweede-afdeling")]
    cronjob = kiss_sync_cronjob(podiumd_env, "smoelenboek")
    registry.add("smoelenboek index", lambda: run_cronjob(podiumd_env.kube, cronjob, f"{identificatie}-opruimen"))
    data = {
        "identificatie": identificatie,
        "voornaam": "PodiumD",
        "achternaam": identificatie,
        "emails": [{"email": f"{identificatie}@example.invalid"}],
        "groepen": [{"groepsnaam": ITA_GROEP}],
        "afdelingen": [{"afdelingnaam": afdeling} for afdeling in afdelingen],
    }
    make_object(objecten, registry, objecttype_url(podiumd_env, "Medewerker"), data)
    run_cronjob(podiumd_env.kube, cronjob, identificatie)
    # Elasticsearch shows new documents only after its next index refresh.
    hits = wait_until(
        lambda: kiss_medewerkers(kiss, urls["kiss"], identificatie, "groep", ITA_GROEP),
        timeout=60,
        description=f"KISS's smoelenboek finds {identificatie} in {ITA_GROEP}",
    )
    hits += [
        hit
        for afdeling in afdelingen
        for hit in kiss_medewerkers(kiss, urls["kiss"], identificatie, "afdeling", afdeling)
    ]
    assert [medewerker.get("identificatie") for medewerker in hits] == [identificatie, identificatie, identificatie]
    naam = ITA_GROEP if eenheid == "groep" else afdelingen[1]
    actoren = [
        kiss_actor(kiss, urls["kiss"], openklant, registry, "medewerker", identificatie),
        kiss_actor(kiss, urls["kiss"], openklant, registry, eenheid, naam),
    ]
    adres = _adres(registry, "email")
    taak = kiss_contactverzoek(kiss, urls["kiss"], openklant, registry, actoren, adres)
    toegewezen = [openklant.get(f"actoren/{uuid}") for uuid in _actoren_of(taak)]
    assert [section(actor, "actoridentificator").get("objectId") for actor in toegewezen] == [identificatie, naam]
    if eenheid == "groep":
        assert str(taak["toelichting"]) in ita_detail_text(ita, urls["ita"], taak)
    else:
        assert kiss_contactverzoeken_by_adres(kiss, urls["kiss"], adres) == [taak["uuid"]]
