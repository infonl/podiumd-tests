"""Security baseline of every public host: headers, session cookies, CORS, TLS, methods, error pages, plain http,
the citizen portals' CSP and routes, and the APIs' API-Version header.

The security headers are those a pentest of an estate asked for, on a page, a static file and an Open Inwoner
/media/ file of each host. The edge of estate externals adds HSTS and nosniff; elsewhere each app sends its own.
"""

from __future__ import annotations

import functools
import secrets
import time

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
import requests

from podiumd_tests.bootstrap.openinwoner import oi_media_url
from podiumd_tests.components import HOSTED
from podiumd_tests.defects import expect_environment_issue
from podiumd_tests.defects import symptom
from podiumd_tests.office_addin import TASKPANE
from podiumd_tests.pytest_plugin import public_url
from podiumd_tests.pytest_plugin import requiring
from podiumd_tests.responses import describe
from podiumd_tests.responses import is_server_error
from podiumd_tests.responses import url_host
from podiumd_tests.security import DEPRECATED_HEADERS
from podiumd_tests.security import MIN_CERT_DAYS
from podiumd_tests.security import PENTEST_HEADERS
from podiumd_tests.security import csp_problems
from podiumd_tests.security import days_valid
from podiumd_tests.security import has_api_version
from podiumd_tests.security import header_problem
from podiumd_tests.security import insecure_session_cookies
from podiumd_tests.security import internal_details
from podiumd_tests.security import is_directory_index
from podiumd_tests.security import is_foreign_origin_allowed
from podiumd_tests.security import office_frame_problem
from podiumd_tests.security import page_and_files
from podiumd_tests.security import script_blocking_problem
from podiumd_tests.security import tls_below_ncsc
from podiumd_tests.security import version_disclosures
from podiumd_tests.workloads import is_chart_older_than

if TYPE_CHECKING:
    from podiumd_tests.environment import Environment

pytestmark = [
    pytest.mark.smoke,
    pytest.mark.source(
        "podiumd-tests",
        "Security baseline of every public host: security headers, secure session cookies, no foreign CORS, valid TLS.",
    ),
]

