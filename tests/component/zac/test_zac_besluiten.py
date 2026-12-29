"""ZAC: besluiten on a zaak, as ZAC's REST API records, changes and withdraws them for the UI.

The besluittype is bootstrap's (step openzaak-zac-besluittype) on the estate's productaanvraag zaaktype; a besluit is
deleted before its zaak, which Open Zaak keeps otherwise.
"""

from __future__ import annotations

import dataclasses
import functools

from datetime import date
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from podiumd_tests.bootstrap import names
from podiumd_tests.defects import DefectSymptomError
from podiumd_tests.defects import symptom
from podiumd_tests.json_data import entries
from podiumd_tests.json_data import section
from podiumd_tests.responses import REFUSED
from podiumd_tests.responses import describe
from podiumd_tests.responses import expect_status
from podiumd_tests.seed.catalogi import make_concept_besluittype
from podiumd_tests.seed.openzaak import BESLUITEN
from podiumd_tests.seed.openzaak import delete_besluit
from podiumd_tests.seed.zac_zaaktype import ZAC_TYPES
from podiumd_tests.seed.zac_zaaktype import make_zac_zaaktype
from podiumd_tests.seed.zac_zaaktype import zac_as_admin
from podiumd_tests.zac import HEROPEND
from podiumd_tests.zac import MANUAL
from podiumd_tests.zac import afbreken
from podiumd_tests.zac import afhandelen
from podiumd_tests.zac import afronden_intake
from podiumd_tests.zac import besluittypen
from podiumd_tests.zac import clean_up_zaak
from podiumd_tests.zac import create_zaak
from podiumd_tests.zac import heropenen
from podiumd_tests.zac import read_zaak
from podiumd_tests.zac import recorded_besluit
from podiumd_tests.zac import vastleggen_besluit
from podiumd_tests.zac_documents import uploaded_document
from podiumd_tests.zac_search import wait_among_closed_zaken
from podiumd_tests.zac_search import zaak_zoekresultaat

if TYPE_CHECKING:
    from collections.abc import Callable

    import requests

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.registry import ResourceRegistry
    from podiumd_tests.seed.zac_zaaktype import ZaakCatalogus

pytestmark = [
    pytest.mark.component,
    pytest.mark.requires("zac", "openzaak"),
    pytest.mark.source(
        "podiumd-tests",
        "ZAC team's regression scenarios before PodiumD 4.10 (docs/research/zac-scenario-gaps.md, zaak-lifecycle).",
    ),
]

BESLUITTYPE = f"{names.PREFIX}-zac-besluit"


@pytest.fixture(name="besluittype")
def fixture_besluittype(
    zac: requests.Session,
    urls: dict[str, str],
    need_bootstrap: Callable[..., None],
) -> Callable[[JsonObject], JsonObject]:
    """Return the bootstrap besluittype as ZAC offers it for a zaak; skips when ZAC does not offer it."""
    need_bootstrap("openzaak-zac-besluittype")

    def of(zaak: JsonObject) -> JsonObject:
        found = [item for item in besluittypen(zac, urls["zac"], zaak) if item.get("naam") == BESLUITTYPE]
        if not found:
            pytest.skip(f"ZAC offers no besluittype {BESLUITTYPE}: allow it with profile setting zac_besluittype")
        return found[0]

    return of


@pytest.fixture(name="in_behandeling")
def fixture_in_behandeling(
    zac: requests.Session, urls: dict[str, str], zac_zaak: Callable[..., JsonObject]
) -> Callable[[], JsonObject]:
    """Start a zaak in ZAC and finish its intake as ontvankelijk: a besluit can be recorded from In behandeling."""

    def start() -> JsonObject:
        zaak = zac_zaak()
        afronden_intake(zac, urls["zac"], zaak)
        return zaak

    return start


@pytest.fixture(name="besluit")
def fixture_besluit(
    zac: requests.Session,
    urls: dict[str, str],
    besluittype: Callable[[JsonObject], JsonObject],
    openzaak_productaanvraag: ApiClient,
    registry: ResourceRegistry,
) -> Callable[..., JsonObject]:
    """Record a besluit on a zaak in ZAC, valid from today; cleanup deletes it before the zaak."""

    def record(zaak: JsonObject, **fields: object) -> JsonObject:
        return recorded_besluit(zac, urls["zac"], openzaak_productaanvraag, registry, zaak, besluittype(zaak), **fields)

    return record


