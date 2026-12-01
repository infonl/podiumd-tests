"""Unit tests for the Keycloak admin REST client."""

import json

import pytest
import requests

from podiumd_tests.auth.keycloak_admin import KeycloakAdmin

KC = "https://kc.test"
REALM = "/admin/realms/podiumd"
TOKEN = {"POST /realms/master/protocol/openid-connect/token": (200, {"access_token": "t"})}


@pytest.fixture
def admin(fake_http):
    """A KeycloakAdmin on fake_http; install(answers) returns it and the Sent requests."""

    def install(answers):
        sent = fake_http({**TOKEN, **{f"{m} {REALM}{p}": a for (m, p), a in answers.items()}})
        return KeycloakAdmin(requests.Session(), KC, "podiumd", ("admin", "pw")), sent

    return install


def calls(sent):
    return [f"{s.method} {s.url.split('?')[0].removeprefix(KC + REALM)}" for s in sent[1:]]


def test_create_user_clears_the_default_required_actions(admin):
    keycloak, sent = admin(
        {
            ("POST", "/users"): (201, None),
            ("GET", "/users"): (200, [{"id": "u1"}]),
            ("PUT", "/users/u1"): (204, None),
        }
    )
    assert keycloak.create_user("ptest-u", "pw", {}) == "u1"
    assert calls(sent) == ["POST /users", "GET /users", "PUT /users/u1"]
    assert json.loads(sent[1].body)["credentials"][0]["value"] == "pw"


def test_save_user_updates_an_existing_user_in_place(admin):
    keycloak, sent = admin(
        {
            ("GET", "/users"): (200, [{"id": "u1"}]),
            ("PUT", "/users/u1"): (204, None),
            ("PUT", "/users/u1/reset-password"): (204, None),
        }
    )
    assert keycloak.save_user("ptest-u", "pw", {}) == "u1"
    assert calls(sent) == ["GET /users", "PUT /users/u1", "PUT /users/u1/reset-password"]


def test_save_user_creates_a_missing_user(admin, monkeypatch):
    keycloak, _ = admin({("GET", "/users"): (200, [])})
    monkeypatch.setattr(keycloak, "create_user", lambda *_args: "new")
    assert keycloak.save_user("ptest-u", "pw", {}) == "new"


def test_create_user_that_does_not_appear_is_an_error(admin):
    keycloak, _ = admin({("POST", "/users"): (201, None), ("GET", "/users"): (200, [])})
    with pytest.raises(LookupError, match="user ptest-u not found after creating it"):
        keycloak.create_user("ptest-u", "pw", {})


def test_users_asks_for_all_matches(admin):
    keycloak, sent = admin({("GET", "/users/count"): (200, 2), ("GET", "/users"): (200, [{"id": "a"}, {"id": "b"}])})
    assert [u["id"] for u in keycloak.users("ptest-")] == ["a", "b"]
    assert "max=2" in sent[-1].url


@pytest.mark.parametrize(
    ("status", "body", "refusal"),
    [(204, None, None), (400, {"error": "invalidPasswordMinLengthMessage"}, "invalidPasswordMinLengthMessage")],
)
def test_password_refusal(admin, status, body, refusal):
    keycloak, _ = admin({("PUT", "/users/u1/reset-password"): (status, body)})
    assert keycloak.password_refusal("u1", "pw") == refusal


def test_client_role_of_a_missing_client_is_none(admin):
    keycloak, _ = admin({("GET", "/clients"): (200, [])})
    assert keycloak.client_role("zac", "behandelaar") is None


def test_create_client_scope_returns_its_id(admin):
    keycloak, sent = admin(
        {("POST", "/client-scopes"): (201, None), ("GET", "/client-scopes"): (200, [{"name": "s", "id": "s1"}])}
    )
    assert keycloak.create_client_scope({"name": "s"}) == "s1"
    assert calls(sent) == ["POST /client-scopes", "GET /client-scopes"]


def test_single_calls_use_their_admin_paths(admin):
    keycloak, sent = admin(
        {
            ("GET", "/attack-detection/brute-force/users/u1"): (200, {"disabled": False}),
            ("GET", "/events"): (200, [{"type": "LOGIN_ERROR", "userId": "u1"}]),
            ("GET", "/clients/c1/client-secret"): (200, {"value": "s3cret"}),
            ("DELETE", "/users/u1"): (204, None),
            ("PUT", "/users/u1/groups/g1"): (204, None),
            ("DELETE", "/client-scopes/s1"): (204, None),
        }
    )
    assert keycloak.brute_force_status("u1") == {"disabled": False}
    assert keycloak.login_errors("u1") == [{"type": "LOGIN_ERROR", "userId": "u1"}]
    assert keycloak.client_secret("c1") == "s3cret"
    keycloak.delete_user("u1")
    keycloak.join_group("u1", "g1")
    keycloak.delete_client_scope("s1")
    assert calls(sent)[3:] == ["DELETE /users/u1", "PUT /users/u1/groups/g1", "DELETE /client-scopes/s1"]
    assert sent[-1].headers["Authorization"] == "Bearer t"