# Mailpit is minikube's mail sink; api-proxy and the Frank!Gateway outway have no public host on the estates.
NOT_PUBLIC = ("mailpit", "api-proxy", "frankgateway")
PUBLIC = sorted(set(HOSTED) - set(NOT_PUBLIC))
FOREIGN_ORIGIN = "https://ptest-foreign.example.invalid"
# The portals citizens log in to with DigiD or eHerkenning.
PORTALS = ("openinwoner", "openformulieren")
REFUSED_METHODS = ("TRACE", "TRACK", "PUT", "DELETE")
# Development and management routes a portal host serves for nobody.
MANAGEMENT_PATHS = ("/__debug__/", "/silk/", "/auth/admin/", "/grafana/", "/flower/", "/metrics")
# Answers that say a path is not there for this visitor.
NOT_SERVED = frozenset((401, 403, 404))
PERMANENT_REDIRECTS = frozenset((301, 308))
# Base paths of the ZGW and Common Ground APIs per component.
APIS = {
    "openzaak": ("zaken/api/v1", "catalogi/api/v1", "documenten/api/v1", "besluiten/api/v1", "autorisaties/api/v1"),
    "openklant": ("klantinteracties/api/v1", "contactgegevens/api/v1"),
    "objecten": ("api/v2",),
    "objecttypen": ("api/v2",),
    "opennotificaties": ("api/v1",),
    "referentielijsten": ("api/v1",),
    "openvtb": ("taken/api/v1", "verzoeken/api/v1", "berichten/api/v1"),
}
ADR_VALIDATOR = "external commonground/don/adr-validator"
# Headers the edge of an estate adds to every response (measured on 8 externals environments, 2026-12-14).
EDGE_HEADERS = {"externals": frozenset(("Strict-Transport-Security", "X-Content-Type-Options"))}
HSTS, NOSNIFF, FRAME = "Strict-Transport-Security", "X-Content-Type-Options", "X-Frame-Options"
CSP, REFERRER = "Content-Security-Policy", "Referrer-Policy"
PERMISSIONS, XSS = "Permissions-Policy", "X-XSS-Protection"
# Apps whose nginx serves /static/ (Open Inwoner also /media/) without the pages' headers (2026-12-14, kees00).
NGINX_FILES = (
    "objecten",
    "objecttypen",
    "openinwoner",
    "openklant",
    "opennotificaties",
    "openvtb",
    "openzaak",
    "referentielijsten",
)
XSS_SENDERS = ("grafana", "kiss", "openklant", "openzaak", "zaakbrug", "zac", "zgw-office-addin")
NO_PERMISSIONS_POLICY = (
    "objecten",
    "objecttypen",
    "openarchiefbeheer",
    "openbeheer",
    "openklant",
    "opennotificaties",
    "openvtb",
    "openzaak",
    "referentielijsten",
    "grafana",
)
# Apps that lack a header themselves; xfail without strict, as an edge may add it.
HEADER_GAPS = {
    **dict.fromkeys((("pabc", HSTS), ("pabc", NOSNIFF), ("pabc", FRAME)), "[pabc-1] PABC sends no security headers"),
    **dict.fromkeys((("ita", HSTS), ("ita", NOSNIFF)), "[ita-2] ITA sends no HSTS and no nosniff"),
    **dict.fromkeys(
        (("openarchiefbeheer", HSTS), ("openarchiefbeheer", NOSNIFF)),
        "[open-archiefbeheer-5] Open Archiefbeheer sends no HSTS and no nosniff",
    ),
    ("openformulieren", HSTS): "[open-formulieren-3] Open Formulieren sends no HSTS",
    ("grafana", HSTS): "[podiumd-chart-1] Grafana sends no HSTS (its strict_transport_security setting is off)",
    **dict.fromkeys(
        (("openbeheer", HSTS), ("openbeheer", NOSNIFF)),
        "[open-beheer-1] Open Beheer 0.9.1 sends no HSTS and no nosniff on its frontend",
    ),
    **dict.fromkeys((("omc", HSTS), ("omc", NOSNIFF)), "[omc-3] OMC 2.3.1 sends no HSTS and no nosniff"),
    **dict.fromkeys(
        (("pabc", CSP), ("pabc", REFERRER), ("pabc", PERMISSIONS)), "[pabc-1] PABC sends no security headers"
    ),
    **dict.fromkeys(
        ((component, header) for component in NGINX_FILES for header in (CSP, FRAME, REFERRER)),
        "[podiumd-chart-70] files under /static/ and /media/ come from the app's nginx without the pages' headers",
    ),
    ("openinwoner", PERMISSIONS): "[podiumd-chart-70] Open Inwoner's /static/ and /media/ files send no "
    "Permissions-Policy",
    **dict.fromkeys(
        ((component, PERMISSIONS) for component in NO_PERMISSIONS_POLICY),
        "[podiumd-chart-71] the app sends no Permissions-Policy",
    ),
    **dict.fromkeys(
        (("openarchiefbeheer", REFERRER), ("openbeheer", REFERRER), ("grafana", REFERRER)),
        "[podiumd-chart-72] the frontend sends no Referrer-Policy",
    ),
    **dict.fromkeys(
        (("zgw-office-addin", header) for header in (CSP, FRAME, REFERRER, PERMISSIONS)),
        "[zgw-office-addin-7] the task pane sends no security headers; Office needs frame-ancestors, not "
        "X-Frame-Options",
    ),
    **dict.fromkeys(
        ((component, XSS) for component in XSS_SENDERS),
        "[podiumd-chart-73] the app still sends the deprecated X-XSS-Protection",
    ),
}


def header_gap(component: str, header: str, estate: str) -> str:
    """Return the known defect of the component's header that shows on the estate; "" for none."""
    hidden = header in EDGE_HEADERS.get(estate, frozenset())
    return "" if hidden else HEADER_GAPS.get((component, header), "")


@functools.cache
def _responses(
    http: requests.Session, podiumd_env: Environment, root: str, component: str
) -> dict[str, requests.Response]:
    """Return security.page_and_files of the host, with Open Inwoner's /media/ test file; read once per run."""
    media = oi_media_url(podiumd_env) if component == "openinwoner" else None
    # The add-in's root answers 404; Office loads its task pane.
    return page_and_files(http, root, media, TASKPANE if component == "zgw-office-addin" else "/")


