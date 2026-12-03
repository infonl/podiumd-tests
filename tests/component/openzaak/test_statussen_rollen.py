"""Open Zaak statussen, substatussen, rollen and closing a zaak.

Ported from TA interaction 10 and regression 15, 16, 39, 41, 50, 56 and 122; closing with
a resultaat and the eindstatus is new (TA's seed had no resultaattype).
"""

from __future__ import annotations

import secrets

from datetime import UTC
from datetime import datetime
from datetime import timedelta
from typing import TYPE_CHECKING

import pytest

from podiumd_tests.defects import symptom
from podiumd_tests.json_data import section
from podiumd_tests.responses import invalid_names
from podiumd_tests.seed.openklant import random_bsn
from podiumd_tests.seed.openklant import random_kvk_nummer
from podiumd_tests.seed.openklant import random_vestigingsnummer
from podiumd_tests.seed.openzaak import BSN_FILTER
from podiumd_tests.seed.openzaak import DELETE_WITH_RESULTAAT_FIXED
from podiumd_tests.seed.openzaak import ZAKEN
from podiumd_tests.seed.openzaak import make_rol
from podiumd_tests.seed.openzaak import make_status
from podiumd_tests.seed.openzaak import make_substatus
from podiumd_tests.seed.openzaak import make_zaak
from podiumd_tests.seed.openzaak import rol_body
from podiumd_tests.sources import SUBSTATUS
from podiumd_tests.workloads import expect_defect

if TYPE_CHECKING:
    from collections.abc import Callable

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.openzaak import ZaaktypeParts
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [pytest.mark.component, pytest.mark.requires("openzaak")]

SUBSTATUSSEN = f"{ZAKEN}/substatussen"
# Between this machine's clock and Open Zaak's.
CLOCK_SKEW = timedelta(minutes=5)


def urls(objects: list[JsonObject]) -> set[str]:
    """The urls of a list of objects."""
    return {str(o["url"]) for o in objects}


@pytest.mark.source(
    "TA regression/15-status-transitions.spec.ts",
    "A zaak moves through its statussen from Ingediend to Afgehandeld, as ZAC and behandelaars use them.",
)
@pytest.mark.core
@pytest.mark.scenario("""
    When a zaak is made in Open Zaak
    Then the zaak has no status
    When it gets the first two statussen of its zaaktype
    Then the zaak's status is the second
    And the zaak has two statussen, of which only the second is marked as the last one set
    And a search for the zaak's last status set finds only the second
""")
def test_statussen_in_order(openzaak: ApiClient, registry: ResourceRegistry, parts: ZaaktypeParts) -> None:
    """A new zaak has no status; after two statussen the zaak and indicatieLaatstGezetteStatus name the second."""
    zaak = make_zaak(openzaak, registry, parts.zaaktype)
    assert not zaak["status"]
    eerste = make_status(openzaak, zaak, str(parts.statustypen[0]["url"]), "Ingediend door podiumd-tests")
    tweede = make_status(openzaak, zaak, str(parts.statustypen[1]["url"]), "In behandeling genomen")
    assert openzaak.get(str(zaak["url"]))["status"] == tweede["url"]
    statussen = openzaak.list(f"{ZAKEN}/statussen", {"zaak": str(zaak["url"])})
    laatst = {str(status["url"]): status["indicatieLaatstGezetteStatus"] for status in statussen}
    assert laatst == {str(eerste["url"]): False, str(tweede["url"]): True}
    filtered = {"zaak": str(zaak["url"]), "indicatieLaatstGezetteStatus": "true"}
    assert urls(openzaak.list(f"{ZAKEN}/statussen", filtered)) == {str(tweede["url"])}