def _besluiten(zac: requests.Session, zac_url: str, zaak: JsonObject) -> list[JsonObject]:
    return entries(
        expect_status(zac.get(f"{zac_url}/rest/zaken/besluit/zaakUuid/{zaak['uuid']}"), HTTPStatus.OK).json()
    )


def _documenten(zac: requests.Session, zac_url: str, zaak: JsonObject, created: JsonObject) -> list[object]:
    """The uuids of the documents the besluit lists, as ZAC lists the zaak's besluiten."""
    listed = next(item for item in _besluiten(zac, zac_url, zaak) if item["uuid"] == created["uuid"])
    return [item.get("uuid") for item in entries(listed.get("informatieobjecten"))]


def _afhandelen(zac: requests.Session, zac_url: str, zaak: JsonObject) -> None:
    expect_status(afhandelen(zac, zac_url, zaak), HTTPStatus.OK, HTTPStatus.NO_CONTENT)


@pytest.mark.scenario("""
    Given a new zaak in ZAC, in the intake
    When the behandelaar records a besluit
    Then ZAC refuses it
    When the intake is finished as ontvankelijk and the behandelaar records a besluit
    Then the zaak lists the besluit, and Open Zaak has it on the zaak
""")
def test_besluit_is_recorded_after_the_intake_only(
    zac: requests.Session,
    urls: dict[str, str],
    zac_zaak: Callable[..., JsonObject],
    besluittype: Callable[[JsonObject], JsonObject],
    besluit: Callable[..., JsonObject],
    openzaak_productaanvraag: ApiClient,
) -> None:
    """A besluit is refused during the intake, accepted In behandeling, and stored in Open Zaak on the zaak."""
    zaak = zac_zaak()
    today = date.today().isoformat()  # noqa: DTZ011  # ZAC's local date
    refused = vastleggen_besluit(zac, urls["zac"], zaak, besluittype(zaak), ingangsdatum=today)
    expect_status(refused, *REFUSED)

    afronden_intake(zac, urls["zac"], zaak)
    created = besluit(zaak)
    assert [item["uuid"] for item in _besluiten(zac, urls["zac"], zaak)] == [created["uuid"]]
    stored = openzaak_productaanvraag.get(f"{urls['openzaak']}/{BESLUITEN}/besluiten/{created['uuid']}")
    assert str(stored["zaak"]).endswith(f"/zaken/{zaak['uuid']}")


@pytest.mark.scenario("""
    Given a zaak in behandeling in ZAC
    When the behandelaar records a besluit without ingangsdatum
    Then ZAC refuses it
""")
def test_besluit_without_ingangsdatum_is_refused(
    zac: requests.Session,
    urls: dict[str, str],
    in_behandeling: Callable[[], JsonObject],
    besluittype: Callable[[JsonObject], JsonObject],
) -> None:
    """A besluit without ingangsdatum answers 400."""
    zaak = in_behandeling()
    response = vastleggen_besluit(zac, urls["zac"], zaak, besluittype(zaak), toelichting="podiumd-tests")
    expect_status(response, HTTPStatus.BAD_REQUEST)
    assert _besluiten(zac, urls["zac"], zaak) == []


@pytest.mark.scenario("""
    Given a zaak in behandeling whose besluittype has no publicatie
    When the behandelaar records a besluit with a publicatiedatum and an uiterlijke reactiedatum
    Then ZAC refuses it
""")
def test_besluit_without_publicatie_refuses_publicatie_dates(
    zac: requests.Session,
    urls: dict[str, str],
    in_behandeling: Callable[[], JsonObject],
    besluittype: Callable[[JsonObject], JsonObject],
) -> None:
    """publicationDate and lastResponseDate answer 400 for a besluittype with publicatieIndicatie false."""
    zaak = in_behandeling()
    gekozen = besluittype(zaak)
    if section(gekozen, "publication").get("enabled"):
        pytest.skip(f"besluittype {BESLUITTYPE} has publicatie")
    today = date.today().isoformat()  # noqa: DTZ011  # ZAC's local date
    dates = {"ingangsdatum": today, "publicationDate": today, "lastResponseDate": today}
    refused = vastleggen_besluit(zac, urls["zac"], zaak, gekozen, **dates)
    assert refused.status_code == HTTPStatus.BAD_REQUEST, describe(refused)
    assert _besluiten(zac, urls["zac"], zaak) == []


