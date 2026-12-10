"""Keycloak realms: discovery, signing keys, grant types (TA regression 91), security policy and server features."""

from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING
from urllib.parse import urlencode

import pytest

from podiumd_tests.auth.keycloak import TokenError
from podiumd_tests.auth.keycloak import discovery_url
from podiumd_tests.auth.keycloak import form_login
from podiumd_tests.auth.keycloak import realm_url
from podiumd_tests.auth.keycloak_admin import for_environment
from podiumd_tests.auth.keycloak_admin import realm_of
from podiumd_tests.defects import DefectSymptomError
from podiumd_tests.defects import symptom
from podiumd_tests.json_data import entries
from podiumd_tests.responses import expect_status
from podiumd_tests.responses import url_host
from podiumd_tests.security import policy_breaking_passwords
from podiumd_tests.security import realm_policy_gaps

if TYPE_CHECKING:
    import requests

    from podiumd_tests.environment import Environment
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [pytest.mark.component, pytest.mark.requires("keycloak")]

ACCOUNT_CLIENTS = ("account", "account-console")
# Server info names of the features podiumd turns off (keycloak.features.disabled).
UNUSED_FEATURES = frozenset(("IMPERSONATION", "DEVICE_FLOW", "CIBA"))
# The device flow's and CIBA's endpoints. With the feature on, an unknown client gets 401 invalid_client; Keycloak
# 26.8 keeps CIBA in the discovery document when the feature is off, so the endpoints themselves are checked.
FLOW_ENDPOINTS = ("/protocol/openid-connect/auth/device", "/protocol/openid-connect/ext/ciba/auth")


@pytest.fixture(name="realm")
def fixture_realm(podiumd_env: Environment) -> str:
    """The realm the applications log in to (settings.keycloak_realm, default podiumd)."""
    return realm_of(podiumd_env)


@pytest.mark.source(
    "TA regression/91-fb-keycloak-realm-snapshot.spec.ts",
    "Snapshot of realm podiumd's public endpoints, so a deploy that loses the realm or breaks its URLs is caught.",
)
@pytest.mark.scenario("""
    When the OIDC discovery document of the Keycloak realm the applications log in to is read
    Then it names the issuer, token, authorization and JWKS endpoints
    And the issuer is on the Keycloak host
    And the realm supports the authorization code and password grants
""")
def test_discovery_document(http: requests.Session, urls: dict[str, str], realm: str) -> None:
    """The realm publishes its endpoints on the Keycloak host, and supports the code and password grants."""
    config = http.get(discovery_url(urls["keycloak"], realm)).json()
    for key in ("issuer", "token_endpoint", "authorization_endpoint", "jwks_uri"):
        assert config[key], key
    assert url_host(str(config["issuer"])) == url_host(urls["keycloak"])
    assert {"authorization_code", "password"} <= set(config["grant_types_supported"])


@pytest.mark.source(
    "TA regression/91-fb-keycloak-realm-snapshot.spec.ts",
    "Snapshot of realm podiumd's public endpoints, so a deploy that loses the realm or breaks its URLs is caught.",
)
@pytest.mark.scenario("""
    When the signing keys of the Keycloak realm the applications log in to are read
    Then the realm publishes at least one signing key, each with a key type
    And the realm publishes its public key
""")
def test_signing_keys(http: requests.Session, urls: dict[str, str], realm: str) -> None:
    """The realm has a public key and at least one signing key in its JWKS."""
    config = http.get(discovery_url(urls["keycloak"], realm)).json()
    keys = entries(http.get(str(config["jwks_uri"])).json()["keys"])
    assert keys
    assert all(k.get("kty") for k in keys)
    realm_info = http.get(realm_url(urls["keycloak"], realm)).json()
    assert (realm_info["realm"], bool(realm_info["public_key"])) == (realm, True)


@pytest.mark.source(
    "PI test_4_9_0_upgrade.py",
    "Keycloak's bootstrap admin (Secret keycloak-podiumd-admin, Job ensurePodiumdAdminUser) works against the admin"
    " REST API.",
)
@pytest.mark.scenario("""
    Given Keycloak's bootstrap admin
    When the admin asks the Keycloak admin API for the server info
    Then Keycloak returns its system info
""")
def test_bootstrap_admin_reads_the_server_info(podiumd_env: Environment) -> None:
    """The admin of secrets keycloak_admin_username and keycloak_admin_password gets /admin/serverinfo."""
    assert for_environment(podiumd_env, "master").server_info().get("systemInfo")


