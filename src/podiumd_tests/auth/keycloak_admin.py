"""Keycloak admin REST API: the calls bootstrap needs for test users."""

from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import cast
from urllib.parse import quote

from podiumd_tests.auth.keycloak import PasswordLogin
from podiumd_tests.auth.keycloak import admin_realm_url
from podiumd_tests.auth.keycloak import client_credentials_grant
from podiumd_tests.auth.keycloak import password_grant
from podiumd_tests.json_data import entries
from podiumd_tests.responses import expect_status
from podiumd_tests.security import conforming_password

if TYPE_CHECKING:
    import requests

    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject


def user_email(username: str) -> str:
    """Return the e-mail address create_user gives a user; Open Klant actors are matched on it."""
    return f"{username}@example.invalid"


def realm_of(env: Environment) -> str:
    """Return the realm the applications log in to (settings.keycloak_realm, default podiumd)."""
    return env.profile.settings.get("keycloak_realm", "podiumd")


def for_environment(env: Environment, realm: str | None = None) -> KeycloakAdmin:
    """Admin client for a realm (default: the environment's), logged in as the profile's Keycloak admin."""
    admin = (env.credentials.get("keycloak_admin_username"), env.credentials.get("keycloak_admin_password"))
    return KeycloakAdmin(env.session(cookies=False), admin_url(env), realm or realm_of(env), admin)


def admin_url(env: Environment) -> str:
    """Return Keycloak's admin URL: keycloak-admin when the profile has it, else keycloak."""
    return env.profile.urls.get("keycloak-admin") or env.profile.urls["keycloak"]


