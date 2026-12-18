"""ZAC's companies from the KvK: search, profiles, KvK's error numbers, contactgegevens from Open Klant, and a vestiging
that is not of the KvK-nummer.
"""

from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from podiumd_tests.basisregistraties import KVK_ANDERE_VESTIGING
from podiumd_tests.basisregistraties import KVK_FOUTMELDINGEN
from podiumd_tests.basisregistraties import KVK_NV_HOOFDVESTIGING
from podiumd_tests.basisregistraties import KVK_RECHTSVORMEN
from podiumd_tests.basisregistraties import KVK_TEST_ADRES
from podiumd_tests.basisregistraties import KVK_TEST_HOOFDVESTIGING
from podiumd_tests.basisregistraties import KVK_TEST_NUMMER
from podiumd_tests.basisregistraties import KVK_TEST_RSIN
from podiumd_tests.basisregistraties import KVK_TEST_VESTIGING
from podiumd_tests.json_data import entries
from podiumd_tests.json_data import section
from podiumd_tests.mailpit import own_address
from podiumd_tests.responses import expect_status
from podiumd_tests.seed.openklant import make_digitaal_adres
from podiumd_tests.seed.openklant import make_organisatie
from podiumd_tests.seed.openklant import make_partij_identificator
from podiumd_tests.seed.openklant import partijen_of
from podiumd_tests.seed.openklant import random_phone_number
from podiumd_tests.zac import read_zaak
from podiumd_tests.zac_betrokkenen import add_betrokkene
from podiumd_tests.zac_betrokkenen import betrokkene_roltype
from podiumd_tests.zac_betrokkenen import betrokkenen
from podiumd_tests.zac_betrokkenen import read_bedrijf
from podiumd_tests.zac_betrokkenen import wijzig_initiator

if TYPE_CHECKING:
    from collections.abc import Callable

    import requests

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [
    pytest.mark.component,
    pytest.mark.requires("zac", "keycloak"),
    pytest.mark.source(
        "podiumd-tests",
        "ZAC team's regression scenarios before PodiumD 4.10 (docs/research/zac-scenario-gaps.md, betrokkenen-klant).",
    ),
]


@pytest.mark.tc("ZAC-009")
@pytest.mark.parametrize(
    ("query", "vestigingsnummer"),
    [
        pytest.param({"kvkNummer": KVK_TEST_NUMMER}, KVK_TEST_VESTIGING, id="kvk-nummer"),
        pytest.param({"rsin": KVK_TEST_RSIN}, None, id="rsin"),
        pytest.param({"vestigingsnummer": KVK_TEST_VESTIGING}, KVK_TEST_VESTIGING, id="vestigingsnummer"),
        pytest.param({"naam": "Test BV Donald"}, KVK_TEST_VESTIGING, id="naam"),
        pytest.param(
            {"postcode": KVK_TEST_ADRES["postcode"], "huisnummer": int(KVK_TEST_ADRES["huisnummer"])},
            KVK_TEST_HOOFDVESTIGING,
            id="postcode-huisnummer",
        ),
    ],
)
@pytest.mark.scenario("""
    Given the KvK test company
    When the behandelaar searches companies by one of its KvK-nummer, RSIN, vestigingsnummer, naam or postcode
    Then ZAC lists the company or its vestiging
""")
def test_bedrijf_is_found_by_each_kvk_field(
    zac: requests.Session, urls: dict[str, str], query: JsonObject, vestigingsnummer: str | None
) -> None:
    """PUT /rest/klanten/bedrijven lists the KvK test company: the rechtspersoon (None) or the vestiging."""
    response = zac.put(f"{urls['zac']}/rest/klanten/bedrijven", json=query)
    found = entries(expect_status(response, HTTPStatus.OK).json().get("resultaten"))
    listed = {(bedrijf.get("kvkNummer"), bedrijf.get("vestigingsnummer")) for bedrijf in found}
    assert (KVK_TEST_NUMMER, vestigingsnummer) in listed


