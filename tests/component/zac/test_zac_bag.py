"""ZAC: the BAG objects and the locatie of a zaak; Open Zaak fetches each BAG URL to validate the zaakobject."""

from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from podiumd_tests.basisregistraties import BAG_DAM
from podiumd_tests.defects import DefectSymptomError
from podiumd_tests.defects import symptom
from podiumd_tests.json_data import entries
from podiumd_tests.json_data import section
from podiumd_tests.responses import describe
from podiumd_tests.responses import expect_status
from podiumd_tests.sources import regressietestscript
from podiumd_tests.zac import DAM
from podiumd_tests.zac import MANUAL
from podiumd_tests.zac import attempt_zaak
from podiumd_tests.zac import attribuut_historie
from podiumd_tests.zac import bag_object
from podiumd_tests.zac import clean_up_zaak
from podiumd_tests.zac import koppel_bag_object
from podiumd_tests.zac import ontkoppel_bag_object
from podiumd_tests.zac import read_zaak
from podiumd_tests.zac import start_zaak
from podiumd_tests.zac import wijzig_zaak
from podiumd_tests.zac import zaak_bag_objecten
from podiumd_tests.zac import zaak_body
from podiumd_tests.zac import zaaklocatie

if TYPE_CHECKING:
    from collections.abc import Callable

    import requests

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [pytest.mark.component, pytest.mark.requires("zac", "openzaak", "keycloak")]

ZAC_TEAM = pytest.mark.source(
    "podiumd-tests",
    "ZAC team's regression scenarios before PodiumD 4.10 (docs/research/zac-scenario-gaps.md, zaak-lifecycle).",
)
# DAM as Open Zaak's historie shows it.
DAM_WKT = "POINT(4.89 52.37)"
DOM = {"type": "POINT", "point": {"latitude": 52.09, "longitude": 5.12}}
DOM_WKT = "POINT(5.12 52.09)"

# A BAG URL on a host that never resolves (RFC 2606).
UNREACHABLE_BAG = "https://bag.example.invalid/adressen/0363200003761447"


@pytest.mark.tc("ZAC-011", "ZAC-013", "ZAC-023")
@pytest.mark.source(
    "podiumd-tests", "ZAC team's regression scenarios: a BAG object chosen when the zaak is created is linked to it."
)
@pytest.mark.scenario("""
    Given the adres Dam 1 in Amsterdam in the BAG
    When the behandelaar starts a zaak in ZAC with that adres as BAG object
    Then the zaak lists the adres among its BAG objects
""")
def test_new_zaak_links_the_chosen_bag_adres(
    zac: requests.Session,
    urls: dict[str, str],
    zac_parameters: JsonObject,
    openzaak_productaanvraag: ApiClient,
    registry: ResourceRegistry,
) -> None:
    """A BAG adres sent with a new zaak becomes its zaakobject.

    Open Zaak fetches the adres's URL from the BAG to validate the zaakobject.
    """
    adres = bag_object(zac, urls["zac"], "ADRES", BAG_DAM)
    body = zaak_body(zac_parameters, omschrijving=registry.tagged("zac-bag"))
    zaak = start_zaak(zac, urls["zac"], {**body, "bagObjecten": [adres]})
    clean_up_zaak(zac, urls["zac"], openzaak_productaanvraag, registry, zaak)
    linked = zaak_bag_objecten(zac, urls["zac"], zaak)
    assert [section(item, "zaakobject").get("identificatie") for item in linked] == [BAG_DAM]


@pytest.mark.source("podiumd-tests", "ZAC team's regression scenarios: a zaak ZAC refuses is not created.")
@pytest.mark.xfail(
    strict=True,
    reason="[zac-20] ZAC 5.9.1 creates a new zaak before its BAG objects and keeps it when Open Zaak refuses one; "
    "not yet reported upstream",
)
@pytest.mark.scenario("""
    Given a BAG adres whose address Open Zaak cannot fetch
    When the behandelaar starts a zaak in ZAC with that adres as BAG object
    Then ZAC refuses the zaak
    And Open Zaak has no zaak of it
""")
def test_refused_bag_object_leaves_no_zaak(
    zac: requests.Session,
    urls: dict[str, str],
    zac_parameters: JsonObject,
    openzaak_productaanvraag: ApiClient,
    registry: ResourceRegistry,
) -> None:
    """The new zaak is refused with 400 and Open Zaak has no zaak with its omschrijving."""
    adres = {**bag_object(zac, urls["zac"], "ADRES", BAG_DAM), "url": UNREACHABLE_BAG}
    body = {**zaak_body(zac_parameters, omschrijving=registry.tagged("zac-bag-onbereikbaar")), "bagObjecten": [adres]}
    refused, left = attempt_zaak(zac, urls["zac"], openzaak_productaanvraag, registry, body)
    assert refused.status_code == HTTPStatus.BAD_REQUEST, describe(refused)
    assert left == []