class KeycloakAdmin:  # noqa: PLR0904  # one method per Admin REST call
    """Admin calls on one realm, with a token of an admin user in the master realm."""

    def __init__(
        self, http: requests.Session, url: str, realm: str, admin: tuple[str, str], *, is_client: bool = False
    ) -> None:
        """With is_client, admin is a master service-account client: its login skips master's direct grant flow."""
        self.http: requests.Session = http
        self.realm: str = realm
        self.url: str = url
        self.base: str = admin_realm_url(url, realm)
        if is_client:
            token = client_credentials_grant(http, url, "master", admin)
        else:
            token = password_grant(http, url, "master", PasswordLogin("admin-cli", *admin))
        self.headers: dict[str, str] = {"Authorization": f"Bearer {token}"}

    def server_info(self) -> JsonObject:
        """GET /admin/serverinfo: the server's version, themes and providers."""
        url = f"{self.url}/admin/serverinfo"
        return cast("JsonObject", expect_status(self.http.get(url, headers=self.headers), HTTPStatus.OK).json())

    def enabled_features(self) -> set[str]:
        """Names of the features the server reports enabled, such as IMPERSONATION or DEVICE_FLOW."""
        features = entries(self.server_info().get("features"))
        return {str(feature.get("name")) for feature in features if feature.get("enabled")}

    def representation(self) -> JsonObject:
        """Return the realm's own settings, e.g. smtpServer."""
        return cast("JsonObject", self._get(""))

    def user(self, username: str) -> JsonObject | None:
        """Return the user with exactly this username, or None."""
        users = cast("list[JsonObject]", self._get("/users", {"username": username, "exact": "true"}))
        return users[0] if users else None

    def user_id(self, username: str) -> str | None:
        """Id of the user with exactly this username, or None."""
        user = self.user(username)
        return str(user["id"]) if user else None

    def users(self, search: str) -> list[JsonObject]:
        """Return the users whose username, e-mail or name contains the text."""
        count = self.count_users(search)
        return cast(
            "list[JsonObject]",
            self._get("/users", {"search": search, "max": str(count), "briefRepresentation": "true"}),
        )

    def count_users(self, search: str) -> int:
        """How many users' username, e-mail or name contains the text."""
        return cast("int", self._get("/users/count", {"search": search}))

    def create_user(
        self,
        username: str,
        password: str,
        attributes: dict[str, list[str]],
        name: tuple[str, str] | None = None,
    ) -> str:
        """Create an enabled user without required actions, by default named PodiumD <username>; its id."""
        body = {**_user_body(username, attributes, name), "credentials": [_password_credential(password)]}
        self._send("POST", "/users", body, HTTPStatus.CREATED)
        user_id = self.user_id(username)
        if user_id is None:
            msg = f"user {username} not found after creating it"
            raise LookupError(msg)
        # Keycloak adds the realm's default required actions on create, whatever the body says
        # (PodiumD's realm makes CONFIGURE_TOTP one); clear them with an update.
        self._send("PUT", f"/users/{user_id}", _user_body(username, attributes, name), HTTPStatus.NO_CONTENT)
        return user_id

    def save_user(
        self,
        username: str,
        password: str,
        attributes: dict[str, list[str]],
        name: tuple[str, str] | None = None,
    ) -> str:
        """Create the user, or update an existing one in place with a new password; its id.

        Updating keeps the user's id, the sub claim apps may have made their own account from.
        """
        user_id = self.user_id(username)
        if user_id is None:
            return self.create_user(username, password, attributes, name)
        self._send("PUT", f"/users/{user_id}", _user_body(username, attributes, name), HTTPStatus.NO_CONTENT)
        self._send("PUT", f"/users/{user_id}/reset-password", _password_credential(password), HTTPStatus.NO_CONTENT)
        return user_id

    def new_password(self) -> str:
        """Return a random password that the realm's passwordPolicy accepts."""
        return conforming_password(str(self.representation().get("passwordPolicy") or ""))

    def password_refusal(self, user_id: str, password: str) -> str | None:
        """Keycloak's reason to refuse the password as the user's new one; None when it takes it."""
        response = self.http.put(
            f"{self.base}/users/{user_id}/reset-password", json=_password_credential(password), headers=self.headers
        )
        if response.status_code == HTTPStatus.NO_CONTENT:
            return None
        body = expect_status(response, HTTPStatus.BAD_REQUEST).json()
        return str(body.get("error_description") or body.get("error"))

    def login_errors(self, user_id: str) -> list[JsonObject]:
        """Return the realm's recorded LOGIN_ERROR events of a user, newest first."""
        return entries(self._get("/events", {"user": user_id, "type": "LOGIN_ERROR"}))

    def brute_force_status(self, user_id: str) -> JsonObject:
        """Keycloak's brute-force detection state of a user: disabled (locked), numFailures."""
        return cast("JsonObject", self._get(f"/attack-detection/brute-force/users/{user_id}"))

    def delete_user(self, user_id: str) -> None:
        """Delete a user."""
        self._send("DELETE", f"/users/{user_id}", None)

    def delete_user_named(self, username: str) -> None:
        """Delete the user with this username, if it exists."""
        user_id = self.user_id(username)
        if user_id:
            self.delete_user(user_id)

    def identity_providers(self) -> list[JsonObject]:
        """Return the realm's identity providers (brokering)."""
        return cast("list[JsonObject]", self._get("/identity-provider/instances"))

    def identity_provider_mappers(self, alias: str) -> list[JsonObject]:
        """Return the mappers of one identity provider."""
        return cast("list[JsonObject]", self._get(f"/identity-provider/instances/{alias}/mappers"))

    def realm_roles(self, names: tuple[str, ...]) -> list[JsonObject]:
        """Return the realm roles with these names that exist."""
        roles = cast("list[JsonObject]", self._get("/roles"))
        return [role for role in roles if role.get("name") in names]

    def role(self, name: str, client_uuid: str | None = None) -> JsonObject | None:
        """Return a realm role, or a role of the client with this uuid, with its attributes; None when absent."""
        path = f"/clients/{client_uuid}/roles" if client_uuid else "/roles"
        roles = cast("list[JsonObject]", self._get(path, {"search": name, "briefRepresentation": "false"}))
        return next((role for role in roles if role.get("name") == name), None)

    def create_role(
        self,
        name: str,
        client_uuid: str | None = None,
        attributes: dict[str, list[str]] | None = None,
    ) -> None:
        """Create a realm role, or a role of the client with this uuid."""
        path = f"/clients/{client_uuid}/roles" if client_uuid else "/roles"
        self._send("POST", path, {"name": name, "attributes": attributes or {}}, HTTPStatus.CREATED)

    def delete_role(self, name: str, client_uuid: str | None = None) -> None:
        """Delete a realm role, or a role of the client with this uuid."""
        self._send("DELETE", f"/clients/{client_uuid}/roles/{name}" if client_uuid else f"/roles/{name}", None)

    def realm_role_users(self, name: str) -> list[JsonObject]:
        """Return the users a realm role is mapped to directly."""
        return entries(self._get(f"/roles/{quote(name)}/users"))

    def user_realm_roles(self, user_id: str) -> set[str]:
        """Names of the realm roles mapped directly to a user."""
        return {
            str(role.get("name"))
            for role in cast("list[JsonObject]", self._get(f"/users/{user_id}/role-mappings/realm"))
        }

    def user_groups(self, user_id: str) -> set[str]:
        """Names of a user's groups."""
        return {str(group.get("name")) for group in cast("list[JsonObject]", self._get(f"/users/{user_id}/groups"))}

    def add_realm_roles(self, user_id: str, roles: list[JsonObject]) -> None:
        """Map realm roles to a user."""
        if roles:
            self._send("POST", f"/users/{user_id}/role-mappings/realm", roles)

    def client(self, client_id: str) -> JsonObject | None:
        """Return the client with this clientId, or None."""
        clients = cast("list[JsonObject]", self._get("/clients", {"clientId": client_id}))
        return clients[0] if clients else None

    def client_role(self, client_id: str, role: str) -> tuple[str, JsonObject] | None:
        """(client uuid, role) when the client and its role exist."""
        client = self.client(client_id)
        if client is None:
            return None
        uuid = str(client["id"])
        roles = cast("list[JsonObject]", self._get(f"/clients/{uuid}/roles"))
        found = next((candidate for candidate in roles if candidate.get("name") == role), None)
        return (uuid, found) if found else None

    def user_client_roles(self, user_id: str, client_uuid: str) -> set[str]:
        """Names of one client's roles mapped directly to a user."""
        path = f"/users/{user_id}/role-mappings/clients/{client_uuid}"
        return {str(role.get("name")) for role in cast("list[JsonObject]", self._get(path))}

    def add_client_role(self, user_id: str, client_uuid: str, role: JsonObject) -> None:
        """Map one client role to a user."""
        self._send("POST", f"/users/{user_id}/role-mappings/clients/{client_uuid}", [role])

    def group_id(self, name: str) -> str | None:
        """Id of the top-level group with this name, or None."""
        groups = cast("list[JsonObject]", self._get("/groups", {"search": name, "exact": "true"}))
        return next((str(group["id"]) for group in groups if group.get("name") == name), None)

    def join_group(self, user_id: str, group_id: str) -> None:
        """Add a user to a group."""
        self._send("PUT", f"/users/{user_id}/groups/{group_id}", None)

    def leave_group(self, user_id: str, group_id: str) -> None:
        """Remove a user from a group."""
        self._send("DELETE", f"/users/{user_id}/groups/{group_id}", None)

    def update_group(self, group_id: str, **fields: object) -> None:
        """Replace these fields of a group's representation, e.g. description or attributes."""
        group = cast("JsonObject", self._get(f"/groups/{group_id}"))
        self._send("PUT", f"/groups/{group_id}", {**group, **fields})

    def create_group(self, name: str, realm_roles: tuple[str, ...]) -> str:
        """Create a top-level group with these realm roles; its id."""
        self._send("POST", "/groups", {"name": name}, HTTPStatus.CREATED)
        group = self.group_id(name)
        if group is None:
            msg = f"group {name} not found after creating it"
            raise LookupError(msg)
        self._send("POST", f"/groups/{group}/role-mappings/realm", self.realm_roles(realm_roles))
        return group

    def delete_group(self, group_id: str) -> None:
        """Delete a group; its members stay."""
        self._send("DELETE", f"/groups/{group_id}", None)

    def delete_group_named(self, name: str) -> None:
        """Delete the top-level group with this name, if it exists."""
        group_id = self.group_id(name)
        if group_id:
            self.delete_group(group_id)

    def create_client(self, client: JsonObject) -> str:
        """Create a client; its uuid."""
        self._send("POST", "/clients", client, HTTPStatus.CREATED)
        created = self.client(str(client["clientId"]))
        if created is None:
            msg = f"client {client['clientId']} not found after creating it"
            raise LookupError(msg)
        return str(created["id"])

    def delete_client(self, client_uuid: str) -> None:
        """Delete a client, with its service-account user."""
        self._send("DELETE", f"/clients/{client_uuid}", None)

    def service_account_user_id(self, client_uuid: str) -> str:
        """Return the id of a client's service-account user."""
        return str(cast("JsonObject", self._get(f"/clients/{client_uuid}/service-account-user"))["id"])

    def any_service_account_user_id(self) -> str | None:
        """Id of the service-account user of the realm's first client that has one; None when no client has one."""
        clients = cast("list[JsonObject]", self._get("/clients"))
        uuid = next((str(client["id"]) for client in clients if client.get("serviceAccountsEnabled")), None)
        return self.service_account_user_id(uuid) if uuid else None

    def impersonation_status(self, user_id: str) -> int:
        """Status of POST impersonation of a user: 501 when feature impersonation is off.

        Keycloak checks the feature first, then answers 400 to a service-account user without starting a session.
        """
        return self.http.post(f"{self.base}/users/{user_id}/impersonation", headers=self.headers).status_code

    def flow_executions(self, flow_alias: str) -> list[JsonObject]:
        """Return the executions of an authentication flow and its sub-flows, in order."""
        return cast("list[JsonObject]", self._get(f"/authentication/flows/{quote(flow_alias)}/executions"))

    def set_requirement(self, flow_alias: str, execution: JsonObject, requirement: str) -> None:
        """Set an execution's requirement (REQUIRED, CONDITIONAL, DISABLED, ...) within a flow."""
        body = {**execution, "requirement": requirement}
        self._send("PUT", f"/authentication/flows/{quote(flow_alias)}/executions", body)

    def update_client(self, client: JsonObject) -> None:
        """Replace a client's representation (from client())."""
        self._send("PUT", f"/clients/{client['id']}", client)

    def client_secret(self, client_uuid: str) -> str:
        """Return a confidential client's secret."""
        return str(cast("JsonObject", self._get(f"/clients/{client_uuid}/client-secret"))["value"])

    def client_scopes(self) -> dict[str, str]:
        """Client scope name -> id."""
        scopes = cast("list[JsonObject]", self._get("/client-scopes"))
        return {str(scope["name"]): str(scope["id"]) for scope in scopes}

    def create_client_scope(self, scope: JsonObject) -> str:
        """Create a client scope; its id."""
        self._send("POST", "/client-scopes", scope, HTTPStatus.CREATED)
        return self.client_scopes()[str(scope["name"])]

    def delete_client_scope(self, scope_id: str) -> None:
        """Delete a client scope, with its mappers and client attachments."""
        self._send("DELETE", f"/client-scopes/{scope_id}", None)

    def scope_mappers(self, scope_id: str) -> dict[str, str]:
        """Protocol mapper name -> id of a client scope."""
        mappers = cast("list[JsonObject]", self._get(f"/client-scopes/{scope_id}/protocol-mappers/models"))
        return {str(mapper["name"]): str(mapper["id"]) for mapper in mappers}

    def add_scope_mapper(self, scope_id: str, mapper: JsonObject) -> None:
        """Add a protocol mapper to a client scope."""
        self._send("POST", f"/client-scopes/{scope_id}/protocol-mappers/models", mapper, HTTPStatus.CREATED)

    def delete_scope_mapper(self, scope_id: str, mapper_id: str) -> None:
        """Delete one protocol mapper of a client scope."""
        self._send("DELETE", f"/client-scopes/{scope_id}/protocol-mappers/models/{mapper_id}", None)

    def client_scope_names(self, client_uuid: str) -> set[str]:
        """Names of the default and optional client scopes of a client."""
        found: set[str] = set()
        for kind in ("default-client-scopes", "optional-client-scopes"):
            found |= {
                str(scope["name"]) for scope in cast("list[JsonObject]", self._get(f"/clients/{client_uuid}/{kind}"))
            }
        return found

    def set_default_scope(self, client_uuid: str, scope_id: str, *, attached: bool) -> None:
        """Attach a client scope to a client as default (every token of the client gets it), or detach it."""
        self._send("PUT" if attached else "DELETE", f"/clients/{client_uuid}/default-client-scopes/{scope_id}", None)

    def set_optional_scope(self, client_uuid: str, scope_id: str, *, attached: bool) -> None:
        """Attach a client scope to a client as optional, or detach it."""
        self._send("PUT" if attached else "DELETE", f"/clients/{client_uuid}/optional-client-scopes/{scope_id}", None)

    def _get(self, path: str, params: dict[str, str] | None = None) -> object:
        response = self.http.get(self.base + path, params=params, headers=self.headers)
        return expect_status(response, HTTPStatus.OK).json()

    def _send(self, method: str, path: str, body: object, *expected: int) -> None:
        response = self.http.request(method, self.base + path, json=body, headers=self.headers)
        expect_status(response, *(expected or (HTTPStatus.NO_CONTENT,)))


def _user_body(
    username: str,
    attributes: dict[str, list[str]],
    name: tuple[str, str] | None,
) -> JsonObject:
    """Return an enabled user without required actions, by default named PodiumD <username>."""
    first, last = name or ("PodiumD", username)
    return {
        "username": username,
        "enabled": True,
        "email": user_email(username),
        "emailVerified": True,
        "firstName": first,
        "lastName": last,
        "attributes": attributes,
        "requiredActions": [],
    }


def _password_credential(password: str) -> JsonObject:
    return {"type": "password", "value": password, "temporary": False}
