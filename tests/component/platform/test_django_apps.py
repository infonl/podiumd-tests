"""The Maykin apps: their database, their zgw_consumers Services, and the local admin login.

Ported from podiumd-minikube and podiumd-infra test_database.py (portable: through each app's own
Django connection, not a postgres pod) and test_django_admin_login.py. Not ported: MK's check of
its own seeded zac_client secret (fixture data of podiumd-minikube). The Service checks extend PI
test_zgw_service_reachability.py with each Service's credentials.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from typing import cast

import pytest

from podiumd_tests.auth.django_admin import is_logged_in
from podiumd_tests.auth.django_admin import superuser_login
from podiumd_tests.components import DJANGO_APPS
from podiumd_tests.components import ZGW_CONSUMER_APPS
from podiumd_tests.defects import expect_environment_issue
from podiumd_tests.defects import symptom
from podiumd_tests.django_snippets import run_snippet
from podiumd_tests.pytest_plugin import requiring
from podiumd_tests.security import insecure_jar_cookies
from podiumd_tests.workloads import expect_defect
from podiumd_tests.zgw_services import SERVICE_REFERENCES
from podiumd_tests.zgw_services import certificate_problems
from podiumd_tests.zgw_services import reference_problems
from podiumd_tests.zgw_services import service_problems

if TYPE_CHECKING:
    from collections.abc import Callable

    from podiumd_tests.environment import Environment

pytestmark = pytest.mark.component

# Apps that store geometry; their database needs PostGIS.
SPATIAL = frozenset(("openzaak", "objecten"))
# The Service Open Zaak's authorizations migration 0016 makes from the old default api_root (open-zaak-20).
VNG_AUTORISATIES = "authorization-api-service https://autorisaties-api.vng.cloud/api/v1 "
# The Services of an eSuite, which an environment may provision without the apps reaching it.
ESUITE = "esuite-"
OPEN_ZAAK_20_FROM = (1, 31, 0)


@pytest.mark.source("MK test_database.py", "The shared Postgres has the databases and extensions the apps need.")
@pytest.mark.source(
    "PI test_database.py",
    "Postgres checks through each app's own Django connection, as the environments have no Postgres pod.",
)
@pytest.mark.cluster
@pytest.mark.requires("cluster")
@pytest.mark.parametrize("component", [requiring(c, c) for c in DJANGO_APPS])
@pytest.mark.scenario("""
    Given each deployed Maykin app
    When the app connects to its database
    Then the database is PostgreSQL
    And the apps that store geometry (Open Zaak, Objecten) have PostGIS
""")
def test_database(podiumd_env: Environment, component: str) -> None:
    """The app reaches its PostgreSQL database; apps with geometry have PostGIS (MK/PI test_database.py)."""
    info = cast(
        "dict[str, object]", run_snippet(podiumd_env.kube, podiumd_env.deployment_for(component), "database", {})
    )
    assert info["vendor"] == "postgresql"
    if component in SPATIAL:
        assert "postgis" in cast("list[str]", info["extensions"])


@pytest.mark.source(
    "PI test_zgw_service_reachability.py",
    "Every zgw_consumers Service seeded into an app's database has a reachable api_root from inside the cluster.",
)
@pytest.mark.source(
    "MK test_zgw_service_reachability.py",
    "The api_roots each app's zgw_consumers Services get answer from inside that app's pod.",
)
@pytest.mark.cluster
@pytest.mark.requires("cluster")
@pytest.mark.parametrize("component", [requiring(c, c) for c in ZGW_CONSUMER_APPS])
@pytest.mark.scenario("""
    Given each deployed app that calls other APIs through configured services
    When the app calls each service its configuration references with that service's credentials
    Then every service lists its API without a problem