@pytest.mark.source(
    "PZW Sprint 71 PZ-10378",
    "Volledig profiel ophalen of a rechtspersoon shows its RSIN, rechtsvorm, statutaire naam and werkzame personen.",
)
@pytest.mark.scenario("""
    Given the KvK test company
    When the behandelaar opens its basisprofiel and the volledig profiel of its hoofdvestiging
    Then both show its RSIN and number of werkzame personen
    And the basisprofiel shows its rechtsvorm and statutaire naam
    And the hoofdvestiging shows its bezoekadres and correspondentieadres
""")
def test_bedrijf_profiles_show_the_rsin_and_addresses(zac: requests.Session, urls: dict[str, str]) -> None:
    """Both profiles carry the RSIN and werkzame personen; the basisprofiel the rechtsvorm, the vestiging its addresses."""
    klanten = f"{urls['zac']}/rest/klanten"
    basisprofiel = expect_status(zac.get(f"{klanten}/basisprofiel/{KVK_TEST_NUMMER}"), HTTPStatus.OK).json()
    assert basisprofiel["rsin"] == KVK_TEST_RSIN
    assert basisprofiel.get("rechtsvorm"), basisprofiel
    assert basisprofiel.get("statutaireNaam"), basisprofiel
    assert isinstance(basisprofiel.get("totaalWerkzamePersonen"), int), basisprofiel
    url = f"{klanten}/vestigingsprofiel/{KVK_TEST_HOOFDVESTIGING}"
    profiel = expect_status(zac.get(url), HTTPStatus.OK).json()
    assert (profiel["kvkNummer"], profiel["rsin"]) == (KVK_TEST_NUMMER, KVK_TEST_RSIN)
    assert isinstance(profiel.get("totaalWerkzamePersonen"), int), profiel
    adressen = {adres.get("type"): adres.get("postcode") for adres in entries(profiel.get("adressen"))}
    assert adressen.keys() == {"bezoekadres", "correspondentieadres"}
    assert adressen["bezoekadres"] == KVK_TEST_ADRES["postcode"]


@pytest.mark.requires("openzaak", "openklant")
@pytest.mark.source(
    "PZW Sprint 71 PZ-8436",
    "A bedrijf at vestiging level as initiator or betrokkene shows the e-mail address and telefoonnummer of the Open "
    "Klant partij with its vestigingsnummer and KvK-nummer.",
)
@pytest.mark.source(
    "upstream infonl/dimpact-zaakafhandelcomponent #5971",
    "A rechtspersoon shows the contactgegevens of the Open Klant partij with its KvK-nummer.",
)
@pytest.mark.scenario("""
    Given a bedrijf and its vestiging, each with its own e-mail address and telefoonnummer in Open Klant
    When the behandelaar makes the vestiging the initiator and a belanghebbende of a zaak
    Then ZAC shows the vestiging's e-mail address and telefoonnummer for both
    When the behandelaar makes the bedrijf by its KvK-nummer only the initiator
    Then ZAC shows the bedrijf's own e-mail address and telefoonnummer
""")
def test_bedrijf_contactgegevens_are_those_of_its_vestiging(
    zac: requests.Session,
    urls: dict[str, str],
    zac_zaak: Callable[..., JsonObject],
    openklant: ApiClient,
    registry: ResourceRegistry,
) -> None:
    """ZAC reads a vestiging's contactgegevens from its partij under the KvK-nummer, a rechtspersoon's from its own."""
    kvk_nummer = KVK_RECHTSVORMEN["nv"].kvk_nummer
    rechtspersoon, vestiging = make_organisatie(openklant, registry), make_organisatie(openklant, registry)
    kvk = make_partij_identificator(openklant, registry, rechtspersoon, "kvk_nummer", kvk_nummer)
    make_partij_identificator(openklant, registry, vestiging, "vestigingsnummer", KVK_NV_HOOFDVESTIGING, van=kvk)
    expected = {partij["url"]: (own_address(registry), random_phone_number()) for partij in (rechtspersoon, vestiging)}
    for partij, nummer in ((rechtspersoon, kvk_nummer), (vestiging, KVK_NV_HOOFDVESTIGING)):
        assert partijen_of(openklant, nummer) == [partij["url"]], f"other Open Klant partijen have {nummer}"
        for adres in expected[partij["url"]]:
            make_digitaal_adres(openklant, registry, partij, adres)
    zaak = zac_zaak()
    zac_url = urls["zac"]

    def contactgegevens(kvk_nummer: object, vestigingsnummer: object) -> tuple[object, object]:
        shown = read_bedrijf(zac, zac_url, str(kvk_nummer), str(vestigingsnummer) if vestigingsnummer else None)
        return shown.get("emailadres"), shown.get("telefoonnummer")

    def initiator_contactgegevens() -> tuple[object, object]:
        initiator = section(read_zaak(zac, zac_url, str(zaak["uuid"])), "initiatorIdentificatie")
        return contactgegevens(initiator["kvkNummer"], initiator.get("vestigingsnummer"))

    identificatie = {"type": "VN", "kvkNummer": kvk_nummer, "vestigingsnummer": KVK_NV_HOOFDVESTIGING}
    expect_status(wijzig_initiator(zac, zac_url, zaak, identificatie, None), HTTPStatus.OK)
    assert initiator_contactgegevens() == expected[vestiging["url"]]
    roltype = betrokkene_roltype(zac, zac_url, zaak, "belanghebbende")
    expect_status(add_betrokkene(zac, zac_url, zaak, roltype, identificatie), HTTPStatus.OK)
    betrokkene = betrokkenen(zac, zac_url, zaak)[0]
    assert contactgegevens(betrokkene["kvkNummer"], betrokkene["vestigingsnummer"]) == expected[vestiging["url"]]
    alleen_kvk = {"type": "RSIN", "kvkNummer": kvk_nummer}
    expect_status(wijzig_initiator(zac, zac_url, zaak, alleen_kvk, "podiumd-tests rechtspersoon"), HTTPStatus.OK)
    assert initiator_contactgegevens() == expected[rechtspersoon["url"]]


