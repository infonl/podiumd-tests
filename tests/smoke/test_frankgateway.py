"""Does the Frank!Gateway outway route the base registrations? Ported from TA smoke 192.

The outway has no ingress on the estates: the profile gives its in-cluster
Service URL, reached through a port-forward.
"""

from __future__ import annotations

from http import HTTPStatus

import pytest
import requests

from podiumd_tests.gateway import is_no_route
from podiumd_tests.pytest_plugin import requiring
from podiumd_tests.responses import describe
from podiumd_tests.responses import expect_status

pytestmark = [
    pytest.mark.smoke,
    pytest.mark.requires("frankgateway"),
    pytest.mark.check_env("certificates", "fix the outway's route or upstream credentials in the Frank!Gateway values"),
]

# The KvK basisprofiel route is checked with its answer by test_outway_key_is_accepted_by_the_kvk_upstream.
KVK_BASISPROFIEL = "/api/v1/basisprofielen/68750110"
ROUTES = {
    "brp": "/haalcentraal/api/brp/personen",
    "bag": "/lvbag/individuelebevragingen/v2/adressen",
    "kvk-vestiging": "/api/v1/vestigingsprofielen/000037178598",
    "kvk-zoeken": "/api/v2/zoeken?naam=test",
}
# A path no route serves, and the path of APISIX's Admin API, which listens on its admin port only.
UNROUTED = {"unknown": "/ptest-no-route", "admin-api": "/apisix/admin/routes"}


@pytest.mark.source(
    "TA smoke/192-frankgateway-health.spec.ts",
    "Frank!Gateway outway health: BAG, KVK and BRP traffic actually passes through the gateway.",
)
@pytest.mark.source(
    "MK test_frankgateway.py",
    "frankgateway profile: the outway serves the api-proxy's paths.",
)
@pytest.mark.parametrize("path", [pytest.param(p, id=n) for n, p in ROUTES.items()])
@pytest.mark.scenario("""
    When each base registration route (BRP, BAG, KVK) of the Frank!Gateway outway is called
    Then the outway has a route for it
    And its upstream is available
    And the BRP route refuses GET with 405 Method Not Allowed
""")
def test_outway_routes_to_upstream(http: requests.Session, urls: dict[str, str], path: str) -> None:
    """The outway has a route, and its upstream is available (no 503).

    The BRP route only allows POST, so a GET gives 405 from the upstream.
    """
    response = http.get(urls["frankgateway"] + path, headers={"Accept": "application/json"})
    assert not is_no_route(response), f"no route for {path}"
    assert response.status_code != HTTPStatus.SERVICE_UNAVAILABLE, f"{path}: upstream unavailable"
    if path == ROUTES["brp"]:
        expect_status(response, HTTPStatus.METHOD_NOT_ALLOWED)


@pytest.mark.source(
    "TA smoke/192-frankgateway-health.spec.ts",
    "Frank!Gateway outway: the KVK route reaches KVK's test dataset and injects the OpenBao-backed API key.",
)
@pytest.mark.source(
    "upstream Dimpact-Samenwerking/helm-charts charts/podiumd/files/frankgateway/openbao-secret-header.lua",
    "The outway sets the KvK apikey header from OpenBao, in place of a caller's own.",
)
@pytest.mark.parametrize("own_key", [pytest.param("", id="no-key"), pytest.param("ptest-wrong-key", id="wrong-key")])
@pytest.mark.scenario("""
    When the KVK basisprofiel of a test company is asked for through the Frank!Gateway outway
    And the caller sends no API key, or a wrong one of its own
    Then KVK answers 200 OK with that kvkNummer
    And so accepts the API key the outway adds from OpenBao in its place
""")
def test_outway_key_is_accepted_by_the_kvk_upstream(http: requests.Session, urls: dict[str, str], own_key: str) -> None:
    """The KvK basisprofiel route answers 200 with the kvkNummer: the outway's API key (OpenBao) is accepted.

    A missing or wrong key would get 401/403 from KvK, not the profile; on minikube the KvK mock answers.
    """
    headers = {"Accept": "application/json", **({"apikey": own_key} if own_key else {})}
    response = http.get(urls["frankgateway"] + KVK_BASISPROFIEL, headers=headers)
    body = expect_status(response, HTTPStatus.OK).json()
    assert str(body.get("kvkNummer")) == "68750110", f"no basisprofiel in the answer: {body}"


@pytest.mark.source(
    "upstream wearefrank/frank-gateway tests/bruno/merge-config/03-unknown-route-404.bru",
    "An unknown route returns 404.",
)
@pytest.mark.source("podiumd-tests", "Frank!Gateway's Admin API cannot be reached through the gateway port.")
@pytest.mark.parametrize(
    ("gateway", "path"),
    [
        *(pytest.param("frankgateway", path, id=f"outway-{name}") for name, path in UNROUTED.items()),
        *(requiring("inway", "inway", path, test_id=f"inway-{name}") for name, path in UNROUTED.items()),
    ],
)
@pytest.mark.scenario("""
    When a caller asks the Frank!Gateway outway or inway for a path no route serves
    And for the path of the gateway's Admin API
    Then the gateway answers each with 404 that it has no route
""")
def test_gateway_has_no_route_for_unknown_and_admin_paths(
    http: requests.Session, urls: dict[str, str], gateway: str, path: str
) -> None:
    """APISIX answers its own no-route 404; its Admin API listens on the admin port only.

    The inway is asked without client certificate: it routes before it checks the consumer.
    """
    try:
        response = http.get(urls[gateway] + path, headers={"Accept": "application/json"}, allow_redirects=False)
    except requests.exceptions.SSLError:
        pytest.skip(f"the edge of {gateway} refuses a connection without client certificate")
    assert is_no_route(response), describe(response)
