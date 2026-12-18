"""Checks on OIDC login redirects, without logging in."""

from __future__ import annotations

import re

from http import HTTPStatus
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from podiumd_tests.auth.keycloak import form_login
from podiumd_tests.auth.keycloak import login_form_action
from podiumd_tests.components import DJANGO_APPS
from podiumd_tests.responses import UnexpectedStatusError
from podiumd_tests.responses import describe
from podiumd_tests.responses import expect_status
from podiumd_tests.responses import is_server_error
from podiumd_tests.responses import url_host

if TYPE_CHECKING:
    from collections.abc import Collection
    from collections.abc import Mapping

    import requests

    from podiumd_tests.environment import Environment

# A login with a pushed authorization request (request_uri) ends on login-actions/authenticate.
AUTH_PATH = re.compile(r"^/realms/(?P<realm>[^/]+)/(protocol/openid-connect/auth|login-actions/authenticate)$")
LOGIN_FORM = re.compile(r"(name|id)=[\"']username[\"']")

# Where an app's login starts. A Django admin may log in through Keycloak or only locally.
CHALLENGE = "/api/challenge?returnUrl=%2F"
AUTHENTICATE = "/oidc/authenticate/?next=/admin/"
LOGIN_PATHS = {
    **dict.fromkeys(DJANGO_APPS, AUTHENTICATE),
    "zac": "/",
    "kiss": CHALLENGE,
    "ita": CHALLENGE,
    "pabc": CHALLENGE,
    "openbeheer": "/auth/oidc/authenticate/?next=/",
    "openvtb": "/auth/oidc/authenticate/?next=/admin/",
    "referentielijsten": AUTHENTICATE,
    "zaakbrug": "/iaf/gui",
}
# An app with one replica busy with browser logins (Open Formulieren on kees00) can take longer than
# the session's default timeout to send its login redirect.
LOGIN_REDIRECT_TIMEOUT = 60
# A browser page navigation: ITA and PABC answer any other request on CHALLENGE with 401.
NAVIGATE = {"Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"}


class LoginPageError(AssertionError):
    """The response is not Keycloak's login form. An AssertionError, so pytest reports a test failure."""


def keycloak_hosts(urls: Mapping[str, str]) -> frozenset[str]:
    """Hosts of keycloak and keycloak-admin: a login redirect to either is a Keycloak login."""
    return frozenset(url_host(urls[component]) for component in ("keycloak", "keycloak-admin") if component in urls)


def has_keycloak_login(http: requests.Session, start_url: str, hosts: Collection[str]) -> bool:
    """Whether the login at start_url redirects to Keycloak; UnexpectedStatusError for a server error.

    A failing app must fail the test, not look like an app without a Keycloak login.
    """
    response = http.get(start_url, allow_redirects=False, timeout=LOGIN_REDIRECT_TIMEOUT)
    if is_server_error(response):
        msg = f"{describe(response)}: the app fails instead of answering its login"
        raise UnexpectedStatusError(msg)
    return response.is_redirect and url_host(response.headers["Location"]) in hosts


def keycloak_login_realm(response: requests.Response, keycloak_url: str) -> str:
    """Return the realm of the login form on Keycloak's public host the redirects ended on; LoginPageError otherwise.

    Keycloak sends a client it refuses (unknown redirect URI, invalid_scope) back to the app or to an error page.
    A login on another host (keycloak-admin, or a form posting to the realm's frontendUrl) misses Keycloak's login
    cookie: 400 "Restart login cookie not found".
    """
    expect_status(response, HTTPStatus.OK)
    final = urlsplit(response.url)
    if url_host(response.url) != url_host(keycloak_url):
        msg = f"ended on {response.url}, not on Keycloak's public host {url_host(keycloak_url)}"
        raise LoginPageError(msg)
    match = AUTH_PATH.match(final.path)
    if not match:
        msg = f"not a Keycloak login endpoint: {response.url}"
        raise LoginPageError(msg)
    _check_login_form(response)
    return match["realm"]


def _check_login_form(response: requests.Response) -> None:
    """LoginPageError unless the page has a login form that posts to its own host."""
    if not LOGIN_FORM.search(response.text):
        msg = f"no login form on {response.url}"
        raise LoginPageError(msg)
    action = login_form_action(response.text)
    if action and url_host(action) != url_host(response.url):
        msg = f"login form on {url_host(response.url)} posts to {url_host(action)}"
        raise LoginPageError(msg)


def challenge_session(env: Environment, app_url: str, username: str, password: str) -> requests.Session:
    """Return a session on an ASP.NET app with a /api/challenge route (KISS), logged in through Keycloak's form.

    ITA starts a login only for a browser navigation: kcc.kcc_login.
    """
    http = env.session()
    form_login(http, app_url + CHALLENGE, username, password)
    return http
