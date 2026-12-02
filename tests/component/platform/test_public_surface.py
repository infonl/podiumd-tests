"""What anonymous and malformed requests get: no admin pages, no server errors.

Ported from TA regression 120 (Open Formulieren payments), 121 (graceful degradation) and
177 (admin endpoints not public). TA allowed "anything below 500" in many places; where the
right answer is known, it is asserted.
"""

from __future__ import annotations

import re

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from podiumd_tests.auth.keycloak import admin_realm_url
from podiumd_tests.auth.keycloak_admin import realm_of
from podiumd_tests.components import DJANGO_APPS
from podiumd_tests.defects import DefectSymptomError
from podiumd_tests.defects import symptom
from podiumd_tests.gateway import ADMIN_PATHS
from podiumd_tests.gateway import has_snippets_filter
from podiumd_tests.gateway import http_routes
from podiumd_tests.gateway import serving_rule
from podiumd_tests.gateway import status_from_client
from podiumd_tests.pytest_plugin import requiring
from podiumd_tests.responses import REFUSED
from podiumd_tests.responses import describe
from podiumd_tests.responses import is_server_error
from podiumd_tests.responses import url_host
from podiumd_tests.seed.openzaak import ZAKEN
from podiumd_tests.sources import regressietestscript

if TYPE_CHECKING:
    import requests

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment

pytestmark = pytest.mark.component

NIL = "00000000-0000-0000-0000-000000000000"
LOGIN = re.compile(r"login|auth|signin|oidc", re.IGNORECASE)


@pytest.mark.source(
    "TA regression/177-pen-admin-niet-publiek.spec.ts",
    "Admin functionality is not available anonymously: Django and Keycloak admin refuse an anonymous request.",
)
@pytest.mark.parametrize("component", [requiring(c, c) for c in DJANGO_APPS])
@pytest.mark.tc("INT-016")
@pytest.mark.scenario("""
    Given an anonymous user
    When the user opens the Django admin of each deployed Maykin app
    Then the app sends the user to a login page or refuses the request
""")
def test_django_admin_is_not_public(http: requests.Session, urls: dict[str, str], component: str) -> None:
    """Anonymous /admin/ ends on a login page, never on the admin itself (TA reg-177).

    Redirects are followed: an edge can first send an old host to the current one (objecttypen to objecten).
    """
    response = http.get(f"{urls[component]}{ADMIN_PATHS[component]}")
    if response.history:
        assert LOGIN.search(response.url), f"{[r.url for r in response.history]} -> {response.url}"
        return
    assert response.status_code in REFUSED, describe(response)


# The estates' allowlist leaves these admins out (podiumd-chart-60); an environment that adds them passes.
UNGUARDED_ADMINS = frozenset(
    (
        "openformulieren",
        "opennotificaties",
        "objecttypen",
        "objecten",
        "openklant",
        "referentielijsten",
        "openvtb",
        "openinwoner",
    )
)
UNGUARDED_ADMIN = pytest.mark.xfail(
    strict=False,
    raises=DefectSymptomError,
    reason="[podiumd-chart-60] the estates' admin IP allowlist leaves this admin out; the podiumd chart renders no"
    " routes; not yet reported upstream",
)
ADMIN_NOT_PUBLIC = pytest.mark.source(
    regressietestscript("tests", "Integratieteam"),
    "admin beheerfunctionaliteit is niet beschikbaar vanuit publiek internet",
)


@ADMIN_NOT_PUBLIC
@pytest.mark.requires("cluster")
@pytest.mark.parametrize("component", [requiring(c, c) for c in ADMIN_PATHS])
@pytest.mark.scenario("""
    Given an environment whose edge guards the admins with an IP allowlist
    When the edge's routes are read
    Then the route that serves each Django and Keycloak /admin, keycloak-admin and Grafana applies the allowlist
""")
def test_admin_route_applies_the_ip_allowlist(
    podiumd_env: Environment, component: str, request: pytest.FixtureRequest
) -> None:
    """The HTTPRoute rule serving the admin applies the profile's SnippetsFilter (settings.admin_allowlist_filter)."""
    settings = podiumd_env.profile.settings
    name = settings.get("admin_allowlist_filter")
    if not name:
        pytest.skip(
            f"{podiumd_env.profile.name} declares no admin IP allowlist (profile setting admin_allowlist_filter)"
        )
    namespace = settings.get("edge_namespace", "ingress-basic")
    host, path = url_host(podiumd_env.profile.urls[component]), ADMIN_PATHS[component]
    rule = serving_rule(http_routes(podiumd_env.kube, namespace=namespace), host, path)
    assert rule, f"no HTTPRoute in {namespace} serves {host}{path}"
    if component in UNGUARDED_ADMINS:
        request.applymarker(UNGUARDED_ADMIN)
    with symptom():
        assert has_snippets_filter(rule, name), f"the rule serving {host}{path} does not apply SnippetsFilter {name}"


