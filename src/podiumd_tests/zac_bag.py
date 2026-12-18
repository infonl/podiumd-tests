"""ZAC's BAG objects and locatie of a zaak."""

from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import cast

from podiumd_tests.responses import expect_status
from podiumd_tests.responses import get_entries

if TYPE_CHECKING:
    import requests

    from podiumd_tests.json_data import JsonObject


def bag_object(http: requests.Session, zac_url: str, soort: str, identificatie: str) -> JsonObject:
    """ZAC's view of the BAG object of this soort (ADRES, PAND, ...), as a new zaak takes it in bagObjecten."""
    response = http.get(f"{zac_url}/rest/bag/{soort}/{identificatie}")
    return cast("JsonObject", expect_status(response, HTTPStatus.OK).json())


def zaak_bag_objecten(http: requests.Session, zac_url: str, zaak: JsonObject) -> list[JsonObject]:
    """Return the BAG objects linked to the zaak, each under zaakobject."""
    return get_entries(http, f"{zac_url}/rest/bag/zaak/{zaak['uuid']}")


def koppel_bag_object(http: requests.Session, zac_url: str, zaak: JsonObject, bag: JsonObject) -> requests.Response:
    """Link the BAG object (bag_object) to the zaak; ZAC links one only once. ZAC's answer."""
    return http.post(f"{zac_url}/rest/bag", json={"zaakUuid": zaak["uuid"], "zaakobject": bag})


def ontkoppel_bag_object(
    http: requests.Session, zac_url: str, zaak: JsonObject, linked: JsonObject, reden: str
) -> requests.Response:
    """Unlink a BAG object of zaak_bag_objecten from the zaak, with the reden; ZAC's answer."""
    body = {**linked, "zaakUuid": zaak["uuid"], "redenWijzigen": reden}
    return http.delete(f"{zac_url}/rest/bag", json=body)


# The Dam in Amsterdam as ZAC's locatie of a zaak.
DAM = {"type": "POINT", "point": {"latitude": 52.37, "longitude": 4.89}}


def zaaklocatie(
    http: requests.Session, zac_url: str, zaak: JsonObject, geometrie: JsonObject | None, reden: str
) -> requests.Response:
    """Set the zaak's locatie to the RestGeometry, or remove it with None, with the reden; ZAC's answer."""
    body = {"geometrie": geometrie, "reden": reden}
    return http.patch(f"{zac_url}/rest/zaken/{zaak['uuid']}/zaaklocatie", json=body)