@pytest.mark.source(
    SUBSTATUS,
    "A substatus needs a zaak and an omschrijving of at most 200 characters; status defaults to the current one,"
    " tijdstip to now and doelgroep to betrokkenen. GET /substatussen filters by zaak.",
)
@pytest.mark.scenario("""
    Given a zaak in Open Zaak with two statussen
    When a substatus with only an omschrijving is added
    Then it hangs on the zaak's current status, is set now and is for the betrokkenen
    When a substatus of 200 characters is added for the first status, at an earlier time and for internal use only
    Then it keeps that status, time and doelgroep
    And the zaak's substatussen are these two, of which only the second is internal
""")
def test_substatus_takes_the_current_status(
    openzaak: ApiClient, registry: ResourceRegistry, parts: ZaaktypeParts
) -> None:
    """A substatus without status, tijdstip and doelgroep gets the current status, now and betrokkenen."""
    zaak = make_zaak(openzaak, registry, parts.zaaktype)
    eerste = make_status(openzaak, zaak, str(parts.statustypen[0]["url"]))
    tweede = make_status(openzaak, zaak, str(parts.statustypen[1]["url"]))
    standaard = make_substatus(openzaak, zaak, "U heeft aangegeven te willen deelnemen.")
    assert (standaard["status"], standaard["doelgroep"]) == (tweede["url"], "betrokkenen")
    assert abs(datetime.fromisoformat(str(standaard["tijdstip"])) - datetime.now(tz=UTC)) < CLOCK_SKEW
    given = {"status": eerste["url"], "tijdstip": "2022-02-02T14:00:00Z", "doelgroep": "intern"}
    intern = make_substatus(openzaak, zaak, "x" * 200, **given)
    assert {key: intern[key] for key in given} == given
    zaak_url = str(zaak["url"])
    assert urls(openzaak.list(SUBSTATUSSEN, {"zaak": zaak_url})) == urls([standaard, intern])
    assert urls(openzaak.list(SUBSTATUSSEN, {"zaak": zaak_url, "doelgroep": "intern"})) == {str(intern["url"])}
    assert urls(openzaak.list(SUBSTATUSSEN, {"status": str(eerste["url"])})) == {str(intern["url"])}


# A substatus body from the zaak with a status, a zaak without status and that status.
type SubstatusBody = Callable[[str, str, str], dict[str, object]]


@pytest.mark.source(
    SUBSTATUS,
    "zaak and omschrijving are required, omschrijving at most 200 characters, doelgroep betrokkenen or intern;"
    " a substatus always hangs on a status of its zaak.",
)
@pytest.mark.parametrize(
    ("body", "name"),
    [
        pytest.param(lambda zaak, _k, _s: {"zaak": zaak, "omschrijving": "x" * 201}, "omschrijving", id="too-long"),
        pytest.param(lambda _z, _k, _s: {"omschrijving": "ptest"}, "zaak", id="no-zaak"),
        pytest.param(
            lambda zaak, _k, _s: {"zaak": zaak, "omschrijving": "ptest", "doelgroep": "publiek"},
            "doelgroep",
            id="unknown-doelgroep",
        ),
        pytest.param(
            lambda zaak, _k, _s: {"zaak": zaak, "omschrijving": "ptest", "tijdstip": "2099-01-01T00:00:00Z"},
            "tijdstip",
            id="tijdstip-in-the-future",
        ),
        pytest.param(lambda _z, kaal, _s: {"zaak": kaal, "omschrijving": "ptest"}, "status", id="zaak-without-status"),
        pytest.param(
            lambda _z, kaal, status: {"zaak": kaal, "status": status, "omschrijving": "ptest"},
            "nonFieldErrors",
            id="status-of-another-zaak",
        ),
    ],
)
@pytest.mark.scenario("""
    Given a zaak in Open Zaak with a status, and a zaak without status
    When a substatus is added with an omschrijving over 200 characters, no zaak, an unknown doelgroep or a future time
    And when it is added to the zaak without status, or to that zaak with the status of the other zaak
    Then Open Zaak refuses the substatus as invalid
    And the error names the field at fault
""")
def test_invalid_substatus_names_the_field(
    openzaak: ApiClient, registry: ResourceRegistry, parts: ZaaktypeParts, body: SubstatusBody, name: str
) -> None:
    """POST of a substatus with one invalid or missing field answers 400 and names that field."""
    zaak = make_zaak(openzaak, registry, parts.zaaktype)
    status = make_status(openzaak, zaak, str(parts.statustypen[0]["url"]))
    kaal = make_zaak(openzaak, registry, parts.zaaktype)
    json = body(str(zaak["url"]), str(kaal["url"]), str(status["url"]))
    assert name in invalid_names(openzaak.request("POST", SUBSTATUSSEN, 400, json=json))


