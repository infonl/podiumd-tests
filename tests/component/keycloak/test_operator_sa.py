"""The keycloak-operator service account in master, also where master requires OTP on every password grant."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from podiumd_tests.auth import master_otp
from podiumd_tests.auth.keycloak import client_credentials_grant
from podiumd_tests.auth.keycloak_admin import KeycloakAdmin
from podiumd_tests.kube import KubeError
from podiumd_tests.kube import metadata_name
from podiumd_tests.responses import UnexpectedStatusError
from podiumd_tests.workloads import release_objects
from podiumd_tests.workloads import rerun_job

if TYPE_CHECKING:
    from collections.abc import Callable

    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [pytest.mark.component, pytest.mark.requires("cluster", "keycloak", "keycloak-admin")]

OPERATOR = master_otp.OPERATOR
# The chart names these Jobs after their pod template: the prefix and a hash.
OPERATOR_JOB = "ensure-keycloak-operator-sa-"
IMPORT_JOB = "import-master-realm-job-"
# Enables podiumd-admin, whose password login OPERATOR_JOB repairs with and then disables again.
ADMIN_USER_JOB = "ensure-podiumd-admin-user-"
# The Job's wait for podiumd-admin alone takes up to 60 tries of 10 s.
JOB_SECONDS = 900


def remove_operator_client(admin: Callable[[], KeycloakAdmin], registry: ResourceRegistry) -> None:
    """Delete master's keycloak-operator client; the registry recreates it, with its secret, when it is still gone."""
    master = admin()
    client = master.client(OPERATOR)
    if client is None:
        pytest.skip(f"master has no {OPERATOR} client")
    secret = master.client_secret(str(client["id"]))
    registry.add(
        f"keycloak master client {OPERATOR}", lambda: master_otp.has_recreated_operator(admin(), client, secret)
    )
    master.delete_client(str(client["id"]))


@pytest.mark.destructive
@pytest.mark.source(
    "podiumd-tests",
    "Jira IN-3617: an upgrade hung on the Keycloak jobs where master requires OTP and the operator client was missing.",
)
@pytest.mark.scenario("""
    Given Keycloak's master realm asks every password login for a one-time code
    And the Keycloak operator's service account is missing
    When the chart's job that sets up that service account runs
    Then it completes
    And the operator can log in with its service account
""")
def test_operator_service_account_is_set_up_when_master_requires_otp(
    podiumd_env: Environment, registry: ResourceRegistry
) -> None:
    """ensure-keycloak-operator-sa recreates the operator's client although master requires OTP on password grants."""
    source = release_job(podiumd_env, OPERATOR_JOB)
    admin = master_otp.service_admin(podiumd_env, registry)
    remove_operator_client(admin, registry)
    master_otp.require_otp(admin, registry)
    rerun(podiumd_env, source, registry.tagged("ensure-operator-sa"))
    client = admin().client(OPERATOR)
    assert client is not None, f"{metadata_name(source)} completed without creating master's {OPERATOR} client"
    secret = admin().client_secret(str(client["id"]))
    client_credentials_grant(podiumd_env.session(cookies=False), admin().url, "master", (OPERATOR, secret))


def release_job(env: Environment, prefix: str) -> JsonObject:
    """Return the Job of the Helm release whose name starts with prefix; skips the test without one."""
    found = [job for job in release_objects(env, "Job") if metadata_name(job).startswith(prefix)]
    if not found:
        pytest.skip(f"no Job {prefix}* in the Helm release: the chart renders it only with the keycloak-operator jobs")
    return found[0]


def can_use_admin_api(env: Environment, admin: Callable[[], KeycloakAdmin], secret: str) -> bool:
    """Whether the operator's service account token is accepted by Keycloak's admin API."""
    operator = KeycloakAdmin(env.session(cookies=False), admin().url, "master", (OPERATOR, secret), is_client=True)
    try:
        operator.server_info()
    except UnexpectedStatusError:
        return False
    return True


def rerun(env: Environment, source: JsonObject, name: str) -> None:
    """Rerun the release's Job; AssertionError with its log when it does not complete in JOB_SECONDS."""
    try:
        rerun_job(env.kube, source, name, JOB_SECONDS)
    except KubeError as error:
        msg = f"{metadata_name(source)} did not complete within {JOB_SECONDS} s: {error}"
        raise AssertionError(msg) from error


@pytest.mark.destructive
@pytest.mark.source(
    "podiumd-tests",
    "Jira IN-4044: on an upgrade to Keycloak 26.8.2+ the master realm import got 401: the operator client, made over"
    " REST before, lacked client scope kc-admin-api.",
)
@pytest.mark.scenario("""
    Given the Keycloak operator's service account logs in but lacks the client scope the admin API asks for
    When the chart's jobs that enable the admin user and set up that service account run, as in a deploy
    Then the service account can use the admin API again
    And the chart's import of the master realm completes
""")
def test_operator_service_account_without_admin_api_scope_is_repaired(
    podiumd_env: Environment, registry: ResourceRegistry
) -> None:
    """ensure-keycloak-operator-sa gives the operator's client scope kc-admin-api back; the master import completes."""
    admin_user, source = release_job(podiumd_env, ADMIN_USER_JOB), release_job(podiumd_env, OPERATOR_JOB)
    imports = release_job(podiumd_env, IMPORT_JOB)
    admin = master_otp.service_admin(podiumd_env, registry)
    client = admin().client(OPERATOR)
    scope = admin().client_scopes().get(master_otp.ADMIN_API_SCOPE)
    if client is None or scope is None:
        pytest.skip(
            f"master has no {OPERATOR} client or no client scope {master_otp.ADMIN_API_SCOPE} (Keycloak < 26.8.2)"
        )
    uuid, secret = str(client["id"]), admin().client_secret(str(client["id"]))
    admin().set_default_scope(uuid, scope, attached=False)
    registry.add(
        f"{master_otp.ADMIN_API_SCOPE} on {OPERATOR}", lambda: admin().set_default_scope(uuid, scope, attached=True)
    )
    assert not can_use_admin_api(podiumd_env, admin, secret), f"{OPERATOR} uses the admin API without its scope"
    # In the order of a deploy.
    rerun(podiumd_env, admin_user, registry.tagged("ensure-admin-user"))
    rerun(podiumd_env, source, registry.tagged("ensure-operator-sa"))
    assert can_use_admin_api(podiumd_env, admin, secret), f"{metadata_name(source)} did not repair {OPERATOR}"
    rerun(podiumd_env, imports, registry.tagged("import-master-realm"))