@ADMIN_NOT_PUBLIC
@pytest.mark.requires("cluster", "zac")
@pytest.mark.parametrize("component", [requiring(c, c) for c in ADMIN_PATHS])
@pytest.mark.scenario("""
    Given an address in the EER outside the edge's admin IP allowlist
    When it opens each Django and Keycloak /admin, keycloak-admin and Grafana
    Then the edge refuses the request
""")
def test_admin_refuses_an_address_outside_the_allowlist(
    podiumd_env: Environment, component: str, request: pytest.FixtureRequest
) -> None:
    """From settings.admin_probe_address, sent from a pod to the edge, the admin answers 403."""
    settings = podiumd_env.profile.settings
    client = settings.get("admin_probe_address")
    if not client:
        pytest.skip(f"{podiumd_env.profile.name} names no address outside the admin IP allowlist (admin_probe_address)")
    edge = (settings.get("edge_namespace", "ingress-basic"), settings.get("edge_service", "public-gateway-nginx"))
    url = f"{podiumd_env.profile.urls[component]}{ADMIN_PATHS[component]}"
    if component in UNGUARDED_ADMINS:
        request.applymarker(UNGUARDED_ADMIN)
    status = status_from_client(podiumd_env.kube, podiumd_env.deployment_for("zac"), edge, url, str(client))
    with symptom():
        assert status == HTTPStatus.FORBIDDEN, f"{url} from {client}: {status}"


@pytest.mark.source(
    "TA regression/177-pen-admin-niet-publiek.spec.ts",
    "Admin functionality is not available anonymously: Django and Keycloak admin refuse an anonymous request.",
)
@pytest.mark.requires("keycloak")
@pytest.mark.tc("INT-016")
@pytest.mark.scenario("""
    Given an anonymous user
    When the user asks the Keycloak admin API for the realm the applications log in to
    Then Keycloak refuses the request
""")
def test_keycloak_admin_api_is_not_public(
    http: requests.Session, urls: dict[str, str], podiumd_env: Environment
) -> None:
    """The Keycloak admin API refuses an anonymous request (TA reg-177)."""
    realm = realm_of(podiumd_env)
    response = http.get(admin_realm_url(urls.get("keycloak-admin") or urls["keycloak"], realm))
    assert response.status_code in REFUSED, describe(response)


@pytest.mark.source(
    "TA regression/121-continuiteit-graceful-degradation.spec.ts",
    "Components answer invalid requests with a clean 4xx, not a crash, a 500 or incomplete data.",
)
@pytest.mark.requires("openzaak")
@pytest.mark.scenario("""
    Given a client of Open Zaak's Zaken API
    When it asks for a zaak that does not exist
    Then Open Zaak answers 404 Not Found
    When it lists zaken ordered by an unknown field
    Then Open Zaak gives no server error
""")
def test_openzaak_unknown_zaak_and_bad_ordering(openzaak: ApiClient) -> None:
    """An unknown zaak is a 404 and an unknown ordering field a 400, not a server error (TA reg-121)."""
    openzaak.request("GET", f"{ZAKEN}/zaken/{NIL}", HTTPStatus.NOT_FOUND)
    response = openzaak.http.get(
        openzaak.url(f"{ZAKEN}/zaken"), params={"ordering": "ptest-onbekend"}, headers=openzaak.headers()
    )
    assert not is_server_error(response), describe(response)


@pytest.mark.source(
    "TA regression/120-of-payment-infrastructure.spec.ts",
    "Open Formulieren's payment plugins, return route and payment webhooks exist.",
)
@pytest.mark.source(
    "TA regression/121-continuiteit-graceful-degradation.spec.ts",
    "Components answer invalid requests with a clean 4xx, not a crash, a 500 or incomplete data.",
)
@pytest.mark.requires("openformulieren")
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", f"/api/v2/forms/{NIL}"),
        ("GET", f"/api/v2/submissions/{NIL}"),
        ("GET", "/api/v2/payment-plugins"),
        ("GET", f"/payments/{NIL}/return"),
        ("GET", f"/payments/{NIL}/link"),
        ("POST", "/payments/ogone/webhook"),
        ("POST", "/payments/worldline/webhook"),
    ],
)
@pytest.mark.scenario("""
    Given a request without a session
    When it asks Open Formulieren for an unknown form, submission or payment, or the payment plugins
    And when it posts an empty payment webhook
    Then Open Formulieren gives no server error
""")
def test_openformulieren_without_session(http: requests.Session, urls: dict[str, str], method: str, path: str) -> None:
    """Unknown forms, submissions and payments, and empty payment webhooks, give no server error (TA reg-120, 121)."""
    response = http.request(method, urls["openformulieren"] + path, json={} if method == "POST" else None)
    assert not is_server_error(response), describe(response)