@pytest.mark.source("podiumd-tests", "Deleting a zaak with a resultaat must answer 204; Open Zaak 1.29.3 answers 500.")
@pytest.mark.scenario("""
    Given a zaak with a resultaat in Open Zaak
    When the zaak is deleted
    Then Open Zaak reports the delete as successful
""")
def test_closed_zaak_delete_answers_204(
    request: pytest.FixtureRequest,
    podiumd_env: Environment,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    parts: ZaaktypeParts,
) -> None:
    """Deleting a zaak with a resultaat answers 204."""
    expect_defect(
        request,
        podiumd_env,
        "openzaak",
        lambda version: version < DELETE_WITH_RESULTAAT_FIXED,
        reason="[open-zaak-1] Open Zaak before 1.31.0: DELETE of a zaak with a resultaat answers 500 although it deletes"
        " the zaak (vng_api_common etag recalculated for the deleted resultaat); open-zaak#2484, fixed in 1.31.0",
    )
    if not parts.resultaattypen:
        pytest.skip("test zaaktype has no resultaattype (Selectielijst API was unreachable at bootstrap)")
    zaak = make_zaak(openzaak, registry, parts.zaaktype)
    openzaak.post(f"{ZAKEN}/resultaten", {"zaak": zaak["url"], "resultaattype": parts.resultaattypen[0]})
    with symptom():
        openzaak.request("DELETE", str(zaak["url"]), 204)


@pytest.mark.source(
    "TA regression/39-zaak-lifecycle-close.spec.ts", "A zaak closes with an einddatum and an archiefnominatie."
)
@pytest.mark.scenario("""
    Given a zaak in Open Zaak without einddatum
    When its archiefnominatie is set to vernietigen with an archiefactiedatum and an archiefstatus
    Then the zaak holds that archiefnominatie and archiefactiedatum
""")
def test_archiefnominatie_can_be_set(openzaak: ApiClient, registry: ResourceRegistry, parts: ZaaktypeParts) -> None:
    """archiefnominatie, archiefactiedatum and archiefstatus are stored on an open zaak (TA reg-39)."""
    zaak = make_zaak(openzaak, registry, parts.zaaktype)
    assert zaak["einddatum"] is None
    changed = openzaak.patch(
        str(zaak["url"]),
        {"archiefnominatie": "vernietigen", "archiefactiedatum": "2036-01-01", "archiefstatus": "nog_te_archiveren"},
    )
    assert (changed["archiefnominatie"], changed["archiefactiedatum"]) == ("vernietigen", "2036-01-01")


@pytest.mark.source(
    "TA interaction/10-cross-component-zaak-portaal.spec.ts",
    "The portal and KISS find a resident's zaken through Open Zaak's initiator BSN rol filter.",
)
@pytest.mark.source(
    "TA regression/50-zaak-zoeken.spec.ts",
    "Open Zaak's _zoek endpoint finds a zaak by the initiator's BSN, as KISS uses it.",
)
@pytest.mark.source(
    "TA regression/56-zaak-rel-batch.spec.ts", "KISS finds the zaken of a batch of BSNs with one _zoek call."
)
@pytest.mark.core
@pytest.mark.scenario("""
    Given three zaken in Open Zaak, each with an initiator with their own BSN
    When the zaken are searched by each initiator's BSN, through the list and through the search endpoint
    Then each search finds only that initiator's zaak
    And a search by another BSN finds no zaak
""")
def test_zaak_found_by_initiator_bsn(openzaak: ApiClient, registry: ResourceRegistry, parts: ZaaktypeParts) -> None:
    """Each initiator's BSN finds only its zaak, by list filter and _zoek; another finds none (TA int-10, reg-50, 56)."""
    zaken: dict[str, str] = {}
    for _ in range(3):
        bsn = random_bsn()
        zaak = make_zaak(openzaak, registry, parts.zaaktype)
        make_rol(openzaak, registry, zaak, parts.roltypen["initiator"], inpBsn=bsn)
        zaken[bsn] = str(zaak["url"])
    for bsn, url in zaken.items():
        assert urls(openzaak.list(f"{ZAKEN}/zaken", {BSN_FILTER: bsn})) == {url}
        zoek = openzaak.request("POST", f"{ZAKEN}/zaken/_zoek", 200, json={BSN_FILTER: bsn}).json()
        assert urls(zoek["results"]) == {url}
    assert openzaak.list(f"{ZAKEN}/zaken", {BSN_FILTER: random_bsn()}) == []