@pytest.mark.scenario("""
    Given a besluit with a vervaldatum on a zaak in behandeling
    When the behandelaar changes it without the vervaldatum, with a reden
    Then Open Zaak's besluit has no vervaldatum
""")
def test_cleared_vervaldatum_stays_cleared(
    zac: requests.Session,
    urls: dict[str, str],
    in_behandeling: Callable[[], JsonObject],
    besluit: Callable[..., JsonObject],
    openzaak_productaanvraag: ApiClient,
) -> None:
    """PUT besluit without vervaldatum clears it in Open Zaak."""
    zaak = in_behandeling()
    later = (date.today() + timedelta(days=30)).isoformat()  # noqa: DTZ011  # ZAC's local date
    created = besluit(zaak, vervaldatum=later)
    change = {"besluitUuid": created["uuid"], "ingangsdatum": created["ingangsdatum"], "reden": "podiumd-tests"}
    expect_status(zac.put(f"{urls['zac']}/rest/zaken/besluit", json=change), HTTPStatus.OK)
    stored = openzaak_productaanvraag.get(f"{urls['openzaak']}/{BESLUITEN}/besluiten/{created['uuid']}")
    assert stored["vervaldatum"] is None


@pytest.mark.scenario("""
    Given a besluit on a zaak in behandeling
    When the behandelaar changes its toelichting without a reden
    Then ZAC refuses it
    When the behandelaar changes it with a reden
    Then the besluit has the new toelichting
    And the besluit's historie shows the change with the old value, the new value and the reden
""")
def test_besluit_wijzigen_needs_a_reden_and_is_in_the_historie(
    zac: requests.Session,
    urls: dict[str, str],
    in_behandeling: Callable[[], JsonObject],
    besluit: Callable[..., JsonObject],
) -> None:
    """PUT besluit needs a reden; the change and its reden are in the besluit's historie."""
    zaak = in_behandeling()
    created = besluit(zaak, toelichting="eerst")
    change = {"besluitUuid": created["uuid"], "ingangsdatum": created["ingangsdatum"], "toelichting": "daarna"}
    expect_status(zac.put(f"{urls['zac']}/rest/zaken/besluit", json=change), HTTPStatus.BAD_REQUEST)

    changed = zac.put(f"{urls['zac']}/rest/zaken/besluit", json={**change, "reden": "podiumd-tests wijziging"})
    assert expect_status(changed, HTTPStatus.OK).json()["toelichting"] == "daarna"
    historie = expect_status(zac.get(f"{urls['zac']}/rest/zaken/besluit/{created['uuid']}/historie"), HTTPStatus.OK)
    gewijzigd = [line for line in entries(historie.json()) if line.get("actie") == "GEWIJZIGD"]
    assert [(line.get("oudeWaarde"), line.get("nieuweWaarde"), line.get("toelichting")) for line in gewijzigd] == [
        ("eerst", "daarna", "podiumd-tests wijziging")
    ]