@pytest.mark.tc("ZAC-051", "ZAC-052", "ZAC-053")
@ZAC_TEAM
@pytest.mark.source(regressietestscript("ZAC"), "Locatie kan worden gewijzigd")
@pytest.mark.scenario("""
    Given a zaak in ZAC
    When the behandelaar sets its locatie to a point on the map, with a reden
    Then the zaak has that locatie
    When the behandelaar changes another field of the zaak
    Then the zaak keeps its locatie
    When the behandelaar sets the locatie to another point, with a reden
    Then the zaak has only the other point
    When the behandelaar removes the locatie with a reden
    Then the zaak has no locatie
    And the historie records the locatie set, changed and removed, each with its reden
""")
def test_locatie_is_set_kept_and_removed_with_a_reden(
    zac: requests.Session, urls: dict[str, str], zac_zaak: Callable[..., JsonObject]
) -> None:
    """PATCH zaaklocatie sets, replaces and clears zaakgeometrie; another edit keeps it; the historie has each reden."""
    zac_url, zaak = urls["zac"], zac_zaak()
    expect_status(zaaklocatie(zac, zac_url, zaak, DAM, "podiumd-tests gezet"), HTTPStatus.OK)
    assert read_zaak(zac, zac_url, str(zaak["uuid"])).get("zaakgeometrie") == DAM
    expect_status(wijzig_zaak(zac, zac_url, zaak, toelichting="podiumd-tests"), HTTPStatus.OK)
    assert read_zaak(zac, zac_url, str(zaak["uuid"])).get("zaakgeometrie") == DAM
    expect_status(zaaklocatie(zac, zac_url, zaak, DOM, "podiumd-tests gewijzigd"), HTTPStatus.OK)
    assert read_zaak(zac, zac_url, str(zaak["uuid"])).get("zaakgeometrie") == DOM
    expect_status(zaaklocatie(zac, zac_url, zaak, None, "podiumd-tests weg"), HTTPStatus.OK)
    assert read_zaak(zac, zac_url, str(zaak["uuid"])).get("zaakgeometrie") is None
    assert attribuut_historie(zac, zac_url, zaak, "zaakgeometrie") == [
        (DOM_WKT, None, "podiumd-tests weg"),
        (DAM_WKT, DOM_WKT, "podiumd-tests gewijzigd"),
        (None, DAM_WKT, "podiumd-tests gezet"),
    ]


def _part_of_dam(zac: requests.Session, zac_url: str, soort: str) -> str:
    """Return the identificatie of the BAG object of this soort that the adres Dam 1 belongs to."""
    adres = bag_object(zac, zac_url, "ADRES", BAG_DAM)
    parts = {"ADRES": adres, "PAND": entries(adres.get("panden"))[0]}
    parts |= {"NUMMERAANDUIDING": section(adres, "nummeraanduiding")}
    parts |= {"OPENBARE_RUIMTE": section(adres, "openbareRuimte"), "WOONPLAATS": section(adres, "woonplaats")}
    return str(parts[soort]["identificatie"])


@pytest.mark.tc("ZAC-012", "ZAC-049", "ZAC-050")
@ZAC_TEAM
@pytest.mark.source(MANUAL, "BAG-objecten: nummeraanduiding, openbare ruimte, woonplaats and pand are offered.")
@pytest.mark.parametrize(
    "soort",
    [
        "ADRES",
        "NUMMERAANDUIDING",
        # Non-strict: a BAG mock that needs no Accept-Crs (minikube's bag-mock) hides it.
        pytest.param(
            "PAND",
            marks=pytest.mark.xfail(
                strict=False,
                raises=DefectSymptomError,
                reason="[open-zaak-23] Open Zaak 1.31.1 validates a zaakobject's pand URL with a GET without"
                " Accept-Crs; the BAG answers 412, so linking a pand fails with 400; not yet reported upstream",
            ),
        ),
        "OPENBARE_RUIMTE",
        "WOONPLAATS",
    ],
)
@pytest.mark.scenario("""
    Given the adres Dam 1 in Amsterdam in the BAG, its nummeraanduiding, pand, openbare ruimte or woonplaats, and a zaak
    When the behandelaar links that BAG object to the zaak, twice
    Then the zaak lists it once among its BAG objects
    When the behandelaar unlinks it with a reden
    Then the zaak lists no BAG object
    And the historie records it linked once and unlinked with the reden
""")
def test_bag_object_is_linked_once_and_unlinked(
    zac: requests.Session, urls: dict[str, str], zac_zaak: Callable[..., JsonObject], soort: str
) -> None:
    """POST /rest/bag twice gives one zaakobject; DELETE with redenWijzigen removes it; the historie has both.

    Open Zaak fetches the BAG object's URL to validate the zaakobject.
    """
    zac_url, zaak = urls["zac"], zac_zaak()
    identificatie = _part_of_dam(zac, zac_url, soort)
    gekozen = bag_object(zac, zac_url, soort, identificatie)
    with symptom():
        expect_status(koppel_bag_object(zac, zac_url, zaak, gekozen), HTTPStatus.OK, HTTPStatus.NO_CONTENT)
    expect_status(koppel_bag_object(zac, zac_url, zaak, gekozen), HTTPStatus.OK, HTTPStatus.NO_CONTENT)
    linked = zaak_bag_objecten(zac, zac_url, zaak)
    assert [section(item, "zaakobject").get("identificatie") for item in linked] == [identificatie]
    unlinked = ontkoppel_bag_object(zac, zac_url, zaak, linked[0], "podiumd-tests")
    expect_status(unlinked, HTTPStatus.OK, HTTPStatus.NO_CONTENT)
    assert zaak_bag_objecten(zac, zac_url, zaak) == []
    # ZAC stores a nummeraanduiding as zaakobject of objectType overige, named in objectTypeOverige.
    label = "nummeraanduiding" if soort == "NUMMERAANDUIDING" else soort
    assert attribuut_historie(zac, zac_url, zaak, f"objecttype.{label}") == [
        (identificatie, None, "podiumd-tests"),
        (None, identificatie, ""),
    ]