@pytest.mark.source(
    "TA regression/56-zaak-rel-batch.spec.ts", "KISS finds the zaken of a batch of BSNs with one _zoek call."
)
@pytest.mark.xfail(
    strict=True,
    reason="[open-zaak-2] Open Zaak 1.29.3: _zoek ignores an unknown filter (e.g. inpBsn__in, which TA reg-56 relied on) and returns "
    "all zaken, where GET /zaken answers 400; not yet reported upstream",
)
@pytest.mark.scenario("""
    When the zaken search endpoint of Open Zaak gets a filter it does not support
    Then Open Zaak refuses the search as invalid, as the zaken list does
""")
def test_zoek_refuses_an_unknown_filter(openzaak: ApiClient) -> None:
    """_zoek with an unsupported filter answers 400, as GET /zaken does."""
    openzaak.request("POST", f"{ZAKEN}/zaken/_zoek", 400, json={f"{BSN_FILTER}__in": [random_bsn()]})


@pytest.mark.source(
    "TA regression/41-multi-rollen-zaak.spec.ts",
    "A zaak has several rollen at once and is found through each rol type.",
)
@pytest.mark.scenario("""
    Given a zaak in Open Zaak
    When a citizen is added as initiator and an employee as belanghebbende
    Then the zaak's rollen are a natuurlijk persoon and a medewerker
    And a search by the employee's identificatie finds only this zaak
""")
def test_rollen_of_two_kinds(openzaak: ApiClient, registry: ResourceRegistry, parts: ZaaktypeParts) -> None:
    """A burger initiator and a medewerker belanghebbende are both listed; the medewerker filter finds the zaak (TA reg-41)."""
    bsn = random_bsn()
    medewerker = registry.tagged("mdw")
    zaak = make_zaak(openzaak, registry, parts.zaaktype)
    make_rol(openzaak, registry, zaak, parts.roltypen["initiator"], inpBsn=bsn)
    make_rol(
        openzaak,
        registry,
        zaak,
        parts.roltypen["belanghebbende"],
        "medewerker",
        identificatie=medewerker,
        achternaam="Test",
        voorletters="P",
    )
    rollen = openzaak.list(f"{ZAKEN}/rollen", {"zaak": str(zaak["url"])})
    assert sorted(str(r["betrokkeneType"]) for r in rollen) == ["medewerker", "natuurlijk_persoon"]
    by_medewerker = openzaak.list(
        f"{ZAKEN}/zaken", {"rol__betrokkeneIdentificatie__medewerker__identificatie": medewerker}
    )
    assert urls(by_medewerker) == {str(zaak["url"])}


@pytest.mark.source(
    "TA regression/122-gemachtigde-flow.spec.ts", "A rol stores indicatieMachtiging for the portal's gemachtigde flow."
)
@pytest.mark.parametrize("machtiging", ["gemachtigde", "machtiginggever"])
@pytest.mark.scenario("""
    Given a zaak in Open Zaak
    When a citizen is added as initiator with an indicatieMachtiging (gemachtigde or machtiginggever)
    Then the rol holds that indicatieMachtiging
""")
def test_rol_indicatie_machtiging(
    openzaak: ApiClient, registry: ResourceRegistry, parts: ZaaktypeParts, machtiging: str
) -> None:
    """indicatieMachtiging is stored on the rol (TA reg-122)."""
    zaak = make_zaak(openzaak, registry, parts.zaaktype)
    initiator = parts.roltypen["initiator"]
    rol = make_rol(openzaak, registry, zaak, initiator, "natuurlijk_persoon", machtiging, inpBsn=random_bsn())
    assert rol["indicatieMachtiging"] == machtiging


