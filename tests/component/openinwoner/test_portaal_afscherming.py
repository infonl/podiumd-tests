"""Open Inwoner keeps an inwoner's pages and data to that inwoner: logins, what pages give away, uploads, contacts."""

from __future__ import annotations

import re

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from podiumd_tests.bootstrap.steps import INWONER
from podiumd_tests.mailpit import own_address
from podiumd_tests.mailpit import quoted
from podiumd_tests.mailpit import search
from podiumd_tests.openinwoner import portal_session
from podiumd_tests.responses import describe
from podiumd_tests.responses import expect_status
from podiumd_tests.security import internal_details
from podiumd_tests.wait import is_never

if TYPE_CHECKING:
    from collections.abc import Callable

    import requests

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [
    pytest.mark.component,
    pytest.mark.requires("openinwoner"),
    pytest.mark.source("podiumd-tests", "Hardening baseline of a portal citizens log in to with DigiD."),
]

MIJN_PAGES = ("/mijn-profiel/", "/mijn-profiel/edit/", "/mijn-zaken/")
CONTACTS_CREATE = "/mijn-profiel/contacts/create/"
# The rich text editor's image upload; staff use it in the admin.
EDITOR_UPLOAD = "/prosemirror/filer-image-upload/"
# Files a browser runs when it opens them.
ACTIVE_FILES = (
    ("ptest.svg", b'<svg xmlns="http://www.w3.org/2000/svg"/>', "image/svg+xml"),
    ("ptest.html", b"<html><body>ptest</body></html>", "text/html"),
)
NOT_SERVED = frozenset((HTTPStatus.FORBIDDEN, HTTPStatus.NOT_FOUND, HTTPStatus.METHOD_NOT_ALLOWED))
CSRF_TOKEN = re.compile(r'name="csrfmiddlewaretoken" value="([^"]+)"')
MAIL_TIMEOUT = 20


@pytest.fixture(name="inwoner_portal")
def fixture_inwoner_portal(podiumd_env: Environment, need_bootstrap: Callable[..., None]) -> requests.Session:
    """A session of the DigiD test inwoner in Open Inwoner."""
    need_bootstrap(INWONER.name, "openinwoner-oidc-mock")
    return portal_session(podiumd_env, "digid", INWONER)


def csrf_token(portal: requests.Session, url: str) -> str:
    """Return the CSRF token of the form on the page at url."""
    found = CSRF_TOKEN.search(expect_status(portal.get(url), HTTPStatus.OK).text)
    assert found, f"no CSRF token on {url}"
    return found.group(1)


@pytest.mark.parametrize("path", MIJN_PAGES)
@pytest.mark.scenario("""
    Given a visitor who is not logged in
    When the visitor opens the profile, its edit page or Mijn zaken
    Then Open Inwoner sends the visitor to its login page
""")
def test_mijn_pages_need_a_login(http: requests.Session, urls: dict[str, str], path: str) -> None:
    """The inwoner's own pages redirect a visitor without a session to the login page."""
    response = http.get(f"{urls['openinwoner']}{path}", allow_redirects=False)
    assert response.is_redirect, describe(response)
    assert "/login/" in response.headers["Location"], response.headers["Location"]


@pytest.mark.scenario("""
    Given an inwoner logged in with DigiD
    When the inwoner opens the profile, its edit page and Mijn zaken
    Then no address the browser visits and no cookie holds the inwoner's BSN
    And no page shows a cluster address or a private network address
""")
def test_pages_give_away_no_bsn_or_internal_address(inwoner_portal: requests.Session, urls: dict[str, str]) -> None:
    """The BSN is in no URL and no cookie value; the pages show no security.internal_details."""
    bsn = INWONER.attributes["bsn"][0]
    for path in MIJN_PAGES:
        response = expect_status(inwoner_portal.get(f"{urls['openinwoner']}{path}"), HTTPStatus.OK)
        in_urls = [r.url for r in (*response.history, response) if bsn in r.url]
        assert not in_urls, in_urls
        assert not internal_details(response.text), f"{path}: {internal_details(response.text)}"
    in_cookies = [cookie.name for cookie in inwoner_portal.cookies if bsn in (cookie.value or "")]
    assert not in_cookies, in_cookies


@pytest.mark.requires("mailpit")
@pytest.mark.scenario("""
    Given an inwoner logged in with DigiD
    When the inwoner adds a contact by an e-mail address that has no account
    Then Open Inwoner says only registered users can be added
    And it adds no contact and sends that address no mail
""")
def test_contact_needs_a_registered_user(
    inwoner_portal: requests.Session, urls: dict[str, str], mailpit: ApiClient, registry: ResourceRegistry
) -> None:
    """A contact with an unknown address is refused with a message; nothing is listed or mailed."""
    url = f"{urls['openinwoner']}{CONTACTS_CREATE}"
    address = own_address(registry)
    data = {"csrfmiddlewaretoken": csrf_token(inwoner_portal, url), "first_name": "Ptest", "last_name": "Onbekend"}
    response = inwoner_portal.post(url, data={**data, "email": address}, headers={"Referer": url})
    assert "Alleen geregistreerde gebruikers" in response.text, describe(response)
    assert address not in inwoner_portal.get(url.removesuffix("create/")).text
    assert is_never(lambda: search(mailpit, f"to:{quoted(address)}"), timeout=MAIL_TIMEOUT, description="a mail")


@pytest.mark.parametrize(("name", "content", "content_type"), ACTIVE_FILES, ids=["svg", "html"])
@pytest.mark.scenario("""
    Given an inwoner logged in with DigiD
    When the inwoner uploads an SVG or HTML file through the editor's image upload
    Then Open Inwoner refuses it
    And the inwoner cannot read the editor's images either
""")
def test_editor_upload_refuses_inwoners(
    inwoner_portal: requests.Session, urls: dict[str, str], name: str, content: bytes, content_type: str
) -> None:
    """The editor's image upload and its image details answer 403, 404 or 405 to an inwoner."""
    portal = urls["openinwoner"]
    token = csrf_token(inwoner_portal, f"{portal}/mijn-profiel/")
    upload = inwoner_portal.post(
        f"{portal}{EDITOR_UPLOAD}",
        files={"file": (name, content, content_type)},
        headers={"X-CSRFToken": token, "Referer": f"{portal}/mijn-profiel/"},
        allow_redirects=False,
    )
    assert upload.status_code in NOT_SERVED, describe(upload)
    details = inwoner_portal.get(f"{portal}{EDITOR_UPLOAD}1/", allow_redirects=False)
    assert details.status_code in NOT_SERVED, describe(details)
