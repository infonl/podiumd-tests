"""Unit tests for the security baseline checks."""

import re
import ssl

import pytest
import requests

from requests.cookies import RequestsCookieJar
from urllib3 import HTTPHeaderDict
from urllib3 import HTTPResponse

from podiumd_tests.security import DEPRECATED_HEADERS
from podiumd_tests.security import PENTEST_HEADERS
from podiumd_tests.security import conforming_password
from podiumd_tests.security import csp_problems
from podiumd_tests.security import days_valid
from podiumd_tests.security import has_api_version
from podiumd_tests.security import header_problem
from podiumd_tests.security import insecure_jar_cookies
from podiumd_tests.security import insecure_session_cookies
from podiumd_tests.security import internal_details
from podiumd_tests.security import is_directory_index
from podiumd_tests.security import is_foreign_origin_allowed
from podiumd_tests.security import office_frame_problem
from podiumd_tests.security import page_and_files
from podiumd_tests.security import policy_breaking_passwords
from podiumd_tests.security import realm_policy_gaps
from podiumd_tests.security import script_blocking_problem
from podiumd_tests.security import tls_below_ncsc
from podiumd_tests.security import version_disclosures

PODIUMD_REALM = {
    "bruteForceProtected": True,
    "failureFactor": 5,
    "accessTokenLifespan": 60,
    "revokeRefreshToken": True,
    "eventsEnabled": True,
    "adminEventsEnabled": True,
    "sslRequired": "external",
    "passwordPolicy": "length(12) and notUsername(undefined) and passwordHistory(5)",
    "browserSecurityHeaders": {"strictTransportSecurity": "max-age=31536000; includeSubDomains"},
}


def test_podiumds_realm_template_has_no_gaps():
    assert realm_policy_gaps(PODIUMD_REALM) == []


@pytest.mark.parametrize(
    ("change", "gap"),
    [
        ({"bruteForceProtected": False}, "bruteForceProtected is off"),
        ({"failureFactor": 30}, "failureFactor 30"),
        ({"accessTokenLifespan": 3600}, "accessTokenLifespan 3600 s"),
        ({"revokeRefreshToken": False}, "revokeRefreshToken is off"),
        ({"adminEventsEnabled": False}, "adminEventsEnabled is off"),
        ({"sslRequired": "none"}, "sslRequired 'none'"),
        ({"passwordPolicy": None}, "passwordPolicy None"),
        ({"passwordPolicy": "length(8)"}, "passwordPolicy 'length(8)'"),
        ({"browserSecurityHeaders": {}}, "browserSecurityHeaders has no strictTransportSecurity"),
    ],
)
def test_each_shortfall_is_a_gap(change, gap):
    gaps = realm_policy_gaps({**PODIUMD_REALM, **change})
    assert len(gaps) == 1
    assert gaps[0].startswith(gap)


GOOD_HEADERS = {
    "Content-Type": "text/html; charset=utf-8",
    "Content-Security-Policy": "default-src 'self'",
    "Strict-Transport-Security": "max-age=31536000",
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "Permissions-Policy": "camera=()",
}


def test_a_page_with_every_pentest_header_has_no_problem(response_factory):
    response = response_factory(url="https://app.example.test/")
    response.headers.update(GOOD_HEADERS)
    assert not any(header_problem(response, header) for header in (*PENTEST_HEADERS, *DEPRECATED_HEADERS))


def test_each_missing_header_is_named(response_factory):
    response = response_factory(url="https://app.example.test/media/a.txt")
    assert [header_problem(response, header) for header in PENTEST_HEADERS] == [
        "no Content-Security-Policy",
        "no Strict-Transport-Security",
        "no X-Frame-Options",
        "X-Content-Type-Options: none",
        "no Referrer-Policy",
        "no Permissions-Policy",
    ]


def test_a_redirect_needs_only_hsts_and_nosniff(response_factory):
    # e.g. OpenBao's / answers 307 to /ui/ with a small text/html body; a redirect is not rendered.
    response = response_factory(status=307, url="https://app.example.test/")
    response.headers.update({"Location": "/ui/", "X-Content-Type-Options": "nosniff"})
    assert header_problem(response, "Strict-Transport-Security") == "no Strict-Transport-Security"
    assert header_problem(response, "X-Content-Type-Options") == ""
    assert header_problem(response, "Content-Security-Policy") == ""


def test_hsts_is_not_expected_over_http_and_nosniff_may_come_twice(response_factory):
    response = response_factory(url="http://app.example.test/")
    response.headers["X-Content-Type-Options"] = "nosniff, nosniff"
    assert header_problem(response, "Strict-Transport-Security") == ""
    assert header_problem(response, "X-Content-Type-Options") == ""