@pytest.mark.source(
    "external OneGround/ZGW-APIs-postman-tests ZGW features, ZRC zaak maken en wijzigen, ZRC rollen",
    "A rol can name a vestiging, a medewerker or an organisatorische eenheid, and the zaak is found by it.",
)
@pytest.mark.source(
    "external OneGround/ZGW-APIs-postman-tests ZGW features, ZRC 1.7 rol met medewerker",
    "A medewerker's identificatie may be longer than the 24 characters of Zaken API 1.5, at least a GUID.",
)
@pytest.mark.source(
    "TA regression/16-bedrijf-aanvraag-kvk.spec.ts",
    "A company files a request: the zaak with a niet-natuurlijk persoon rol is found by its KvK number.",
)
@pytest.mark.parametrize(
    ("betrokkene_type", "generiek", "filter_key", "key", "extra", "size"),
    [
        (
            "niet_natuurlijk_persoon",
            "initiator",
            "nietNatuurlijkPersoon__kvkNummer",
            "kvkNummer",
            {"statutaireNaam": "ptest"},
            8,
        ),
        ("vestiging", "initiator", "vestiging__vestigingsNummer", "vestigingsNummer", {"handelsnaam": ["ptest"]}, 8),
        ("medewerker", "behandelaar", "medewerker__identificatie", "identificatie", {"achternaam": "Test"}, 64),
        (
            "organisatorische_eenheid",
            "behandelaar",
            "organisatorischeEenheid__identificatie",
            "identificatie",
            {"naam": "ptest"},
            24,
        ),
    ],
)
@pytest.mark.scenario("""
    Given a zaak in Open Zaak
    When a company with a KvK number, a vestiging, a medewerker or an organisatorische eenheid is added to it as a rol
    And the medewerker's identificatie is 64 characters long
    Then the zaak is found by that betrokkene's identificatie
""")
def test_rol_of_each_betrokkene_type_finds_the_zaak(  # parametrized rol kind
    openzaak: ApiClient,
    registry: ResourceRegistry,
    parts: ZaaktypeParts,
    betrokkene_type: str,
    generiek: str,
    filter_key: str,
    key: str,
    extra: dict[str, object],
    size: int,
) -> None:
    """A rol of this betrokkeneType stores its identificatie of size characters; the zaken filter finds only the zaak."""
    unique = (
        random_kvk_nummer()
        if betrokkene_type in {"vestiging", "niet_natuurlijk_persoon"}
        else f"{registry.tagged(betrokkene_type)}-{secrets.token_hex(32)}"
    )
    nummer = unique[:size]
    zaak = make_zaak(openzaak, registry, parts.zaaktype)
    make_rol(openzaak, registry, zaak, parts.roltypen[generiek], betrokkene_type, "", **{key: nummer, **extra})
    found = openzaak.list(f"{ZAKEN}/zaken", {f"rol__betrokkeneIdentificatie__{filter_key}": nummer})
    assert urls(found) == {str(zaak["url"])}


@pytest.mark.source(
    "external OneGround/ZGW-APIs-postman-tests ZGW features, ZRC rollen",
    "A rol's contactpersoonRol without naam is refused.",
)
@pytest.mark.parametrize(
    "contactpersoon",
    [
        pytest.param({"emailadres": "cp@example.invalid", "naam": None}, id="naam-null"),
        pytest.param({"emailadres": "cp@example.invalid"}, id="no-naam"),
    ],
)
@pytest.mark.scenario("""
    Given a zaak in Open Zaak
    When a vestiging is added as initiator with a contactpersoon without a name
    Then Open Zaak refuses the rol and names the contactpersoon's name
    And with a name the rol is stored
""")
def test_contactpersoon_of_a_rol_needs_a_naam(
    openzaak: ApiClient, registry: ResourceRegistry, parts: ZaaktypeParts, contactpersoon: dict[str, object]
) -> None:
    """POST of a rol whose contactpersoonRol has no naam answers 400 naming contactpersoonRol.naam."""
    zaak = make_zaak(openzaak, registry, parts.zaaktype)
    initiator = parts.roltypen["initiator"]
    body = rol_body(
        registry, zaak, initiator, "vestiging", vestigingsNummer=random_vestigingsnummer(), handelsnaam=["ptest"]
    )
    refused = openzaak.request("POST", f"{ZAKEN}/rollen", 400, json={**body, "contactpersoonRol": contactpersoon})
    assert "contactpersoonRol.naam" in invalid_names(refused), refused.text
    rol = openzaak.post(f"{ZAKEN}/rollen", {**body, "contactpersoonRol": {**contactpersoon, "naam": "ptest"}})
    assert section(rol, "contactpersoonRol")["naam"] == "ptest"
