"""Objecten checks a record against its objecttype's JSON schema and keeps every record of an object.

Uses ITA's objecttype Afdeling (identificatie and naam required); the test's objects are run-tagged and deleted.
"""

from __future__ import annotations

import uuid

from datetime import date
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from podiumd_tests.bootstrap.bpmn import uuid_of
from podiumd_tests.bootstrap.names import OBJECTEN_STORE_KEY
from podiumd_tests.defects import symptom
from podiumd_tests.json_data import entries
from podiumd_tests.json_data import section
from podiumd_tests.json_data import strings
from podiumd_tests.responses import invalid_codes
from podiumd_tests.seed.objecten import make_granted_objecttype
from podiumd_tests.seed.objecten import make_object
from podiumd_tests.seed.objecten import objecttype_url
from podiumd_tests.seed.objecten import type_version
from podiumd_tests.seed.openzaak import today
from podiumd_tests.workloads import expect_defect

if TYPE_CHECKING:
    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [
    pytest.mark.component,
    pytest.mark.requires("objecten", "cluster"),
]
POSTMAN = "upstream maykinmedia/objects-api docs/api/_assets/objects-api.postman_collection.json"
UPSTREAM = "upstream maykinmedia/open-object src/objects/tests/v2"

OBJECTTYPE = "Afdeling"


@pytest.fixture(name="afdeling_type")
def fixture_afdeling_type(podiumd_env: Environment) -> str:
    """The URL Objecten knows objecttype Afdeling by."""
    return objecttype_url(podiumd_env, OBJECTTYPE)


def refusal_reasons(body: JsonObject) -> list[str]:
    """Return the field and reason of each error of an Objecten refusal."""
    # Objecten 3.x answers with non_field_errors; Open Object 4.x with invalid_params.
    return [f"{p.get('name')}: {p.get('reason')}" for p in entries(body.get("invalid_params"))] + strings(
        body.get("non_field_errors")
    )


# (record fields, or None for no record; the text a reason contains)
INVALID_RECORDS = {
    "schema": ({"data": {"identificatie": "x"}}, "'naam'"),
    "unknown version": ({"typeVersion": 99}, "does not appear to exist"),
    "empty data": ({"data": {}}, "is a required property"),
    "unknown correction": ({"correctionFor": 999999}, "record.correctionFor"),
    "no record": (None, "record"),
}


@pytest.mark.source(
    POSTMAN, "Create object (invalid): a record that does not match the objecttype's JSON schema is refused."
)
@pytest.mark.source(
    f"{UPSTREAM}/test_validation.py",
    "test_create_object_schema_invalid, _no_version, _with_empty_data_invalid, _correction_invalid,"
    " _without_record_invalid.",
)
@pytest.mark.parametrize("case", list(INVALID_RECORDS))
@pytest.mark.scenario("""
    Given the objecttype Afdeling, which requires identificatie and naam
    When a client creates an object with one fault: in its data, version, correction or record
    Then Objecten refuses it as invalid
    And the error names the field or rule it breaks
""")
def test_record_breaking_the_objecttype_schema_is_refused(
    objecten: ApiClient, afdeling_type: str, registry: ResourceRegistry, case: str
) -> None:
    """Each invalid object is refused with 400, and a reason names what is wrong."""
    fields, expected = INVALID_RECORDS[case]
    valid = {"identificatie": registry.tagged("afdeling"), "naam": "x"}
    body: dict[str, object] = {"type": afdeling_type}
    if fields is not None:
        body["record"] = {"typeVersion": type_version(afdeling_type), "data": valid, "startAt": today(), **fields}
    refused = objecten.request("POST", "objects", HTTPStatus.BAD_REQUEST, json=body)
    reasons = refusal_reasons(refused.json())
    assert any(expected in r for r in reasons), reasons