def test_the_deprecated_xss_header_must_be_absent(response_factory):
    response = response_factory(url="https://app.example.test/")
    response.headers["X-XSS-Protection"] = "1; mode=block"
    assert header_problem(response, "X-XSS-Protection") == "sends X-XSS-Protection: 1; mode=block"


def test_only_session_cookies_need_secure_and_httponly(response_factory):
    response = response_factory()
    headers = HTTPHeaderDict()
    for cookie in (
        "sessionid=a; Path=/; Secure; HttpOnly; SameSite=Lax",
        "open_inwoner_sessionid=f; Path=/; Secure; HttpOnly",
        "csrftoken=b; Path=/; Secure",
        "django_language=nl; Path=/",
        "AUTH_SESSION_ID=c; Path=/; secure; httponly",
        "auth_token=d; Path=/; Secure",
        "XSRF-TOKEN=e; Path=/",
    ):
        headers.add("Set-Cookie", cookie)
    response.raw = HTTPResponse(headers=headers)
    # A Django session cookie also needs SameSite Lax or Strict.
    assert insecure_session_cookies(response) == ["open_inwoner_sessionid", "auth_token", "XSRF-TOKEN"]


def test_jar_cookies_need_the_same_flags():
    jar = RequestsCookieJar()
    jar.set("app_sessionid", "a", secure=True, rest={"HttpOnly": None, "SameSite": "Strict"})
    jar.set("lax_sessionid", "e", secure=True, rest={"HttpOnly": None})
    jar.set("csrftoken", "b", secure=True, rest={})
    jar.set("other_session", "c", secure=True, rest={})
    jar.set("csrf_plain", "d", rest={})
    assert insecure_jar_cookies(jar) == ["lax_sessionid", "other_session", "csrf_plain"]


@pytest.mark.parametrize(
    ("headers", "allowed"),
    [
        ({}, False),
        ({"Access-Control-Allow-Origin": "https://foreign.test"}, True),
        ({"Access-Control-Allow-Origin": "*"}, False),
        ({"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Credentials": "true"}, True),
        ({"Access-Control-Allow-Origin": "https://app.example.test"}, False),
    ],
)
def test_foreign_origin_allowed(response_factory, headers, allowed):
    response = response_factory()
    response.headers.update(headers)
    assert is_foreign_origin_allowed(response, "https://foreign.test") is allowed


def test_days_valid():
    expires = "Jan 31 00:00:00 2027 GMT"
    now = ssl.cert_time_to_seconds(expires) - 10 * 86400
    assert days_valid({"notAfter": expires}, now) == 10


POLICY = "length(12) and digits(2) and upperCase(1) and lowerCase(1) and specialChars(1) and notUsername(undefined)"


def counts(password):
    return {
        "length": len(password),
        "digits": sum(c.isdigit() for c in password),
        "upperCase": sum(c.isupper() for c in password),
        "lowerCase": sum(c.islower() for c in password),
        "specialChars": sum(not c.isalnum() for c in password),
    }


def meets(password, policy):
    rules = dict(re.findall(r"(\w+)\((\d+)\)", policy))
    return {rule for rule, count in counts(password).items() if rule in rules and count < int(rules[rule])}


def test_a_conforming_password_meets_every_rule():
    assert meets(conforming_password(POLICY), POLICY) == set()
    assert len(conforming_password("length(8)")) == 40
    assert len(conforming_password("length(60)")) == 60
    assert len(conforming_password("length(12) and maxLength(20)")) == 20


def test_each_breaking_password_breaks_only_its_rule():
    breaking = policy_breaking_passwords(POLICY)
    assert sorted(breaking) == ["digits", "length", "lowerCase", "specialChars", "upperCase"]
    for rule, password in breaking.items():
        assert meets(password, POLICY) == {rule}, rule


def test_a_policy_without_counted_rules_has_nothing_to_break():
    assert policy_breaking_passwords("notUsername(undefined) and passwordHistory(5)") == {}


@pytest.mark.parametrize(
    ("value", "valid"),
    [("1.5.1", True), ("0.6.0", True), ("2.0.0-rc.1+build.5", True), ("v1.5.1", False), ("1.5", False), ("", False)],
)
def test_has_api_version(response_factory, value, valid):
    response = response_factory()
    if value:
        response.headers["api-version"] = value
    assert has_api_version(response) is valid


