"""Referentielijsten: a read-only API of tabellen and their items, open to everyone."""

from __future__ import annotations

from datetime import UTC
from datetime import datetime
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from podiumd_tests.clients.api import ApiClient
from podiumd_tests.json_data import entries
from podiumd_tests.responses import describe
from podiumd_tests.responses import expect_status
from podiumd_tests.seed.referentielijsten import make_tabel

if TYPE_CHECKING:
    import requests

    from podiumd_tests.environment import Environment
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [
    pytest.mark.component,
    pytest.mark.requires("referentielijsten"),
    pytest.mark.source(
        "podiumd-tests",
        "Referentielijsten is a read-only API: it refuses writes and lists a tabel with exactly its items.",
    ),
]

UPSTREAM = "upstream maykinmedia/referentielijsten src/referentielijsten/api/tests"


def moment(days: int) -> str:
    """Return now plus days, as ISO date-time."""
    return (datetime.now(UTC) + timedelta(days=days)).isoformat()


def codes(http: requests.Session, url: str, **query: str) -> list[str]:
    """Return the codes of the first page of a list, in its order."""
    found = expect_status(http.get(url, params=query), HTTPStatus.OK).json()
    return [str(t["code"]) for t in entries(found.get("results"))]


@pytest.mark.scenario("""
    When a client creates a tabel through the Referentielijsten API
    Then Referentielijsten refuses the request
""")
def test_api_cannot_be_written(http: requests.Session, urls: dict[str, str]) -> None:
    """Tabellen are maintained in the admin: the API refuses a new tabel."""
    response = http.post(f"{urls['referentielijsten']}/api/v1/tabellen", json={"code": "ptest", "naam": "ptest"})
    assert response.status_code in {HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN, HTTPStatus.METHOD_NOT_ALLOWED}, (
        describe(response)
    )


@pytest.mark.requires("cluster")
@pytest.mark.source(
    f"{UPSTREAM}/test_items.py",
    "test_items_with_tabel_code, test_items_is_geldig: a tabel's items, newest first; isGeldig splits them on dates.",
)
@pytest.mark.source(
    f"{UPSTREAM}/test_tabellen.py",
    "test_tabellen_with_code, test_tabellen_is_geldig, test_tabellen_is_not_geldig: isGeldig on einddatum.",
)
@pytest.mark.scenario("""
    Given a tabel with an item without dates, an item valid since now, one valid from next month and one ended yesterday
    And a second tabel that ended yesterday
    When a client lists the tabellen and the first tabel's items through the API
    Then the tabellen include the first tabel, as valid, and the second as no longer valid
    And the first tabel has exactly its own items, newest first
    And only the item without dates and the one valid since now are valid
""")
def test_items_of_a_tabel_are_listed(
    http: requests.Session, urls: dict[str, str], podiumd_env: Environment, registry: ResourceRegistry
) -> None:
    """A tabel made in the admin (here: through Django) shows in the API; isGeldig follows the dates."""
    code, ended = registry.tagged("tabel-geldig"), registry.tagged("tabel-oud")
    items = [
        {"code": "ja", "naam": "Ja"},
        {"code": "nee", "naam": "Nee", "begindatum": None},
        {"code": "later", "naam": "Later", "begindatum": moment(30)},
        {"code": "oud", "naam": "Oud", "einddatum": moment(-1)},
    ]
    make_tabel(podiumd_env, registry, code, items)
    make_tabel(podiumd_env, registry, ended, [{"code": "ja", "naam": "Ja"}], einddatum=moment(-1))
    api = f"{urls['referentielijsten']}/api/v1"
    tabellen = f"{api}/tabellen"
    assert codes(http, tabellen, code=code) == [code]
    assert (codes(http, tabellen, code=code, isGeldig="true"), codes(http, tabellen, code=code, isGeldig="false")) == (
        [code],
        [],
    )
    assert (
        codes(http, tabellen, code=ended, isGeldig="true"),
        codes(http, tabellen, code=ended, isGeldig="false"),
    ) == (
        [],
        [ended],
    )
    items_url = f"{api}/items"
    assert codes(http, items_url, tabel__code=code) == [str(i["code"]) for i in reversed(items)]
    assert sorted(codes(http, items_url, tabel__code=code, isGeldig="true")) == ["ja", "nee"]
    assert sorted(codes(http, items_url, tabel__code=code, isGeldig="false")) == ["later", "oud"]


@pytest.mark.source(
    f"{UPSTREAM}/test_items.py",
    "test_items_with_no_tabel_code, test_items_with_none_existing_tabel_code.",
)
@pytest.mark.scenario("""
    When a client lists items without naming a tabel
    Then Referentielijsten refuses it and names the missing tabel code
    When a client lists the items of a tabel that does not exist
    Then the list is empty
""")
def test_items_need_a_tabel_code(http: requests.Session, urls: dict[str, str], run_tag: str) -> None:
    """Items without tabel__code answer 400 naming tabel__code; an unknown code an empty list."""
    items_url = f"{urls['referentielijsten']}/api/v1/items"
    refused = expect_status(http.get(items_url), HTTPStatus.BAD_REQUEST).json()
    assert [(p["name"], p["code"]) for p in entries(refused.get("invalidParams"))] == [("tabel__code", "required")]
    assert codes(http, items_url, tabel__code=f"{run_tag}-onbekend") == []


@pytest.mark.requires("cluster")
@pytest.mark.source(
    "upstream maykinmedia/referentielijsten src/referentielijsten/conf/api.py",
    "Pages of 100 items by default; pageSize sets up to 500.",
)
@pytest.mark.scenario("""
    Given a tabel with 120 items, each with aanvullende gegevens
    When a client reads the tabel's items
    Then the first page has 100 items, and a page of 500 has all 120
    And the pages together give every item once, with its aanvullende gegevens
""")
def test_items_are_paged(
    http: requests.Session, urls: dict[str, str], podiumd_env: Environment, registry: ResourceRegistry
) -> None:
    """120 items: a first page of 100, all with pageSize 500, and each once across the pages."""
    code = registry.tagged("tabel-pagina")
    items = [{"code": f"i{n:03}", "naam": f"Item {n}", "aanvullende_gegevens": {"nummer": n}} for n in range(120)]
    make_tabel(podiumd_env, registry, code, items)
    items_url = f"{urls['referentielijsten']}/api/v1/items"
    assert len(codes(http, items_url, tabel__code=code)) == 100
    assert len(codes(http, items_url, tabel__code=code, pageSize="500")) == len(items)
    paged = ApiClient(http, items_url, {}).list(items_url, {"tabel__code": code})
    found = sorted((str(i["code"]), i["aanvullendeGegevens"]) for i in paged)
    assert found == sorted((str(i["code"]), i["aanvullende_gegevens"]) for i in items)