@pytest.mark.parametrize("which", ["login", "master"])
@pytest.mark.source(
    "podiumd-tests",
    "Security baseline: the realm meets podiumd's realm templates for brute force, token lifespan and events.",
)
@pytest.mark.scenario("""
    Given the Keycloak realm the applications log in to, or the realm master
    When its settings are read
    Then it locks out password guessing and requires a minimum password length
    And it keeps access tokens short and revokes used refresh tokens
    And it logs login and admin events and requires TLS with HSTS
""")
def test_realm_meets_the_security_policy(podiumd_env: Environment, which: str) -> None:
    """The realm locks out password guessing, keeps tokens short and logs events, as podiumd's realm templates do."""
    realm = realm_of(podiumd_env) if which == "login" else "master"
    gaps = realm_policy_gaps(for_environment(podiumd_env, realm).representation())
    assert not gaps, f"realm {realm}: {'; '.join(gaps)}"


@pytest.mark.parametrize(
    "which",
    [
        "login",
        pytest.param(
            "master",
            # Not strict: an environment deployed from the 4.11.0 chart branch with helm-charts #792 passes.
            marks=pytest.mark.xfail(
                strict=False,
                raises=DefectSymptomError,
                reason="[podiumd-chart-57] podiumd 4.11.0 keeps clients account and account-console of realm master"
                " enabled; helm-charts #792, unreleased",
            ),
        ),
    ],
)
@pytest.mark.source("podiumd-tests", "Security baseline: no realm offers the Keycloak account console.")
@pytest.mark.check_env("certificates", "disable clients account and account-console of the realm")
@pytest.mark.scenario("""
    Given the Keycloak realm the applications log in to, or the realm master
    When an anonymous user opens the realm's account console
    Then Keycloak answers 404 Not Found
    And the realm's clients account and account-console are disabled
""")
def test_realm_has_no_account_console(
    podiumd_env: Environment, http: requests.Session, urls: dict[str, str], which: str
) -> None:
    """The realm's account console answers 404 and its clients account and account-console are disabled."""
    realm = realm_of(podiumd_env) if which == "login" else "master"
    admin = for_environment(podiumd_env, realm)
    with symptom():
        expect_status(http.get(realm_url(urls["keycloak"], realm, "/account/")), HTTPStatus.NOT_FOUND)
        enabled = [name for name in ACCOUNT_CLIENTS if (admin.client(name) or {}).get("enabled")]
        assert not enabled, f"realm {realm}: clients {enabled} are enabled"


# Not strict: an environment deployed from the 4.11.0 chart branch with helm-charts #792 passes.
@pytest.mark.xfail(
    strict=False,
    raises=DefectSymptomError,
    reason="[podiumd-chart-57] podiumd 4.11.0 runs Keycloak with features impersonation, device-flow and ciba on;"
    " helm-charts #792, unreleased",
)
@pytest.mark.source(
    "podiumd-tests", "Security baseline: Keycloak runs without the features no PodiumD client uses (podiumd-chart-57)."
)
@pytest.mark.check_env("certificates", "set keycloak.features.disabled to impersonation, device-flow and ciba")
@pytest.mark.scenario("""
    When Keycloak's server info is read
    Then the features impersonation, device flow and CIBA are off
    And the realm the applications log in to serves no device or CIBA endpoint
    And Keycloak refuses to impersonate a user of that realm, as the feature is off
""")
def test_unused_keycloak_features_are_off(
    podiumd_env: Environment, http: requests.Session, urls: dict[str, str], realm: str
) -> None:
    """Keycloak reports impersonation, device flow and CIBA off; the realm serves and allows none of them."""
    admin = for_environment(podiumd_env, realm)
    # Keycloak never impersonates a service account: no session starts, with or without the feature.
    user_id = admin.any_service_account_user_id()
    if user_id is None:
        pytest.skip(f"realm {realm} has no client with a service account")
    answers = {
        path: http.post(realm_url(urls["keycloak"], realm, path), data={"client_id": "ptest-unknown"}).status_code
        for path in FLOW_ENDPOINTS
    }
    with symptom():
        enabled = sorted(admin.enabled_features() & UNUSED_FEATURES)
        assert not enabled, f"Keycloak has features {enabled} enabled"
        served = {path: status for path, status in answers.items() if status == HTTPStatus.UNAUTHORIZED}
        assert not served, f"realm {realm} serves {served} (401 invalid_client: the endpoint checks clients)"
        status = admin.impersonation_status(user_id)
        assert status == HTTPStatus.NOT_IMPLEMENTED, f"impersonation in realm {realm} answered {status}, expected 501"