@pytest.mark.scenario("""
    Given a besluit on a zaak in behandeling
    When the behandelaar withdraws it without a reden
    Then ZAC refuses it
    When the behandelaar withdraws it with a reden, on behalf of the overheid
    Then ZAC shows the besluit as ingetrokken
    And Open Zaak has its vervaldatum and vervalreden
""")
def test_besluit_intrekken_needs_a_reden(
    zac: requests.Session,
    urls: dict[str, str],
    in_behandeling: Callable[[], JsonObject],
    besluit: Callable[..., JsonObject],
    openzaak_productaanvraag: ApiClient,
) -> None:
    """Intrekken needs a reden and sets vervaldatum and vervalreden ingetrokken_overheid."""
    zaak = in_behandeling()
    created = besluit(zaak)
    today = date.today().isoformat()  # noqa: DTZ011  # ZAC's local date
    body = {"besluitUuid": created["uuid"], "vervaldatum": today, "vervalreden": "ingetrokken_overheid"}
    intrekken = f"{urls['zac']}/rest/zaken/besluit/intrekken"
    expect_status(zac.put(intrekken, json={**body, "reden": ""}), HTTPStatus.BAD_REQUEST)

    withdrawn = expect_status(zac.put(intrekken, json={**body, "reden": "podiumd-tests"}), HTTPStatus.OK).json()
    assert withdrawn["isIngetrokken"] is True
    stored = openzaak_productaanvraag.get(f"{urls['openzaak']}/{BESLUITEN}/besluiten/{created['uuid']}")
    assert (stored["vervaldatum"], stored["vervalreden"]) == (today, "ingetrokken_overheid")


@pytest.mark.source(
    "ZAC src/e2e/bdd/@zaak/@cmmn/zaak-afronden.feature",
    "A behandelaar records a besluit with its document and closes the zaak; it is among the afgehandelde zaken"
    " (journey J7).",
)
@pytest.mark.scenario("""
    Given a zaak in behandeling with a document
    When the behandelaar records a besluit with that document
    Then the besluit lists the document
    When the behandelaar afhandelt the zaak
    Then the list Afgehandelde zaken shows the zaak with its resultaat
    When a recordmanager heropent the zaak
    Then the zaak is Heropend and still lists the besluit
    And the behandelaar can record another besluit
""")
def test_zaak_with_a_besluit_is_afgehandeld_and_heropend(
    zac: requests.Session,
    urls: dict[str, str],
    in_behandeling: Callable[[], JsonObject],
    besluit: Callable[..., JsonObject],
    registry: ResourceRegistry,
) -> None:
    """A zaak with a besluit and its document is afgehandeld into the closed zaken, and heropend; in Heropend a besluit
    can be recorded."""
    zaak = in_behandeling()
    document = uploaded_document(zac, urls["zac"], zaak, registry)
    eerste = besluit(zaak, informatieobjecten=[document["uuid"]])
    assert _documenten(zac, urls["zac"], zaak, eerste) == [document["uuid"]]
    _afhandelen(zac, urls["zac"], zaak)
    closed = read_zaak(zac, urls["zac"], str(zaak["uuid"]))
    assert closed["isOpen"] is False
    wait_among_closed_zaken(zac, urls["zac"], zaak)
    shown = zaak_zoekresultaat(zac, urls["zac"], zaak, alleenAfgeslotenZaken=True) or {}
    resultaattype = section(section(closed, "resultaat"), "resultaattype")
    assert shown.get("resultaattypeOmschrijving") == resultaattype.get("naam"), shown
    expect_status(heropenen(zac, urls["zac"], zaak), HTTPStatus.OK, HTTPStatus.NO_CONTENT)
    assert section(read_zaak(zac, urls["zac"], str(zaak["uuid"])), "status").get("naam") == HEROPEND

    tweede = besluit(zaak)
    assert {item["uuid"] for item in _besluiten(zac, urls["zac"], zaak)} == {eerste["uuid"], tweede["uuid"]}


def _zaak_with_a_besluittype_without_documenttypen(
    podiumd_env: Environment,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    test_zaaktype: JsonObject,
    zaak_catalogus: ZaakCatalogus,
) -> tuple[requests.Session, JsonObject]:
    """Start a zaak in behandeling of a throwaway zaaktype whose besluittype allows none of its documenttypen.

    Returns a session from after the grant of the zaaktype, and the zaak; cleanup deletes the zaak.
    """
    besluittype = make_concept_besluittype(podiumd_env, openzaak, registry, zaak_catalogus.url)
    parameters = make_zac_zaaktype(
        podiumd_env,
        openzaak,
        registry,
        test_zaaktype,
        catalogus=zaak_catalogus.url,
        types=dataclasses.replace(ZAC_TYPES, besluittypen=(str(besluittype["url"]),)),
    )
    admin, zac_url = zac_as_admin(podiumd_env), podiumd_env.profile.urls["zac"]
    zaak = create_zaak(admin, zac_url, parameters, omschrijving=registry.tagged("besluit-documenttype"))
    clean_up_zaak(admin, zac_url, openzaak, registry, zaak)
    afronden_intake(admin, zac_url, zaak)
    return admin, zaak