@pytest.mark.parametrize("header", [*PENTEST_HEADERS, *DEPRECATED_HEADERS])
@pytest.mark.parametrize("component", [requiring(c, c) for c in PUBLIC])
@pytest.mark.scenario("""
    When the main page of each public host is opened, a static file it links to and, on Open Inwoner, a /media/ file
    Then each sends Strict-Transport-Security and X-Content-Type-Options nosniff
    And each that is shown sends Content-Security-Policy, frame protection, Referrer-Policy and Permissions-Policy
    And the Office add-in's task pane lets Office frame it with frame-ancestors, without X-Frame-Options
    And none sends the deprecated X-XSS-Protection
""")
@pytest.mark.check_env("security", "send the named headers from the ingress or the app")
def test_security_headers(  # fixtures
    request: pytest.FixtureRequest,
    http: requests.Session,
    podiumd_env: Environment,
    urls: dict[str, str],
    component: str,
    header: str,
) -> None:
    """Each fetched response keeps the rule of the header (security.header_problem)."""
    if component == "openbao" and header == NOSNIFF and is_chart_older_than(podiumd_env, (4, 10, 1)):
        reason = "[podiumd-chart-23] podiumd before 4.10.1 sets no custom_response_headers for OpenBao: no nosniff"
        request.applymarker(pytest.mark.xfail(strict=False, reason=f"{reason} (helm-charts #664)"))
    gap = header_gap(component, header, podiumd_env.profile.estate)
    if gap:
        request.applymarker(pytest.mark.xfail(strict=False, reason=f"{gap}; not yet reported upstream"))
    responses = _responses(http, podiumd_env, public_url(podiumd_env, urls, component), component)
    problems = {
        kind: (problem, response.url)
        for kind, response in responses.items()
        if (problem := _problem(component, header, kind, response))
    }
    assert not problems, problems


def _problem(component: str, header: str, kind: str, response: requests.Response) -> str:
    if (component, header, kind) == ("zgw-office-addin", FRAME, "page"):
        return office_frame_problem(response)
    return header_problem(response, header)


@pytest.mark.parametrize("component", [requiring(c, c) for c in PUBLIC])
@pytest.mark.scenario("""
    When the root of each public host is opened
    Then every session, auth or token cookie it sets is Secure and HttpOnly
""")
@pytest.mark.check_env("security", "make the app set Secure and HttpOnly on its session cookies")
def test_session_cookies_are_secure(
    http: requests.Session, podiumd_env: Environment, urls: dict[str, str], component: str
) -> None:
    """Session, auth and token cookies the root sets are Secure and HttpOnly."""
    response = http.get(f"{public_url(podiumd_env, urls, component)}/", allow_redirects=False)
    assert not insecure_session_cookies(response), insecure_session_cookies(response)


@pytest.mark.parametrize("component", [requiring(c, c) for c in PUBLIC])
@pytest.mark.scenario("""
    Given a page on a foreign origin
    When it sends a CORS preflight and a GET to the root of each public host
    Then the host allows neither to be read by that origin
""")
@pytest.mark.check_env("security", "allow only the environment's own origins in the app's CORS settings")
def test_foreign_origin_gets_no_cors_access(
    http: requests.Session, podiumd_env: Environment, urls: dict[str, str], component: str
) -> None:
    """Neither a preflight nor a GET from a foreign origin is allowed to read the root."""
    url = f"{public_url(podiumd_env, urls, component)}/"
    preflight = http.options(url, headers={"Origin": FOREIGN_ORIGIN, "Access-Control-Request-Method": "GET"})
    get = http.get(url, headers={"Origin": FOREIGN_ORIGIN}, allow_redirects=False)
    for response in (preflight, get):
        assert not is_foreign_origin_allowed(response, FOREIGN_ORIGIN), describe(response)


def https_url(podiumd_env: Environment, urls: dict[str, str], component: str) -> str:
    """Return the component's public https URL; skips when the profile serves it otherwise."""
    url = public_url(podiumd_env, urls, component)
    if not url.startswith("https://"):
        pytest.skip(f"{component} is not served over https in this profile")
    return url


@pytest.mark.parametrize("component", [requiring(c, c) for c in PUBLIC])
@pytest.mark.scenario("""
    When the TLS certificate of each public host is read
    Then it is valid for at least the minimum number of days ahead
""")
@pytest.mark.check_env("security", "renew the host's certificate")
def test_certificate_is_valid_long_enough(podiumd_env: Environment, urls: dict[str, str], component: str) -> None:
    """The host's certificate is valid for it and for at least MIN_CERT_DAYS more days."""
    days = days_valid(podiumd_env.peer_certificate(https_url(podiumd_env, urls, component)), time.time())
    assert days >= MIN_CERT_DAYS, f"{component}'s certificate expires in {days:.0f} days"