@pytest.mark.source(
    "podiumd-tests", "Security baseline: the realm's brute-force protection locks a user out after wrong passwords."
)
@pytest.mark.source("hosting COMP028-compliance", "All authentication attempts MUST be logged.")
@pytest.mark.scenario("""
    Given a new user in the Keycloak realm the applications log in to
    When someone logs in with a wrong password as often as the realm allows
    Then Keycloak refuses each of these logins and records each as a login error of the user
    And Keycloak locks the user out
    And Keycloak refuses a login with the right password too
""")
def test_password_guessing_locks_the_user_out(
    podiumd_env: Environment, urls: dict[str, str], realm: str, registry: ResourceRegistry
) -> None:
    """After failureFactor wrong passwords, each recorded as LOGIN_ERROR, Keycloak locks the user and refuses the right one."""
    admin = for_environment(podiumd_env, realm)
    username, password = registry.tagged("lockout"), admin.new_password()
    user_id = admin.create_user(username, password, {})
    registry.add(f"keycloak user {username}", lambda: admin.delete_user(user_id))
    # The realm's admin console client shows the login form without an app in between; it exists in every
    # realm, where the account client may be disabled. It requires PKCE (challenge: RFC 7636's example).
    console = urls.get("keycloak-admin") or urls["keycloak"]
    query = {
        "client_id": "security-admin-console",
        "response_type": "code",
        "redirect_uri": f"{console}/admin/{realm}/console/",
        "code_challenge": "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM",
        "code_challenge_method": "S256",
    }
    login = realm_url(urls["keycloak"], realm, f"/protocol/openid-connect/auth?{urlencode(query)}")
    for _ in range(int(str(admin.representation()["failureFactor"]))):
        with pytest.raises(TokenError, match="refused the login"):
            form_login(podiumd_env.session(), login, username, "ptest-wrong-password")
    assert admin.brute_force_status(user_id)["disabled"] is True
    assert len(admin.login_errors(user_id)) >= int(str(admin.representation()["failureFactor"]))
    with pytest.raises(TokenError, match="refused the login"):
        form_login(podiumd_env.session(), login, username, password)


@pytest.mark.tc("FB-004")
@pytest.mark.source("draaiboek FB-004", "Local municipal policy can be applied to the username and password regime.")
@pytest.mark.scenario("""
    Given a new user in the Keycloak realm the applications log in to
    And the realm's password policy has counted rules, such as a minimum length or digits
    When the user's password is set to one that misses a single rule by one
    Then Keycloak refuses that password, for every rule
""")
def test_realm_enforces_its_password_policy(podiumd_env: Environment, realm: str, registry: ResourceRegistry) -> None:
    """Keycloak refuses a new password that misses one counted rule of the realm's passwordPolicy by one."""
    admin = for_environment(podiumd_env, realm)
    policy = str(admin.representation().get("passwordPolicy") or "")
    breaking = policy_breaking_passwords(policy)
    assert breaking, f"realm {realm} has no counted password rules: {policy!r}"
    username = registry.tagged("policy")
    user_id = admin.create_user(username, admin.new_password(), {})
    registry.add(f"keycloak user {username}", lambda: admin.delete_user(user_id))
    accepted = [rule for rule, password in breaking.items() if admin.password_refusal(user_id, password) is None]
    assert not accepted, f"realm {realm} accepted a password breaking {accepted} of {policy!r}"