@pytest.mark.xfail(
    strict=True,
    raises=DefectSymptomError,
    reason="[zac-62] ZAC 5.13.0 creates the besluit before Open Zaak refuses its document, and keeps it; not yet "
    "reported upstream",
)
@pytest.mark.source(
    "ZAC src/e2e/bdd/@zaak/@cmmn/zaak-afronden.feature",
    "A behandelaar records a besluit and links the document of the zaak.",
)
@pytest.mark.source(MANUAL, "Besluit: only documenttypen the besluittype allows are offered.")
@pytest.mark.requires("pabc", "cluster")
@pytest.mark.scenario("""
    Given a zaak in behandeling with a document
    When the behandelaar records a besluit with that document
    Then the besluit lists the document
    Given a zaak in behandeling with a document whose type its besluittype does not allow
    When the behandelaar records a besluit with that document
    Then ZAC refuses it and the zaak has no besluit
""")
def test_besluit_links_a_document_of_the_zaak(  # two zaken, one of a throwaway zaaktype
    podiumd_env: Environment,
    zac: requests.Session,
    urls: dict[str, str],
    openzaak: ApiClient,
    test_zaaktype: JsonObject,
    zaak_catalogus: ZaakCatalogus,
    in_behandeling: Callable[[], JsonObject],
    besluit: Callable[..., JsonObject],
    registry: ResourceRegistry,
) -> None:
    """A besluit recorded with informatieobjecten lists that document; Open Zaak refuses a document of a type the
    besluittype lacks."""
    zaak = in_behandeling()
    document = uploaded_document(zac, urls["zac"], zaak, registry)
    created = besluit(zaak, informatieobjecten=[document["uuid"]])
    assert _documenten(zac, urls["zac"], zaak, created) == [document["uuid"]]

    admin, zaak = _zaak_with_a_besluittype_without_documenttypen(
        podiumd_env, openzaak, registry, test_zaaktype, zaak_catalogus
    )
    document = uploaded_document(admin, urls["zac"], zaak, registry)
    besluittype = besluittypen(admin, urls["zac"], zaak)[0]
    vandaag = date.today().isoformat()  # noqa: DTZ011  # ZAC's local date
    response = vastleggen_besluit(
        admin, urls["zac"], zaak, besluittype, ingangsdatum=vandaag, informatieobjecten=[document["uuid"]]
    )
    left = _besluiten(admin, urls["zac"], zaak)
    for found in left:
        registry.add(
            f"besluit {found.get('identificatie')}", functools.partial(delete_besluit, openzaak, str(found["url"]))
        )
    assert (response.status_code, response.json().get("message")) == (
        HTTPStatus.BAD_REQUEST,
        "msg.error.validation.zgw",
    ), describe(response)
    with symptom():
        assert [item.get("identificatie") for item in left] == []


@pytest.mark.xfail(
    strict=True,
    reason="[zac-10] ZAC 5.9.1 afbreekt a zaak with a besluit: its guard checks zaak.resultaat, not the besluiten; "
    "not yet reported upstream",
)
@pytest.mark.scenario("""
    Given a besluit on a zaak in behandeling
    When the behandelaar breaks the zaak off
    Then ZAC refuses it, and the zaak stays open
""")
def test_zaak_with_a_besluit_cannot_be_afgebroken(
    zac: requests.Session,
    urls: dict[str, str],
    in_behandeling: Callable[[], JsonObject],
    besluit: Callable[..., JsonObject],
) -> None:
    """Afbreken of a zaak with a besluit is refused."""
    zaak = in_behandeling()
    besluit(zaak)
    afgebroken = afbreken(zac, urls["zac"], zaak)
    assert afgebroken.status_code >= HTTPStatus.BAD_REQUEST, f"afbreken answered {afgebroken.status_code}"
    assert read_zaak(zac, urls["zac"], str(zaak["uuid"]))["isOpen"] is True
