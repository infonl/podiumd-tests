"""Objecten's data_attr(s) filters and JSON schema formats, on a run-tagged objecttype of its own."""

from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from podiumd_tests.bootstrap.names import OBJECTEN_STORE_KEY
from podiumd_tests.json_data import entries
from podiumd_tests.json_data import section
from podiumd_tests.responses import invalid_codes
from podiumd_tests.seed.objecten import make_granted_objecttype
from podiumd_tests.seed.objecten import make_object
from podiumd_tests.seed.objecten import objecttype_url
from podiumd_tests.seed.openzaak import today

if TYPE_CHECKING:
    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [pytest.mark.component, pytest.mark.requires("objecten", "objecttypen", "cluster")]

UPSTREAM = "upstream maykinmedia/open-object src/objects/tests/v2"
SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "properties": {
        "naam": {"type": "string"},
        "diameter": {"type": "number"},
        "plantDate": {"type": "string", "format": "date"},
        "adres": {"type": "object", "properties": {"straat": {"type": "string"}}},
        "mail": {"type": "string", "format": "email"},
    },
}
TREES = [
    {"naam": "eik", "diameter": 30, "plantDate": "2020-04-12", "adres": {"straat": "Dorpsstraat, oost"}},
    {"naam": "beuk", "diameter": 45, "plantDate": "2021-06-01", "adres": {"straat": "Kerkweg"}},
]
# (data_attr values, data_attrs value) per query, and the names it finds
QUERIES = [
    ((), "naam__exact__eik", ["eik"]),
    ((), "diameter__exact__45", ["beuk"]),
    ((), "diameter__lt__40", ["eik"]),
    ((), "diameter__gte__30", ["beuk", "eik"]),
    ((), "plantDate__lte__2020-12-31", ["eik"]),
    ((), "plantDate__gt__2020-12-31", ["beuk"]),
    ((), "adres__straat__exact__Kerkweg", ["beuk"]),
    ((), "naam__icontains__EI", ["eik"]),
    ((), "naam__in__eik|beuk", ["beuk", "eik"]),
    ((), "diameter__exact__30,naam__exact__eik", ["eik"]),
    ((), "diameter__exact__30,naam__exact__beuk", []),
    (("adres__straat__icontains__Dorpsstraat, oost",), "", ["eik"]),
    (("adres__straat__icontains__straat, o", "naam__icontains__ei"), "", ["eik"]),
]


@pytest.fixture(name="tree_type")
def fixture_tree_type(podiumd_env: Environment, registry: ResourceRegistry) -> str:
    """The URL of a run-tagged objecttype of SCHEMA that the suite's Objecten token may write."""
    token = podiumd_env.credentials.get(OBJECTEN_STORE_KEY)
    return objecttype_url(podiumd_env, make_granted_objecttype(podiumd_env, registry, SCHEMA, [token]))


def found_names(objecten: ApiClient, tree_type: str, data_attr: tuple[str, ...], data_attrs: str) -> list[str]:
    """Return the sorted names of the objects of tree_type the filters find."""
    params = [("type", tree_type), *(("data_attr", value) for value in data_attr)]
    if data_attrs:
        params.append(("data_attrs", data_attrs))
    found = objecten.request("GET", "objects", HTTPStatus.OK, params=params).json()
    return sorted(str(section(section(o, "record"), "data")["naam"]) for o in entries(found.get("results")))


@pytest.mark.source(
    f"{UPSTREAM}/test_filters.py",
    "test_filter_exact_string/_number/_date, test_filter_lt, test_filter_lte_date, test_filter_nested_attr,"
    " test_filter_icontains_string, test_filter_in_string, test_filter_comma_separated,"
    " test_filter_icontains_string_with_comma, test_filter_two_icontains_with_comma, test_filter_invalid_operator,"
    " test_filter_invalid_param, test_filter_comma_separated_invalid, test_filter_exclude_old_records.",
)
@pytest.mark.scenario("""
    Given two objects of a new objecttype, eik and beuk, each with a naam, diameter, plant date and street
    When a client filters the objects on their data by text, number, date, nested street and lists of conditions
    Then each filter finds exactly the matching objects
    And a filter with an unknown operator or without value is refused
    When eik is renamed today
    Then a filter on its old naam no longer finds it
""")
def test_objects_are_filtered_on_their_data(objecten: ApiClient, tree_type: str, registry: ResourceRegistry) -> None:
    """Every QUERIES filter finds its names; invalid ones answer 400; a same-day change hides the earlier record."""
    created = [make_object(objecten, registry, tree_type, tree) for tree in TREES]
    found = {(attr, attrs): found_names(objecten, tree_type, attr, attrs) for attr, attrs, _ in QUERIES}
    assert found == {(attr, attrs): names for attr, attrs, names in QUERIES}
    for params in (
        {"data_attrs": "diameter__not__30"},
        {"data_attrs": "diameter__exact"},
        {"data_attr": "diameter__exact__30,naam__exact__eik"},
    ):
        refused = objecten.request("GET", "objects", HTTPStatus.BAD_REQUEST, params={"type": tree_type, **params})
        assert invalid_codes(refused)[0].startswith("invalid-data-attr"), params
    record = {"data": {"naam": "linde"}, "startAt": today()}
    objecten.patch(str(created[0]["url"]), {"record": record})
    assert found_names(objecten, tree_type, (), "naam__exact__eik") == []
    assert found_names(objecten, tree_type, (), "naam__exact__linde") == ["linde"]


@pytest.mark.source(
    "upstream maykinmedia/open-object CHANGELOG.rst",
    "4.2.0 (#731): a new objecttype checks the JSON schema format of its objects' data.",
)
@pytest.mark.scenario("""
    Given a new objecttype whose mail must be an e-mail address
    When a client creates an object with the mail geen-mail
    Then Objecten refuses it as invalid
""")
def test_new_objecttype_checks_the_format_of_its_data(objecten: ApiClient, tree_type: str) -> None:
    """A mail that is no e-mail address is refused with 400 on a new objecttype."""
    record = {"typeVersion": 1, "data": {"naam": "eik", "mail": "geen-mail"}, "startAt": today()}
    refused = objecten.request("POST", "objects", HTTPStatus.BAD_REQUEST, json={"type": tree_type, "record": record})
    assert invalid_codes(refused) == ["invalid-json-schema"]