@pytest.mark.source(
    f"{UPSTREAM}/test_geo_headers.py", "test_create_without_geo_headers, test_update_without_geo_headers."
)
@pytest.mark.scenario("""
    Given an object of objecttype Afdeling in Objecten
    When a client creates or changes an object without saying the coordinate system of its body
    Then Objecten refuses it as a failed precondition
""")
def test_write_without_its_coordinate_system_is_refused(
    objecten: ApiClient, afdeling_type: str, registry: ResourceRegistry
) -> None:
    """POST and PATCH without Content-Crs answer 412."""
    created = make_object(
        objecten, registry, afdeling_type, {"identificatie": registry.tagged("afdeling"), "naam": "x"}
    )
    headers = {k: v for k, v in objecten.headers().items() if k != "Content-Crs"}
    record = {
        "typeVersion": type_version(afdeling_type),
        "data": section(section(created, "record"), "data"),
        "startAt": today(),
    }
    writes = [
        ("POST", objecten.url("objects"), {"type": afdeling_type, "record": record}),
        ("PATCH", created["url"], {}),
    ]
    for method, url, body in writes:
        response = objecten.http.request(method, str(url), json=body, headers=headers)
        assert response.status_code == HTTPStatus.PRECONDITION_FAILED, f"{method}: {response.status_code}"


@pytest.mark.source(
    POSTMAN, "An object's records stay available: its history, and the object on a date or registration date."
)
@pytest.mark.source(
    f"{UPSTREAM}/test_object_api.py",
    "test_patch_validates_merged_object_rather_than_partial_object, test_retrieve_by_index.",
)
@pytest.mark.scenario("""
    Given an object in Objecten of objecttype Afdeling that started ten days ago
    When a client changes only the object's naam with a new record that starts today
    Then the new record keeps the identificatie
    And the history lists the first record, ended today, and the new record
    And each record can be read by its index
    And the object on a date before today has its first naam
    And the object did not exist before its registration date
""")
def test_changed_object_keeps_its_earlier_record(
    objecten: ApiClient, afdeling_type: str, registry: ResourceRegistry
) -> None:
    """A PATCH merges into and adds a record; history and the index list both, ?date= and ?registrationDate= the past.

    Materiële historie: on a date before the change the object has its first record. Formele historie: before its
    registration the object did not exist.
    """
    now = date.fromisoformat(today())
    identificatie = registry.tagged("afdeling")
    created = make_object(
        objecten,
        registry,
        afdeling_type,
        {"identificatie": identificatie, "naam": "eerste"},
        start_at=(now - timedelta(days=10)).isoformat(),
    )
    url = str(created["url"])
    # Without identificatie, which Afdeling requires: Objecten validates the record merged with the earlier one.
    record = {"data": {"naam": "tweede"}, "startAt": now.isoformat()}
    changed = section(objecten.patch(url, {"record": record}), "record")
    assert (changed["index"], changed["data"]) == (2, {"identificatie": identificatie, "naam": "tweede"})
    history = entries(objecten.request("GET", f"{url}/history", HTTPStatus.OK).json().get("results"))
    expected = [(1, "eerste", now.isoformat()), (2, "tweede", None)]
    assert [(r["index"], section(r, "data")["naam"], r["endAt"]) for r in history] == expected
    by_index = [objecten.get(f"{url}/{index}") for index in (1, 2)]
    assert [(r["index"], section(r, "data")["naam"], r["endAt"]) for r in by_index] == expected
    earlier = objecten.get(url, {"date": (now - timedelta(days=5)).isoformat()})
    assert section(section(earlier, "record"), "data")["naam"] == "eerste"
    before = {"registrationDate": (now - timedelta(days=1)).isoformat()}
    objecten.request("GET", url, HTTPStatus.NOT_FOUND, params=before)


