"""Keycloak hardening of the master realm: no password-only admin login, no unused features, no account console."""

from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from podiumd_tests.auth.keycloak import realm_url
from podiumd_tests.auth.keycloak_admin import for_environment
from podiumd_tests.auth.keycloak_admin import realm_of
from podiumd_tests.bootstrap.names import PREFIX
from podiumd_tests.defects import DefectSymptomError
from podiumd_tests.defects import symptom
from podiumd_tests.responses import describe
from podiumd_tests.security import clients_using_features
from podiumd_tests.security import enabled_features
from podiumd_tests.security import is_password_grant_open

if TYPE_CHECKING:
    import requests

    from podiumd_tests.environment import Environment

pytestmark = [pytest.mark.component, pytest.mark.requires("keycloak")]

PODIUMD_CHART_57 = pytest.mark.xfail(
    strict=True,
    raises=DefectSymptomError,
    reason="[podiumd-chart-57] podiumd 4.11.0 (Keycloak 26.8.2): master's admin-cli accepts a password grant on the"
    " public host, impersonation, device flow and CIBA are on, the master account console answers 200;"
    " not yet reported upstream",
)


@PODIUMD_CHART_57
@pytest.mark.source("podiumd-tests", "Security baseline: no login to the realm master with a password alone.")
@pytest.mark.scenario("""
    Given the public Keycloak host
    When someone sends a password login for the Keycloak admin client of the realm master
    Then Keycloak refuses the login before it checks the password
""")
def test_public_host_refuses_a_password_login_to_master(http: requests.Session, urls: dict[str, str]) -> None:
    """A password grant for master's admin-cli on the public host is refused, not checked; the user does not exist."""
    response = http.post(
        realm_url(urls["keycloak"], "master", "/protocol/openid-connect/token"),
        data={"grant_type": "password", "client_id": "admin-cli", "username": f"{PREFIX}-no-user", "password": "x"},
    )
    with symptom():
        assert not is_password_grant_open(response), describe(response)


@PODIUMD_CHART_57
@pytest.mark.source("podiumd-tests", "Security baseline: Keycloak features no component uses are off.")
@pytest.mark.scenario("""
    When Keycloak's server information is read
    Then the features impersonation, device flow and CIBA are off
""")
def test_unused_features_are_off(podiumd_env: Environment) -> None:
    """GET /admin/serverinfo shows none of UNUSED_FEATURES enabled."""
    server_info = for_environment(podiumd_env, "master").server_info()
    with symptom():
        assert not enabled_features(server_info)


@PODIUMD_CHART_57
@pytest.mark.source("podiumd-tests", "Security baseline: the realm master has no self-service account console.")
@pytest.mark.scenario("""
    Given the public Keycloak host
    When someone opens the account console of the realm master
    Then Keycloak does not serve it
""")
def test_master_account_console_is_off(http: requests.Session, urls: dict[str, str]) -> None:
    """GET /realms/master/account/ on the public host does not answer 200."""
    response = http.get(realm_url(urls["keycloak"], "master", "/account/"))
    with symptom():
        assert response.status_code != HTTPStatus.OK, describe(response)


@pytest.mark.parametrize("which", ["login", "master"])
@pytest.mark.source("podiumd-tests", "Keycloak features can only be turned off when no component uses them.")
@pytest.mark.scenario("""
    Given the Keycloak realm the applications log in to, or the realm master
    When its clients are read
    Then no client uses device flow or CIBA
    And no client's service account may impersonate users
""")
def test_no_client_uses_the_unused_features(podiumd_env: Environment, which: str) -> None:
    """No client turns on device flow or CIBA, and no service account holds realm-management's impersonation role."""
    admin = for_environment(podiumd_env, realm_of(podiumd_env) if which == "login" else "master")
    users = clients_using_features(admin.clients()) + [f"{c}: impersonation" for c in admin.impersonating_clients()]
    assert not users, f"realm {admin.realm}: {'; '.join(users)}"