""")
@pytest.mark.check_env("wiring", "fix the Service's api_root or credentials in the app's admin (Services)")
def test_zgw_services_authenticate(request: pytest.FixtureRequest, podiumd_env: Environment, component: str) -> None:
    """Every zgw_consumers Service the app's config references lists its API with the Service's own credentials (PI)."""
    problems = service_problems(podiumd_env, component)
    leftover = [problem for problem in problems if component == "openzaak" and problem.startswith(VNG_AUTORISATIES)]
    if component == "openzaak":
        expect_defect(
            request,
            podiumd_env,
            "openzaak",
            lambda version: version >= OPEN_ZAAK_20_FROM,
            # Not strict: an estate that removed the leftover Service by hand passes.
            strict=False,
            reason="[open-zaak-20] Open Zaak 1.31.0 and later: vng-api-common authorizations migration 0016 leaves "
            "Service authorization-api-service at autorisaties-api.vng.cloud with dummy credentials; not reported",
        )
    elif problems:
        expect_environment_issue(
            request, podiumd_env, "externalspodiumd-7", "a Service the app cannot authenticate with"
        )
    esuite = [problem for problem in problems if problem.startswith(ESUITE)]
    with symptom():
        assert [problem for problem in problems if problem not in leftover and problem not in esuite] == []
    with symptom():
        assert leftover == []
    if esuite:
        expect_environment_issue(request, podiumd_env, "externalspodiumd-9", "eSuite Services the app cannot reach")
    with symptom():
        assert esuite == []


@pytest.mark.source(
    "DS Instellen van Client- en Servercertificaten bij externe HTTPS-koppelingen (mTLS)",
    "The client certificate field takes a key pair, the server certificate field only the chain of the other side.",
)
@pytest.mark.cluster
@pytest.mark.requires("cluster")
@pytest.mark.parametrize("component", [requiring(c, c) for c in ZGW_CONSUMER_APPS])
@pytest.mark.scenario("""
    Given each deployed app that calls other APIs through configured services
    When the certificates of those services are read
    Then each client certificate has its matching private key and each server certificate has none
    And every certificate stays valid for at least the minimum number of days ahead
    And each server certificate alone verifies its service's host
""")
@pytest.mark.check_env("security", "fix the Service's client or server certificate in the app's admin (Services)")
def test_zgw_service_certificates(request: pytest.FixtureRequest, podiumd_env: Environment, component: str) -> None:
    """The mTLS certificates of the app's referenced Services are set up right; none set passes."""
    problems = certificate_problems(podiumd_env, component)
    if problems:
        expect_environment_issue(request, podiumd_env, "externalspodiumd-7", "a Service whose mTLS check fails")
    with symptom():
        assert problems == []


@pytest.mark.source(
    "podiumd-tests",
    "A config row left without its zgw_consumers Service, as after the Objecten 4 migration, breaks the app silently.",
)
@pytest.mark.cluster
@pytest.mark.requires("cluster")
@pytest.mark.parametrize("component", [requiring(c, c) for c in SERVICE_REFERENCES])
@pytest.mark.scenario("""
    Given each deployed app whose configuration PodiumD links to services
    When its configuration is read
    Then every configuration field PodiumD sets references an existing service
""")
@pytest.mark.check_env("wiring", "select a Service for the named configuration field in the app's admin")
def test_config_references_services(request: pytest.FixtureRequest, podiumd_env: Environment, component: str) -> None:
    """The app's config fields that PodiumD sets reference a Service in every row."""
    problems = reference_problems(podiumd_env, component)
    if problems:
        expect_environment_issue(request, podiumd_env, "externalspodiumd-7", "config fields without a Service")
    with symptom():
        assert problems == []


@pytest.mark.source("MK test_django_admin_login.py", "The superuser logs in to the Django admin of each Maykin app.")
@pytest.mark.parametrize("component", [requiring(c, c) for c in DJANGO_APPS])
@pytest.mark.scenario("""
    Given each deployed Maykin app with a local admin login
    When the superuser logs in to the Django admin
    Then the admin shows the superuser as logged in
    And its session cookies are Secure and HttpOnly, and its CSRF cookie is Secure
""")
def test_django_admin_login(podiumd_env: Environment, need_bootstrap: Callable[..., None], component: str) -> None:
    """The test superuser logs in to the app's admin with secure cookies; Keycloak-only admins skip."""
    http, response, login = superuser_login(podiumd_env, need_bootstrap, component)
    assert is_logged_in(response, login), f"{component}: not logged in ({response.url})"
    assert insecure_jar_cookies(http.cookies) == []