@pytest.mark.parametrize("nummer", KVK_FOUTMELDINGEN)
@pytest.mark.scenario("""
    Given a KvK number of KvK's test set that answers an error
    When the behandelaar opens its basisprofiel in ZAC
    Then ZAC answers that it is not found, not a server error
    When the behandelaar searches companies by that KvK number
    Then ZAC lists no company
""")
def test_kvk_foutmelding_is_not_found(zac: requests.Session, urls: dict[str, str], nummer: str) -> None:
    """KvK's 404 for an error number becomes ZAC's 404 for the basisprofiel and an empty company search."""
    klanten = f"{urls['zac']}/rest/klanten"
    expect_status(zac.get(f"{klanten}/basisprofiel/{nummer}"), HTTPStatus.NOT_FOUND)
    found = expect_status(zac.put(f"{klanten}/bedrijven", json={"kvkNummer": nummer}), HTTPStatus.OK).json()
    assert entries(found.get("resultaten")) == []


@pytest.mark.requires("openzaak")
@pytest.mark.scenario("""
    Given a zaak in ZAC
    When the behandelaar makes a vestiging of another company the initiator under the test company's KvK-nummer
    Then the zaak keeps that initiator
    And ZAC finds no vestiging with that vestigingsnummer and KvK-nummer
""")
def test_initiator_with_a_vestiging_of_another_kvk_nummer_is_not_found(
    zac: requests.Session, urls: dict[str, str], zac_zaak: Callable[..., JsonObject]
) -> None:
    """ZAC stores a mismatching vestiging (it checks the format only); its vestiging lookup answers 404."""
    zaak = zac_zaak()
    zac_url = urls["zac"]
    mismatch = {"type": "VN", "kvkNummer": KVK_TEST_NUMMER, "vestigingsnummer": KVK_ANDERE_VESTIGING}
    expect_status(wijzig_initiator(zac, zac_url, zaak, mismatch, None), HTTPStatus.OK)
    initiator = section(read_zaak(zac, zac_url, str(zaak["uuid"])), "initiatorIdentificatie")
    assert (initiator.get("kvkNummer"), initiator.get("vestigingsnummer")) == (KVK_TEST_NUMMER, KVK_ANDERE_VESTIGING)
    lookup = zac.get(f"{zac_url}/rest/klanten/vestiging/{KVK_ANDERE_VESTIGING}/{KVK_TEST_NUMMER}")
    expect_status(lookup, HTTPStatus.NOT_FOUND)