@pytest.mark.source(
    f"{UPSTREAM}/test_object_api.py",
    "test_patch_object_with_uuid_in_body, test_put_object_with_uuid_in_body (open-object #765).",
)
@pytest.mark.source(
    f"{UPSTREAM}/test_validation.py",
    "test_update_uuid_invalid, test_create_object_with_duplicate_uuid_returns_400 (open-object #718).",
)
@pytest.mark.scenario("""
    Given an object of objecttype Afdeling in Objecten
    When a client changes or replaces it with its own uuid in the body
    Then Objecten accepts both
    When a client changes its uuid, or creates another object with its uuid
    Then Objecten refuses both as invalid on the uuid
""")
def test_object_keeps_its_uuid(objecten: ApiClient, afdeling_type: str, registry: ResourceRegistry) -> None:
    """PATCH and PUT with the object's uuid answer 200; another uuid in a PATCH, or a create with its uuid, 400."""
    data = {"identificatie": registry.tagged("afdeling"), "naam": "eerste"}
    created = make_object(objecten, registry, afdeling_type, data)
    url, own = str(created["url"]), str(created["uuid"])
    record = {"typeVersion": type_version(afdeling_type), "data": {**data, "naam": "tweede"}, "startAt": today()}
    objecten.patch(url, {"uuid": own, "record": {"data": {"naam": "tweede"}, "startAt": today()}})
    objecten.request("PUT", url, HTTPStatus.OK, json={"uuid": own, "type": afdeling_type, "record": record})
    changed = objecten.request("PATCH", url, HTTPStatus.BAD_REQUEST, json={"uuid": str(uuid.uuid4())})
    assert invalid_codes(changed) == ["immutable-field"]
    again = {"uuid": own, "type": afdeling_type, "record": record}
    assert invalid_codes(objecten.request("POST", "objects", HTTPStatus.BAD_REQUEST, json=again)) == ["unique"]


@pytest.mark.requires("objecttypen")
@pytest.mark.source(
    "upstream maykinmedia/open-object CHANGELOG.rst",
    "4.0.0 (#564): Open Object ignores the domain of an objecttype URL, so URLs of the old Objecttypen API work.",
)
@pytest.mark.scenario("""
    Given the objecttype Afdeling, now served by Objecten
    When a client reads it on the old Objecttypen address
    Then the old address serves it
    When a client creates an object with the objecttype's old address
    Then Objecten accepts it and names the objecttype at its own address
""")
def test_objecttype_on_the_old_objecttypen_address_is_accepted(
    objecten: ApiClient, afdeling_type: str, registry: ResourceRegistry, urls: dict[str, str]
) -> None:
    """GET of the objecttype on the Objecttypen host answers it; an object with that URL is stored with Objecten's."""
    old = f"{urls['objecttypen']}/api/v2/objecttypes/{uuid_of(afdeling_type)}"
    assert objecten.get(old)["name"] == OBJECTTYPE
    created = make_object(objecten, registry, old, {"identificatie": registry.tagged("afdeling"), "naam": "x"})
    assert created["type"] == afdeling_type


# A valid draft-07 schema whose "items" is a list: each position of the array has its own schema.
DRAFT_07_ITEMS_LIST = {
    "$schema": "http://json-schema.org/draft-07/schema#",
    "type": "object",
    "properties": {"bijlagen": {"type": "array", "items": [{"type": "string"}]}},
    "required": ["bijlagen"],
}


@pytest.mark.provokes_errors("objecten")
@pytest.mark.source(
    "Jira IN-3916",
    "Open Object 4.3.0 answers 500 on an object of an objecttype whose draft-07 schema has items as a list.",
)
@pytest.mark.scenario("""
    Given an objecttype whose draft-07 schema gives the first item of a list its own schema
    When a client creates an object whose list meets that schema
    Then Objecten stores the object
    When a client creates an object whose first list item breaks it
    Then Objecten refuses it as invalid
""")
def test_draft_07_schema_with_an_items_list_validates_objects(
    request: pytest.FixtureRequest, podiumd_env: Environment, objecten: ApiClient, registry: ResourceRegistry
) -> None:
    """A valid object of a draft-07 items-list schema is created, an invalid one refused with 400; never a 500."""
    expect_defect(
        request,
        podiumd_env,
        "objecten",
        lambda version: version >= (4, 3),
        reason="[open-object-1] Open Object 4.3.0 validates every objecttype schema as draft 2020-12: an object of a"
        " draft-07 schema with items as a list answers 500 (IN-3916); not yet reported upstream",
    )
    token = podiumd_env.credentials.get(OBJECTEN_STORE_KEY)
    name = make_granted_objecttype(podiumd_env, registry, DRAFT_07_ITEMS_LIST, [token])
    type_url = objecttype_url(podiumd_env, name)
    with symptom():
        make_object(objecten, registry, type_url, {"bijlagen": ["brief.pdf"]})
        record = {"typeVersion": 1, "data": {"bijlagen": [1]}, "startAt": today()}
        objecten.request("POST", "objects", HTTPStatus.BAD_REQUEST, json={"type": type_url, "record": record})
