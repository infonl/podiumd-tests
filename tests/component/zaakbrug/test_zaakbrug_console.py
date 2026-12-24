"""ZaakBrug's Frank!Framework console: a Keycloak login (podiumd 4.10), or no login and no public host (4.11.0)."""

from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
import requests

from podiumd_tests.bootstrap.steps import ADMIN
from podiumd_tests.bootstrap.steps import KCC
from podiumd_tests.browser import browser_session
from podiumd_tests.browser import keycloak_login
from podiumd_tests.kube import LOOPBACK
from podiumd_tests.responses import expect_status
from podiumd_tests.responses import url_host
from podiumd_tests.zaakbrug import CONSOLE
from podiumd_tests.zaakbrug import SERVER_INFO
from podiumd_tests.zaakbrug import has_console_login

if TYPE_CHECKING:
    from collections.abc import Callable

    from playwright.sync_api import Page

    from podiumd_tests.bootstrap.keycloak import KeycloakUser
    from podiumd_tests.environment import Environment

pytestmark = [pytest.mark.component, pytest.mark.requires("zaakbrug")]

# The console's Service port.
CONSOLE_PORT = 80
NO_LOGIN = "ZaakBrug's console has no login (podiumd 4.11.0, helm-charts #851): it opens only by port-forward"
WITH_LOGIN = "ZaakBrug's console has a Keycloak login (before podiumd 4.11.0): it has a public host"


@pytest.fixture(scope="module", name="console_with_login")
def fixture_console_with_login(podiumd_env: Environment) -> None:
    """Skip unless ZaakBrug's console has a login."""
    if not has_console_login(podiumd_env):
        pytest.skip(NO_LOGIN)


@pytest.fixture(scope="module", name="console_without_login")
def fixture_console_without_login(podiumd_env: Environment) -> None:
    """Skip when ZaakBrug's console has a login."""
    if has_console_login(podiumd_env):
        pytest.skip(WITH_LOGIN)


def console_login(page: Page, env: Environment, user: KeycloakUser) -> requests.Session:
    """Open ZaakBrug's console, log in on Keycloak's form, and return the browser's session on ZaakBrug."""
    zaakbrug = env.profile.urls["zaakbrug"]
    page.goto(zaakbrug + CONSOLE)
    keycloak_login(page, user.username, env.credentials.get(user.store_key))
    page.wait_for_url(lambda url: url_host(url) == url_host(zaakbrug) and CONSOLE in url)
    return browser_session(page, env)


@pytest.mark.ui
@pytest.mark.usefixtures("console_with_login")
@pytest.mark.requires("keycloak")
@pytest.mark.source(
    "podiumd-tests",
    "podiumd-infra rotates the console's Keycloak client secret; only a real login proves the code exchange.",
)
@pytest.mark.scenario("""
    Given a user with ZaakBrug's console role zaakbrug_admin
    When the user opens ZaakBrug's console and logs in through Keycloak
    Then the console opens
    And Frank!Framework's API answers with ZaakBrug's server information
""")
def test_console_login_through_keycloak(
    page: Page, podiumd_env: Environment, need_bootstrap: Callable[..., None]
) -> None:
    """The console's OIDC login ends in a session that Frank!Framework's API accepts."""
    need_bootstrap(ADMIN.name)
    http = console_login(page, podiumd_env, ADMIN)
    info = expect_status(http.get(podiumd_env.profile.urls["zaakbrug"] + SERVER_INFO), HTTPStatus.OK).json()
    assert info["instance"]["version"], info


@pytest.mark.ui
@pytest.mark.usefixtures("console_with_login")
@pytest.mark.requires("keycloak")
@pytest.mark.source(
    "podiumd-tests", "The console maps Keycloak client roles of zaakbrug to Frank!Framework roles; others get nothing."
)
@pytest.mark.scenario("""
    Given a user without a role of ZaakBrug's Keycloak client
    When the user logs in to ZaakBrug's console through Keycloak
    Then Frank!Framework's API refuses the user with Access Denied
""")
def test_console_refuses_a_user_without_a_zaakbrug_role(
    page: Page, podiumd_env: Environment, need_bootstrap: Callable[..., None]
) -> None:
    """A Keycloak user without a zaakbrug client role logs in but gets no data (Frank answers 500 Access Denied)."""
    need_bootstrap(KCC.name)
    http = console_login(page, podiumd_env, KCC)
    refused = http.get(podiumd_env.profile.urls["zaakbrug"] + SERVER_INFO)
    assert refused.status_code != HTTPStatus.OK, refused.text[:200]
    assert "Access Denied" in refused.text, refused.text[:200]


@pytest.mark.usefixtures("console_without_login")
@pytest.mark.parametrize("path", [CONSOLE, SERVER_INFO])
@pytest.mark.source("podiumd-tests", "helm-charts #851: ZaakBrug's console has no login, so no route may reach it.")
@pytest.mark.scenario("""
    Given ZaakBrug's console without a login
    When a caller asks ZaakBrug's address for the console or Frank!Framework's API
    Then the answer does not come from ZaakBrug
""")
def test_console_has_no_route(http: requests.Session, urls: dict[str, str], path: str) -> None:
    """ZaakBrug's URL (Frank!Gateway's host) answers the console paths with 404, not with ZaakBrug's console."""
    expect_status(http.get(urls["zaakbrug"] + path, allow_redirects=False), HTTPStatus.NOT_FOUND)


@pytest.mark.usefixtures("console_without_login")
@pytest.mark.requires("cluster")
@pytest.mark.source("podiumd-tests", "helm-charts #851: the console of an operator opens by kubectl port-forward.")
@pytest.mark.scenario("""
    Given ZaakBrug's console without a login
    When an operator opens it through a port-forward to ZaakBrug's Service
    Then Frank!Framework's API answers with ZaakBrug's server information
""")
def test_console_opens_by_port_forward(podiumd_env: Environment) -> None:
    """A port-forward to ZaakBrug's Service reaches Frank!Framework's API without a login."""
    service = podiumd_env.deployment_for("zaakbrug")
    with podiumd_env.kube.port_forward(service, CONSOLE_PORT) as port:
        answer = requests.get(f"http://{LOOPBACK}:{port}{SERVER_INFO}", timeout=30)
    assert expect_status(answer, HTTPStatus.OK).json()["instance"]["version"], answer.text[:200]