@pytest.mark.parametrize("component", [requiring(c, c) for c in PUBLIC])
@pytest.mark.source(f"{ADR_VALIDATOR} security-tls", "TLS versions and cipher suites per NCSC's TLS guidelines 2.1.")
@pytest.mark.scenario("""
    When a client offers each public host TLS 1.0, TLS 1.1
    And TLS 1.2 with only cipher suites NCSC rates below sufficient
    Then the host refuses each of them
""")
@pytest.mark.check_env("security", "set the ingress's TLS versions and ciphers to NCSC's guidelines")
def test_tls_meets_ncsc_guidelines(podiumd_env: Environment, urls: dict[str, str], component: str) -> None:
    """The host refuses TLS 1.0 and 1.1, and every TLS 1.2 cipher suite NCSC rates neither good nor sufficient."""
    url = https_url(podiumd_env, urls, component)
    weak = tls_below_ncsc(functools.partial(podiumd_env.agreed_cipher, url))
    assert not weak, f"{url_host(url)} agrees to {weak}"


@pytest.mark.parametrize(
    ("component", "base"),
    [requiring(c, c, base, test_id=f"{c}-{base}") for c, bases in APIS.items() for base in bases],
)
@pytest.mark.source(f"{ADR_VALIDATOR} core API-57", "Return the full version number in a response header.")
@pytest.mark.scenario("""
    When the root of each ZGW and Common Ground API is opened
    Then it sends its full version, without prefix, in the API-Version header
""")
def test_api_sends_its_version(http: requests.Session, urls: dict[str, str], component: str, base: str) -> None:
    """The API root sends an unprefixed SemVer API-Version header."""
    response = http.get(f"{urls[component]}/{base}/")
    assert has_api_version(response), f"{describe(response)}: API-Version {response.headers.get('API-Version')!r}"


@pytest.mark.parametrize("method", REFUSED_METHODS)
@pytest.mark.parametrize("component", [requiring(c, c) for c in PUBLIC])
@pytest.mark.scenario("""
    When TRACE, TRACK, PUT or DELETE is sent to the root of each public host
    Then the host refuses the method or sends the caller to its login
""")
def test_unneeded_methods_are_refused(
    http: requests.Session, podiumd_env: Environment, urls: dict[str, str], component: str, method: str
) -> None:
    """The root answers TRACE, TRACK, PUT and DELETE with a redirect, a 4xx or 501: never 2xx or another 5xx."""
    response = http.request(method, f"{public_url(podiumd_env, urls, component)}/", allow_redirects=False)
    refused = response.is_redirect or not (response.ok or is_server_error(response))
    assert refused or response.status_code == HTTPStatus.NOT_IMPLEMENTED, describe(response)


@pytest.mark.parametrize("component", [requiring(c, c) for c in PUBLIC])
@pytest.mark.scenario("""
    When the root of each public host is opened
    Then no response header names a product version or the framework behind the app
""")
def test_headers_name_no_versions(
    http: requests.Session, podiumd_env: Environment, urls: dict[str, str], component: str
) -> None:
    """The root's Server header has no version; X-Powered-By and the ASP.NET version headers are absent."""
    response = http.get(f"{public_url(podiumd_env, urls, component)}/", allow_redirects=False)
    assert not version_disclosures(response), version_disclosures(response)


@pytest.mark.parametrize("component", [requiring(c, c) for c in PUBLIC])
@pytest.mark.scenario("""
    When a page that does not exist is opened on each public host
    Then the answer is no server error
    And it shows no stack trace, debug page, code path or cluster address
""")
def test_error_page_shows_no_internals(
    http: requests.Session, podiumd_env: Environment, urls: dict[str, str], component: str
) -> None:
    """An unknown path answers without a 5xx and without INTERNAL_DETAILS."""
    response = http.get(f"{public_url(podiumd_env, urls, component)}/ptest-{secrets.token_hex(4)}/")
    assert response.status_code < HTTPStatus.INTERNAL_SERVER_ERROR, describe(response)
    assert not internal_details(response.text), internal_details(response.text)