def test_tls_below_ncsc_lists_old_versions_and_each_weak_tls12_suite():
    weak = ["AES256-SHA", "ECDHE-ARIA128-GCM-SHA256"]
    offered = []

    def agreed(version, ciphers):
        offered.append(ciphers)
        if version is not ssl.TLSVersion.TLSv1_2:
            return "AES128-SHA" if version is ssl.TLSVersion.TLSv1_1 else None
        excluded = set(re.findall(r"!([\w-]+)", ciphers))
        return next((name for name in weak if name not in excluded), None)

    assert tls_below_ncsc(agreed) == ["TLSv1.1", "TLSv1.2 AES256-SHA", "TLSv1.2 ECDHE-ARIA128-GCM-SHA256"]
    assert offered[0] == "ALL:COMPLEMENTOFALL:@SECLEVEL=0"
    assert "!ECDHE-RSA-AES128-GCM-SHA256" in offered[2]
    assert offered[-1].endswith("!AES256-SHA:!ECDHE-ARIA128-GCM-SHA256:@SECLEVEL=0")


def test_page_and_files_follow_the_pages_static_link_and_the_media_path(fake_http):
    page = b'<link href="/static/app.css"><img src="/static/logo.svg">'
    fake_http({"GET /": (200, page), "GET /static/app.css": (200, b"x"), "GET /media/m.txt": (200, b"m")})
    found = page_and_files(requests.Session(), "https://app.example.test", "/media/m.txt")
    assert {kind: response.url for kind, response in found.items()} == {
        "page": "https://app.example.test/",
        "static": "https://app.example.test/static/app.css",
        "media": "https://app.example.test/media/m.txt",
    }


def test_frame_ancestors_counts_as_frame_protection(response_factory):
    response = response_factory(url="https://app.example.test/")
    response.headers.update({"Content-Type": "text/html", "Content-Security-Policy": "frame-ancestors 'self'"})
    assert header_problem(response, "X-Frame-Options") == ""


def test_office_must_be_able_to_frame_the_add_in(response_factory):
    response = response_factory(url="https://addin.example.test/taskpane.html")
    assert office_frame_problem(response) == "no Content-Security-Policy frame-ancestors"
    response.headers["Content-Security-Policy"] = "frame-ancestors 'self' https://*.officeapps.live.com"
    assert office_frame_problem(response) == ""
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    assert office_frame_problem(response).startswith("sends X-Frame-Options: SAMEORIGIN")


def test_version_disclosures_name_versioned_servers_and_frameworks(response_factory):
    response = response_factory()
    response.headers.update({"Server": "nginx/1.30.6", "X-Powered-By": "Express"})
    assert version_disclosures(response) == ["Server: nginx/1.30.6", "X-Powered-By: Express"]
    quiet = response_factory()
    quiet.headers["Server"] = "nginx"
    assert version_disclosures(quiet) == []


def test_internal_details_and_directory_index():
    assert internal_details("x Traceback (most recent call last) y http://oz.podiumd.svc.cluster.local/") == [
        "Traceback (most recent call last)",
        ".svc.cluster.local",
    ]
    assert internal_details("<h1>Pagina niet gevonden</h1> versie 2.10.3.4 of 1.192.168.1.1") == []
    assert internal_details("upstream 10.244.0.17:8000 and 172.20.1.2, 192.168.49.2") == [
        "10.244.0.17",
        "172.20.1.2",
        "192.168.49.2",
    ]
    assert is_directory_index("<html><head><title>Index of /static/</title>")
    assert not is_directory_index("<title>Open Inwoner</title>")


@pytest.mark.parametrize(
    ("policy", "problems"),
    [
        ("default-src 'self'; frame-ancestors 'self'; script-src 'self' 'nonce-abc' 'unsafe-inline'", []),
        ("default-src 'none'; frame-ancestors 'none'", []),
        (
            "default-src *; script-src 'self' 'unsafe-eval' 'unsafe-inline'; connect-src http://matomo.test/",
            [
                "default-src ['*']",
                "frame-ancestors None",
                "script-src allows 'unsafe-eval'",
                "script-src allows 'unsafe-inline' without a nonce or hash",
                "connect-src loads over http: http://matomo.test/",
            ],
        ),
    ],
)
def test_csp_problems(policy, problems):
    assert csp_problems(policy) == problems


@pytest.mark.parametrize(
    ("headers", "problem"),
    [
        ({"Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'"}, ""),
        ({"Content-Disposition": "attachment; filename=a.svg"}, ""),
        ({"Content-Security-Policy": "default-src 'none'; script-src 'self'"}, "neither"),
        ({}, "neither"),
    ],
)
def test_script_blocking_problem(response_factory, headers, problem):
    response = response_factory()
    response.headers.update(headers)
    assert script_blocking_problem(response).startswith(problem)