def test_create_group_maps_the_realm_roles_and_delete_group_removes_it(admin):
    keycloak, sent = admin(
        {
            ("POST", "/groups"): (201, None),
            ("GET", "/groups"): (200, [{"name": "ptest-g", "id": "g1"}]),
            ("GET", "/roles"): (200, [{"name": "r1", "id": "1"}, {"name": "r2", "id": "2"}]),
            ("POST", "/groups/g1/role-mappings/realm"): (204, None),
            ("DELETE", "/groups/g1"): (204, None),
        }
    )
    assert keycloak.create_group("ptest-g", ("r1",)) == "g1"
    keycloak.delete_group("g1")
    assert calls(sent) == [
        "POST /groups",
        "GET /groups",
        "GET /roles",
        "POST /groups/g1/role-mappings/realm",
        "DELETE /groups/g1",
    ]
    assert json.loads(sent[4].body) == [{"name": "r1", "id": "1"}]


def test_update_group_replaces_fields_of_its_representation_and_leave_group_removes_a_member(admin):
    keycloak, sent = admin(
        {
            ("GET", "/groups/g1"): (200, {"id": "g1", "name": "ptest-g", "attributes": {}}),
            ("PUT", "/groups/g1"): (204, None),
            ("DELETE", "/users/u1/groups/g1"): (204, None),
        }
    )
    keycloak.update_group("g1", description="Nieuw")
    keycloak.leave_group("u1", "g1")
    assert calls(sent) == ["GET /groups/g1", "PUT /groups/g1", "DELETE /users/u1/groups/g1"]
    assert json.loads(sent[2].body) == {"id": "g1", "name": "ptest-g", "attributes": {}, "description": "Nieuw"}


@pytest.mark.parametrize(
    ("found", "expected"),
    [([{"name": "ptest-g", "id": "g1"}], ["GET /groups", "DELETE /groups/g1"]), ([], ["GET /groups"])],
)
def test_delete_group_named_deletes_only_an_existing_group(admin, found, expected):
    keycloak, sent = admin({("GET", "/groups"): (200, found), ("DELETE", "/groups/g1"): (204, None)})
    keycloak.delete_group_named("ptest-g")
    assert calls(sent) == expected


def test_create_group_that_does_not_appear_is_an_error(admin):
    keycloak, _ = admin({("POST", "/groups"): (201, None), ("GET", "/groups"): (200, [])})
    with pytest.raises(LookupError, match="group ptest-g not found after creating it"):
        keycloak.create_group("ptest-g", ())


@pytest.mark.parametrize(
    ("found", "expected"), [([{"id": "u1"}], ["GET /users", "DELETE /users/u1"]), ([], ["GET /users"])]
)
def test_delete_user_named_deletes_only_an_existing_user(admin, found, expected):
    keycloak, sent = admin({("GET", "/users"): (200, found), ("DELETE", "/users/u1"): (204, None)})
    keycloak.delete_user_named("ptest-u")
    assert calls(sent) == expected


def test_server_info_is_outside_the_realm(fake_http):
    sent = fake_http({**TOKEN, "GET /admin/serverinfo": (200, {"systemInfo": {}})})
    assert KeycloakAdmin(requests.Session(), KC, "master", ("admin", "pw")).server_info() == {"systemInfo": {}}
    assert sent[-1].url == f"{KC}/admin/serverinfo"


def test_enabled_features_names_only_the_enabled_ones(fake_http):
    features = [{"name": "IMPERSONATION", "enabled": True}, {"name": "CIBA", "enabled": False}]
    fake_http({**TOKEN, "GET /admin/serverinfo": (200, {"features": features})})
    assert KeycloakAdmin(requests.Session(), KC, "master", ("admin", "pw")).enabled_features() == {"IMPERSONATION"}


@pytest.mark.parametrize(
    ("clients", "expected"),
    [([{"id": "c0"}, {"id": "c1", "serviceAccountsEnabled": True}], "sa1"), ([{"id": "c0"}], None)],
)
def test_any_service_account_user_id(admin, clients, expected):
    keycloak, _ = admin(
        {("GET", "/clients"): (200, clients), ("GET", "/clients/c1/service-account-user"): (200, {"id": "sa1"})}
    )
    assert keycloak.any_service_account_user_id() == expected


def test_impersonation_status_is_the_answer_of_keycloak(admin):
    keycloak, sent = admin({("POST", "/users/sa1/impersonation"): (501, {"error": "Feature not enabled"})})
    assert keycloak.impersonation_status("sa1") == 501
    assert calls(sent) == ["POST /users/sa1/impersonation"]


def test_a_service_account_admin_logs_in_with_client_credentials(fake_http):
    sent = fake_http(TOKEN)
    KeycloakAdmin(requests.Session(), KC, "master", ("ptest-client", "secret"), is_client=True)
    assert "grant_type=client_credentials" in str(sent[0].body)


def test_clients_and_flow_executions(admin):
    keycloak, sent = admin(
        {
            ("POST", "/clients"): (201, None),
            ("GET", "/clients"): (200, [{"id": "c1", "clientId": "ptest-c"}]),
            ("GET", "/clients/c1/service-account-user"): (200, {"id": "sa1"}),
            ("DELETE", "/clients/c1"): (204, None),
            ("GET", "/authentication/flows/direct%20grant/executions"): (
                200,
                [{"id": "e1", "requirement": "CONDITIONAL"}],
            ),
            ("PUT", "/authentication/flows/direct%20grant/executions"): (204, None),
        }
    )
    assert keycloak.create_client({"clientId": "ptest-c"}) == "c1"
    assert keycloak.service_account_user_id("c1") == "sa1"
    keycloak.delete_client("c1")
    executions = keycloak.flow_executions("direct grant")
    keycloak.set_requirement("direct grant", executions[0], "REQUIRED")
    assert json.loads(sent[-1].body) == {"id": "e1", "requirement": "REQUIRED"}
