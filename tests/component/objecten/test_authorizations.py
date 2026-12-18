"""Objecten authorization: a token's objecttype permissions bound what it may do.

A token is permitted per objecttype (snippets/token_auth.py object_types). Objecten checks the permission
before the object schema, so a create of a permitted type fails validation (400) while a create of an
unpermitted type is refused (403). This asserts that boundary with a throwaway restricted token.
"""

from __future__ import annotations

import secrets

from datetime import UTC
from datetime import datetime
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from podiumd_tests.bootstrap.names import ITA_OBJECTTYPES
from podiumd_tests.bootstrap.names import KISS_OBJECTTYPES
from podiumd_tests.clients.api import ApiClient
from podiumd_tests.django_snippets import run_snippet
from podiumd_tests.json_data import entries
from podiumd_tests.seed.objecten import make_object
from podiumd_tests.seed.objecten import objecttype_url

if TYPE_CHECKING:
    from collections.abc import Iterator

    from podiumd_tests.environment import Environment
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [
    pytest.mark.component,
    pytest.mark.requires("objecten", "cluster"),
    # Each test replaces and removes the one restricted token.
    pytest.mark.xdist_group("objecten-restricted-token"),
    pytest.mark.source(
        "podiumd-tests",
        "Checks that an Objecten token permitted on one objecttype is refused the objects of another.",
    ),
]

OBJECTEN_TOKEN_MODULE = "objects.token.models"  # noqa: S105  # a module path, not a password
PERMITTED, UNPERMITTED = KISS_OBJECTTYPES[0], ITA_OBJECTTYPES[0]


@pytest.fixture(name="restricted_objecten")
def fixture_restricted_objecten(podiumd_env: Environment) -> Iterator[ApiClient]:
    """An Objecten client whose token is permitted on one objecttype only; removed afterwards."""
    deployment = podiumd_env.deployment_for("objecten")
    secret = secrets.token_hex(20)
    params = {"action": "apply", "modules": [OBJECTEN_TOKEN_MODULE], "identifier": "ptest-authz", "secret": secret}
    run_snippet(podiumd_env.kube, deployment, "token_auth", {**params, "object_types": [PERMITTED]})
    headers = {"Authorization": f"Token {secret}", "Content-Crs": "EPSG:4326", "Accept-Crs": "EPSG:4326"}
    yield ApiClient(podiumd_env.session(cookies=False), f"{podiumd_env.profile.urls['objecten']}/api/v2", headers)
    run_snippet(
        podiumd_env.kube,
        deployment,
        "token_auth",
        {"action": "remove", "modules": [OBJECTEN_TOKEN_MODULE], "identifier": "ptest-authz"},
    )


def _create(client: ApiClient, type_url: str, *expected: int) -> int:
    body = {"type": type_url, "record": {"typeVersion": 1, "data": {}, "startAt": datetime.now(UTC).date().isoformat()}}
    return client.request("POST", "objects", *expected, json=body).status_code


@pytest.mark.scenario("""
    Given an Objecten token permitted on one KISS objecttype only
    When the token creates an object of an ITA objecttype
    Then Objecten refuses it as forbidden
    When the token creates an empty object of its permitted objecttype
    Then Objecten refuses it as invalid, not as forbidden
""")
def test_token_cannot_create_an_object_of_an_unpermitted_objecttype(
    restricted_objecten: ApiClient, podiumd_env: Environment
) -> None:
    """A token permitted on one objecttype is refused (403) creating an object of another; its own type is not."""
    unpermitted = _create(restricted_objecten, objecttype_url(podiumd_env, UNPERMITTED), HTTPStatus.FORBIDDEN)
    assert unpermitted == HTTPStatus.FORBIDDEN
    # The permitted type passes the permission check and fails only on the empty record's schema (400, not 403).
    permitted = _create(restricted_objecten, objecttype_url(podiumd_env, PERMITTED), HTTPStatus.BAD_REQUEST)
    assert permitted == HTTPStatus.BAD_REQUEST


@pytest.mark.source(
    "upstream maykinmedia/open-object src/objects/tests/v2/test_auth.py",
    "test_retrieve_no_object_permission, test_history_no_object_permissions, test_history_detail_no_object_permissions,"
    " test_list_objects_limited_to_object_permission, test_search_objects_limited_to_object_permission.",
)
@pytest.mark.source(
    "upstream maykinmedia/open-object GHSA-55w6-rqp5-j5wx",
    "An object's history was readable without a permission on its objecttype.",
)
@pytest.mark.scenario("""
    Given an Objecten token permitted on one KISS objecttype only
    And an object of an ITA objecttype
    When the token reads the object, its history or one of its records
    Then Objecten refuses each as forbidden
    When the token lists or searches objects
    Then Objecten gives only objects of its permitted objecttype
""")
def test_token_cannot_read_an_object_of_an_unpermitted_objecttype(
    restricted_objecten: ApiClient, objecten: ApiClient, podiumd_env: Environment, registry: ResourceRegistry
) -> None:
    """Detail, history and a record by index answer 403; list and search leave the object out."""
    unpermitted = objecttype_url(podiumd_env, UNPERMITTED)
    created = make_object(objecten, registry, unpermitted, {"identificatie": registry.tagged("afdeling"), "naam": "x"})
    url = str(created["url"])
    for path in (url, f"{url}/history", f"{url}/1"):
        restricted_objecten.request("GET", path, HTTPStatus.FORBIDDEN)
    assert restricted_objecten.list("objects", {"type": unpermitted}) == []
    listed = restricted_objecten.request("GET", "objects", HTTPStatus.OK).json()
    assert {o["type"] for o in entries(listed.get("results"))} <= {objecttype_url(podiumd_env, PERMITTED)}
    found = restricted_objecten.request("POST", "objects/search", HTTPStatus.OK, json={"type": unpermitted}).json()
    assert entries(found.get("results")) == []
