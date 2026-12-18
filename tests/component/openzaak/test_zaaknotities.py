"""Open Zaak zaaknotities (Zaken API 1.7, experimental in Open Zaak 1.31): create, change, filter, validation, rights."""

from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from podiumd_tests.json_data import entries
from podiumd_tests.responses import REFUSED
from podiumd_tests.responses import invalid_names
from podiumd_tests.seed.openzaak import ZAKEN
from podiumd_tests.seed.openzaak import make_zaak

if TYPE_CHECKING:
    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [pytest.mark.component, pytest.mark.requires("openzaak")]

NOTITIES = f"{ZAKEN}/zaaknotities"
# The longest onderwerp the API takes.
ONDERWERP_MAX = 255
SOURCE = "external OneGround/ZGW-APIs-postman-tests ZGW features, ZRC 1.7 zaaknotities"


def _notitie(zaak: JsonObject, registry: ResourceRegistry, **fields: object) -> dict[str, object]:
    return {
        "gerelateerdAan": zaak["url"],
        "onderwerp": registry.tagged("notitie"),
        "tekst": "podiumd-tests",
        "notitieType": "intern",
        "status": "concept",
        **fields,
    }


@pytest.mark.source(SOURCE, "A zaaknotitie is created, read, changed while concept and found by its zaak and status.")
@pytest.mark.source(SOURCE, "A definitief zaaknotitie can no longer be changed by PUT or PATCH.")
@pytest.mark.scenario("""
    Given a zaak in Open Zaak
    When a concept notitie is added to it
    Then it reads back with its onderwerp, tekst, type and status
    And the zaak's notities with status concept list it
    When its tekst is changed and it is made definitief
    Then it holds the new tekst and is definitief
    And a later change by PATCH or PUT is refused
""")
def test_zaaknotitie_changes_until_it_is_definitief(
    openzaak: ApiClient, registry: ResourceRegistry, test_zaaktype: JsonObject
) -> None:
    """A concept zaaknotitie accepts changes; once definitief, PATCH and PUT are refused."""
    zaak = make_zaak(openzaak, registry, str(test_zaaktype["url"]))
    body = _notitie(zaak, registry)
    notitie = openzaak.post(NOTITIES, body)
    url = str(notitie["url"])
    assert {key: openzaak.get(url).get(key) for key in body} == body
    listed = openzaak.get(NOTITIES, {"gerelateerdAan": str(zaak["url"]), "status": "concept"})
    assert [found["url"] for found in entries(listed["results"])] == [url]
    final = openzaak.patch(url, {"tekst": "podiumd-tests definitief", "status": "definitief"})
    assert (final["tekst"], final["status"]) == ("podiumd-tests definitief", "definitief")
    openzaak.request("PATCH", url, HTTPStatus.BAD_REQUEST, json={"tekst": "changed"})
    openzaak.request("PUT", url, HTTPStatus.BAD_REQUEST, json={**body, "tekst": "changed", "status": "definitief"})
    assert openzaak.get(url)["tekst"] == "podiumd-tests definitief"


@pytest.mark.source(
    SOURCE, "A zaaknotitie with a too long onderwerp, an unknown type or status, or no zaak is refused."
)
@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("onderwerp", "x" * (ONDERWERP_MAX + 1)),
        ("notitieType", "geheim"),
        ("status", "gepubliceerd"),
        ("gerelateerdAan", f"{ZAKEN}/zaken/00000000-0000-0000-0000-000000000000"),
    ],
    ids=["onderwerp-too-long", "notitietype", "status", "gerelateerdaan"],
)
@pytest.mark.scenario("""
    Given a zaak in Open Zaak
    When a notitie is added with a too long onderwerp, an unknown type or status, or a zaak that does not exist
    Then Open Zaak refuses it and names the field
""")
def test_invalid_zaaknotitie_is_refused(  # fixtures and parameters
    openzaak: ApiClient, registry: ResourceRegistry, test_zaaktype: JsonObject, field: str, value: str
) -> None:
    """Open Zaak answers 400 naming the field for an invalid onderwerp, notitieType, status or gerelateerdAan."""
    zaak = make_zaak(openzaak, registry, str(test_zaaktype["url"]))
    response = openzaak.request(
        "POST", NOTITIES, HTTPStatus.BAD_REQUEST, json=_notitie(zaak, registry, **{field: value})
    )
    assert field in invalid_names(response)


@pytest.mark.source(SOURCE, "A client without zaken scopes may not list or add zaaknotities.")
@pytest.mark.scenario("""
    Given an API client that Open Zaak knows, without autorisaties
    When it lists the zaaknotities and adds one to a zaak
    Then the list is refused or empty
    And adding the notitie is refused
""")
def test_client_without_autorisaties_has_no_zaaknotities(
    openzaak: ApiClient, openzaak_noauth: ApiClient, registry: ResourceRegistry, test_zaaktype: JsonObject
) -> None:
    """A known client without autorisaties sees no zaaknotities and cannot add one."""
    zaak = make_zaak(openzaak, registry, str(test_zaaktype["url"]))
    openzaak.post(NOTITIES, _notitie(zaak, registry))
    response = openzaak_noauth.request("GET", NOTITIES, HTTPStatus.OK, *REFUSED)
    if response.status_code == HTTPStatus.OK:
        assert response.json()["results"] == []
    openzaak_noauth.request("POST", NOTITIES, HTTPStatus.FORBIDDEN, json=_notitie(zaak, registry))