@pytest.mark.parametrize("path", ["/static/", "/media/"])
@pytest.mark.parametrize("component", [requiring(c, c) for c in PUBLIC])
@pytest.mark.scenario("""
    When the folders for static and uploaded files are opened on each public host
    Then no host lists the files in them
""")
def test_no_directory_listing(
    http: requests.Session, podiumd_env: Environment, urls: dict[str, str], component: str, path: str
) -> None:
    """/static/ and /media/ answer no generated directory index."""
    response = http.get(f"{public_url(podiumd_env, urls, component)}{path}")
    assert not is_directory_index(response.text), describe(response)


@pytest.mark.parametrize("path", ["/", "/admin/"])
@pytest.mark.parametrize("component", [requiring(c, c) for c in PUBLIC])
@pytest.mark.scenario("""
    Given a public host that answers plain http
    When its root or its admin is opened over plain http
    Then it sends the visitor permanently to the same address over https
    And it sets no cookie on that answer
""")
def test_plain_http_goes_to_https(
    http: requests.Session, podiumd_env: Environment, urls: dict[str, str], component: str, path: str
) -> None:
    """Plain http gets a 301 or 308 to https on the same host and sets no cookie; a refused connection passes."""
    secure = f"{https_url(podiumd_env, urls, component)}{path}"
    try:
        response = http.get(secure.replace("https://", "http://", 1), allow_redirects=False)
    except requests.ConnectionError:
        return
    assert response.status_code in PERMANENT_REDIRECTS, describe(response)
    assert response.headers.get("Location", "").startswith(secure.rstrip("/")), response.headers.get("Location")
    assert "Set-Cookie" not in response.headers, response.headers["Set-Cookie"]


@pytest.mark.parametrize("component", [requiring(c, c) for c in PORTALS])
@pytest.mark.scenario("""
    When the root of a portal for citizens is opened
    Then its Content-Security-Policy allows only the portal's own sources by default
    And only the portal itself may frame it
    And it allows no eval, no inline script without a nonce and no source over plain http
""")
def test_portal_csp_meets_the_baseline(
    http: requests.Session, podiumd_env: Environment, urls: dict[str, str], component: str
) -> None:
    """The portal root's CSP has no security.csp_problems."""
    root = f"{public_url(podiumd_env, urls, component)}/"
    response = http.get(root)
    if url_host(response.url) != url_host(root):
        pytest.skip(f"{component}'s root sends the visitor to {response.url}, off the portal: no portal page to check")
    policy = response.headers.get("Content-Security-Policy")
    assert policy, f"{describe(response)}: no Content-Security-Policy"
    assert not csp_problems(policy), csp_problems(policy)


@pytest.mark.parametrize("path", MANAGEMENT_PATHS)
@pytest.mark.parametrize("component", [requiring(c, c) for c in PORTALS])
@pytest.mark.scenario("""
    When a development, debug or management route is opened on a portal for citizens
    Then the portal does not serve it
""")
def test_portal_serves_no_management_routes(
    http: requests.Session, podiumd_env: Environment, urls: dict[str, str], component: str, path: str
) -> None:
    """__debug__, silk, Keycloak's admin, Grafana, Flower and metrics answer 401, 403 or 404 on a portal host."""
    response = http.get(f"{public_url(podiumd_env, urls, component)}{path}")
    assert response.status_code in NOT_SERVED, describe(response)


@pytest.mark.requires("openinwoner")
@pytest.mark.scenario("""
    When a file uploaded to Open Inwoner is opened from its /media/ address
    Then it is offered as a download, or its Content-Security-Policy runs no script in it
""")
def test_media_files_run_no_scripts(
    request: pytest.FixtureRequest, http: requests.Session, podiumd_env: Environment, urls: dict[str, str]
) -> None:
    """Open Inwoner's /media/ test file is an attachment or has script-src 'none'."""
    media = _responses(http, podiumd_env, public_url(podiumd_env, urls, "openinwoner"), "openinwoner").get("media")
    if media is None:
        pytest.skip("no Open Inwoner /media/ test file: run bootstrap")
    expect_environment_issue(
        request, podiumd_env, "podiumd-chart-70", "Open Inwoner's nginx serves /media/ files without a CSP"
    )
    with symptom():
        assert not script_blocking_problem(media), script_blocking_problem(media)
