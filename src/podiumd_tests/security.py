"""Security baseline of an environment: Keycloak realm settings, response headers, cookies, CORS, certificates, TLS.

The baseline is what podiumd's own Keycloak realm templates set since podiumd 4.6.0
(charts/podiumd/templates/keycloak-*-realm-config.yaml), what a public web app sends, and NCSC's TLS guidelines 2.1.
"""

from __future__ import annotations

import re
import secrets
import ssl
import string

from typing import TYPE_CHECKING
from typing import cast
from urllib.parse import urljoin

from podiumd_tests.json_data import section

if TYPE_CHECKING:
    from collections.abc import Callable

    import requests

    from requests.cookies import RequestsCookieJar

    from podiumd_tests.json_data import JsonObject

# Longest access token podiumd's templates allow (their default is 60 s).
MAX_ACCESS_TOKEN_SECONDS = 300
# Most failed logins before Keycloak locks a user out.
MAX_FAILURE_FACTOR = 5
# Shortest password the realm may accept (podiumd realm 12, master 14).
MIN_PASSWORD_LENGTH = 12
# Length of the suite's own passwords where the realm asks less.
PASSWORD_LENGTH = 40
# Character classes a Keycloak passwordPolicy can count; the suite's passwords have one of each at least.
PASSWORD_CLASSES = {
    "upperCase": string.ascii_uppercase,
    "lowerCase": string.ascii_lowercase,
    "digits": string.digits,
    "specialChars": "-_.!*",
}
# A certificate that expires sooner needs renewing now.
MIN_CERT_DAYS = 14
SESSION_COOKIE = re.compile(r"session|auth|token", re.IGNORECASE)
# A Django app's own session cookie, which also needs SameSite Lax or Strict; Keycloak's login cookies need None.
APP_SESSION_COOKIE = re.compile(r"sessionid$", re.IGNORECASE)
SAME_SITE_FLAGS = frozenset(("samesite=lax", "samesite=strict"))
# A frontend reads the CSRF cookie (Django's CSRF_COOKIE_HTTPONLY is off), so it needs only Secure.
CSRF_COOKIE = re.compile(r"csrf", re.IGNORECASE)
# http.cookiejar keeps the HttpOnly attribute in the case the server sent.
HTTPONLY_SPELLINGS = ("HttpOnly", "httponly")
# TLS 1.2 cipher suites NCSC's TLS guidelines 2.1 rate good or sufficient, as the ADR validator's security-tls ruleset
# lists them, by OpenSSL name (OpenSSL has no Camellia-GCM suites). Every TLS 1.3 suite OpenSSL offers is good.
NCSC_TLS12_CIPHERS = (
    "ECDHE-ECDSA-AES256-GCM-SHA384",
    "ECDHE-RSA-AES256-GCM-SHA384",
    "ECDHE-ECDSA-CHACHA20-POLY1305",
    "ECDHE-RSA-CHACHA20-POLY1305",
    "ECDHE-ECDSA-AES128-GCM-SHA256",
    "ECDHE-RSA-AES128-GCM-SHA256",
    "ECDHE-ECDSA-AES128-CCM",
    "ECDHE-ECDSA-AES256-CCM",
    "DHE-RSA-AES128-CCM",
    "DHE-RSA-AES256-CCM",
    "ECDHE-ECDSA-AES256-SHA384",
    "ECDHE-RSA-AES256-SHA384",
    "ECDHE-ECDSA-AES128-SHA256",
    "ECDHE-RSA-AES128-SHA256",
    "ECDHE-ECDSA-AES256-SHA",
    "ECDHE-RSA-AES256-SHA",
    "ECDHE-ECDSA-AES128-SHA",
    "ECDHE-RSA-AES128-SHA",
    "DHE-RSA-CHACHA20-POLY1305",
    "DHE-RSA-AES256-GCM-SHA384",
    "DHE-RSA-AES256-SHA256",
    "DHE-RSA-AES256-SHA",
    "DHE-RSA-AES128-GCM-SHA256",
    "DHE-RSA-AES128-SHA256",
    "DHE-RSA-AES128-SHA",
    "ECDHE-RSA-CAMELLIA128-SHA256",
    "ECDHE-RSA-CAMELLIA256-SHA384",
    "DHE-RSA-CAMELLIA128-SHA256",
    "DHE-RSA-CAMELLIA256-SHA",
    "DHE-RSA-CAMELLIA256-SHA256",
)
# TLS versions NCSC rates insufficient; OpenSSL 3 cannot offer SSL 3.0 at all.
OLD_TLS_VERSIONS = {ssl.TLSVersion.TLSv1: "TLSv1.0", ssl.TLSVersion.TLSv1_1: "TLSv1.1"}
# An unprefixed SemVer version, as the ADR validator's API-57 rule parses it (Masterminds semver, strict).
SEMVER = re.compile(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(-[0-9A-Za-z.-]+)?(\+[0-9A-Za-z.-]+)?")


def _brute_force_gaps(realm: JsonObject) -> list[str]:
    if realm.get("bruteForceProtected") is not True:
        return ["bruteForceProtected is off"]
    if not 0 < int(cast("int", realm.get("failureFactor") or 0)) <= MAX_FAILURE_FACTOR:
        return [f"failureFactor {realm.get('failureFactor')} (at most {MAX_FAILURE_FACTOR})"]
    return []


def realm_policy_gaps(realm: JsonObject) -> list[str]:
    """Where a realm representation falls short of podiumd's realm templates; empty when it does not."""
    gaps = _brute_force_gaps(realm)
    if int(cast("int", realm.get("accessTokenLifespan") or 0)) > MAX_ACCESS_TOKEN_SECONDS:
        gaps.append(f"accessTokenLifespan {realm.get('accessTokenLifespan')} s (at most {MAX_ACCESS_TOKEN_SECONDS})")
    if realm.get("revokeRefreshToken") is not True:
        gaps.append("revokeRefreshToken is off")
    gaps.extend(
        f"{setting} is off" for setting in ("eventsEnabled", "adminEventsEnabled") if realm.get(setting) is not True
    )
    if realm.get("sslRequired") not in {"external", "all"}:
        gaps.append(f"sslRequired {realm.get('sslRequired')!r} (external or all)")
    length = re.search(r"length\((\d+)\)", str(realm.get("passwordPolicy") or ""))
    if length is None or int(length[1]) < MIN_PASSWORD_LENGTH:
        gaps.append(f"passwordPolicy {realm.get('passwordPolicy')!r} (length at least {MIN_PASSWORD_LENGTH})")
    if not section(realm, "browserSecurityHeaders").get("strictTransportSecurity"):
        gaps.append("browserSecurityHeaders has no strictTransportSecurity")
    return gaps


def _policy_rules(policy: str) -> dict[str, int]:
    """Return the counted rules of a Keycloak passwordPolicy, e.g. {"length": 12, "digits": 1}."""
    rules = dict(re.findall(r"(\w+)\((\d+)\)", policy))
    counted = {*PASSWORD_CLASSES, "length", "maxLength"}
    return {rule: int(count) for rule, count in rules.items() if rule in counted}


def _password(rules: dict[str, int], broken: str | None = None) -> str:
    """Return a random password that meets the rules, except the broken one, which it misses by one."""
    counts = {rule: rules.get(rule, 1) - (rule == broken) for rule in PASSWORD_CLASSES}
    picks = [rule for rule, count in counts.items() for _ in range(count)]
    chars = [secrets.choice(PASSWORD_CLASSES[rule]) for rule in picks]
    wanted = max(rules.get("length", 0), PASSWORD_LENGTH)
    length = rules["length"] - 1 if broken == "length" else wanted
    filler = PASSWORD_CLASSES["upperCase" if broken == "lowerCase" else "lowerCase"]
    chars += [secrets.choice(filler) for _ in range(length - len(chars))]
    return "".join(chars)[: rules.get("maxLength")]


def conforming_password(policy: str) -> str:
    """Return a random password that a realm with this passwordPolicy accepts."""
    return _password(_policy_rules(policy))


def policy_breaking_passwords(policy: str) -> dict[str, str]:
    """Per counted rule of the passwordPolicy, a password that breaks only that rule."""
    rules = _policy_rules(policy)
    return {rule: _password(rules, rule) for rule in rules if rule != "maxLength"}


# The headers a pentest of an estate (2026) asked for on every page and file, /media/ files included.
PENTEST_HEADERS = (
    "Content-Security-Policy",
    "Strict-Transport-Security",
    "X-Frame-Options",
    "X-Content-Type-Options",
    "Referrer-Policy",
    "Permissions-Policy",
)
# The deprecated header the same pentest asked to remove.
DEPRECATED_HEADERS = ("X-XSS-Protection",)


# A static file a page links to, found in its HTML.
STATIC_LINK = re.compile(r'(?:src|href)="([^"]*/static/[^"]+)"')


def page_and_files(
    http: requests.Session, root: str, media: str | None, page_path: str = "/"
) -> dict[str, requests.Response]:
    """Return the host's page at page_path, the first static file it links to and the media file at path media.

    The pentest found its gaps on files: nginx serves /static/ and /media/ without the app's middleware.
    """
    page = http.get(f"{root}{page_path}", allow_redirects=False)
    found = {"page": page}
    link = STATIC_LINK.search(page.text) if page.ok else None
    if link:
        found["static"] = http.get(urljoin(page.url, link.group(1)))
    if media:
        found["media"] = http.get(urljoin(page.url, media))
    return found


def header_problem(response: requests.Response, header: str) -> str:
    """Why the response breaks the rule for this security header; "" when it keeps it.

    HSTS applies to https, nosniff to every response, a deprecated header must be absent, and the other headers
    apply to a 2xx that is no redirect: a redirect's body is never rendered.
    """
    value = response.headers.get(header)
    if header in DEPRECATED_HEADERS:
        return "" if value is None else f"sends {header}: {value}"
    if header == "X-Content-Type-Options":
        return _nosniff_problem(value)
    if header == "X-Frame-Options" and _has_frame_ancestors(response):
        # CSP frame-ancestors replaces X-Frame-Options: browsers ignore the latter when both are sent.
        return ""
    if header == "Strict-Transport-Security":
        applies = response.url.startswith("https://")
    else:
        applies = response.ok and not response.is_redirect
    return f"no {header}" if applies and not value else ""


def office_frame_problem(response: requests.Response) -> str:
    """Why Office on the web cannot frame the add-in page safely; "" when it can.

    X-Frame-Options allows no other origin, so it breaks the add-in in Office on the web; CSP frame-ancestors names
    the Office hosts that may frame it (Microsoft publishes no fixed list).
    """
    if "X-Frame-Options" in response.headers:
        return f"sends X-Frame-Options: {response.headers['X-Frame-Options']}, which Office on the web cannot pass"
    return "" if _has_frame_ancestors(response) else "no Content-Security-Policy frame-ancestors"


def _has_frame_ancestors(response: requests.Response) -> bool:
    return "frame-ancestors" in response.headers.get("Content-Security-Policy", "")


def _nosniff_problem(value: str | None) -> str:
    # An app and its nginx may each send it: "nosniff, nosniff".
    options = {option.strip().lower() for option in (value or "").split(",")}
    return "" if options == {"nosniff"} else f"X-Content-Type-Options: {value or 'none'}"


def insecure_session_cookies(response: requests.Response) -> list[str]:
    """Session, auth or token cookies the response sets without Secure or HttpOnly."""
    found: list[str] = []
    for cookie in cast("list[str]", response.raw.headers.getlist("Set-Cookie")):
        name, _, rest = cookie.partition("=")
        if _is_insecure(name, {flag.strip().lower() for flag in rest.split(";")[1:]}):
            found.append(name)
    return found


def insecure_jar_cookies(jar: RequestsCookieJar) -> list[str]:
    """Session, auth or token cookies in jar without Secure or HttpOnly."""
    found: list[str] = []
    for cookie in jar:
        flags: set[str] = {"secure"} if cookie.secure else set()
        if any(cookie.has_nonstandard_attr(spelling) for spelling in HTTPONLY_SPELLINGS):
            flags.add("httponly")
        same_site = cookie.get_nonstandard_attr("SameSite")
        if same_site:
            flags.add(f"samesite={same_site}".lower())
        if _is_insecure(cookie.name, flags):
            found.append(cookie.name)
    return found


def _is_insecure(name: str, flags: set[str]) -> bool:
    """Return whether a cookie with lower-case flags lacks the ones its name needs."""
    if CSRF_COOKIE.search(name):
        return "secure" not in flags
    if APP_SESSION_COOKIE.search(name) and not flags & SAME_SITE_FLAGS:
        return True
    return bool(SESSION_COOKIE.search(name)) and not {"secure", "httponly"} <= flags


def is_foreign_origin_allowed(response: requests.Response, origin: str) -> bool:
    """Return whether the response lets a page on origin read it: the origin echoed, or any origin with credentials."""
    allowed = response.headers.get("Access-Control-Allow-Origin")
    credentials = response.headers.get("Access-Control-Allow-Credentials", "").lower() == "true"
    return allowed == origin or (allowed == "*" and credentials)


def days_valid(certificate: JsonObject, now: float) -> float:
    """Days until a certificate from SSLSocket.getpeercert() expires."""
    return (ssl.cert_time_to_seconds(str(certificate["notAfter"])) - now) / 86400


def _cipher_string(excluded: list[str]) -> str:
    """Return an OpenSSL cipher string of every suite OpenSSL has, also below its security level, except excluded."""
    return ":".join(["ALL", "COMPLEMENTOFALL", *(f"!{name}" for name in excluded), "@SECLEVEL=0"])


def tls_below_ncsc(agreed: Callable[[ssl.TLSVersion, str], str | None]) -> list[str]:
    """Return the TLS versions and TLS 1.2 cipher suites a host agrees to that NCSC rates below sufficient.

    agreed(version, cipher string) is the cipher suite the host picks, None when it refuses (Environment.agreed_cipher).
    """
    found = [name for version, name in OLD_TLS_VERSIONS.items() if agreed(version, _cipher_string([]))]
    excluded: list[str] = list(NCSC_TLS12_CIPHERS)
    while cipher := agreed(ssl.TLSVersion.TLSv1_2, _cipher_string(excluded)):
        found.append(f"TLSv1.2 {cipher}")
        excluded.append(cipher)
    return found


def has_api_version(response: requests.Response) -> bool:
    """Return whether the response's API-Version header holds an unprefixed SemVer version (ADR API-57)."""
    return SEMVER.fullmatch(response.headers.get("API-Version", "")) is not None


# What a response header may not tell: a product version (nginx/1.30.6) or the framework behind the app.
VERSION_IN_SERVER = re.compile(r"\d+\.\d+")
FRAMEWORK_HEADERS = ("X-Powered-By", "X-AspNet-Version", "X-AspNetMvc-Version")
# Input that a page showing it unencoded would run: HTML, a script, quotes and an SQL fragment.
MARKUP = "<script>alert(1)</script><b>ptest</b><img src=x onerror=alert(1)>'\"&-- ' OR '1'='1"
# Text that shows an app's internals in an error page.
INTERNAL_DETAILS = (
    "Traceback (most recent call last)",
    "DEBUG = True",
    "/site-packages/",
    "django.db.utils",
    ".svc.cluster.local",
)
# An RFC 1918 address: the inside of a cluster or network.
PRIVATE_ADDRESS = re.compile(
    r"(?<![\d.])"
    r"(10(?:\.\d{1,3}){3}|172\.(?:1[6-9]|2\d|3[01])(?:\.\d{1,3}){2}|192\.168(?:\.\d{1,3}){2})"
    r"(?![\d.])"
)
DIRECTORY_INDEX = re.compile(r"<title>\s*(Index of|Directory listing for)\b", re.IGNORECASE)


def version_disclosures(response: requests.Response) -> list[str]:
    """Return the headers of the response that name a product version or the framework behind the app."""
    found = [f"{name}: {response.headers[name]}" for name in FRAMEWORK_HEADERS if name in response.headers]
    server = response.headers.get("Server", "")
    if VERSION_IN_SERVER.search(server):
        found.insert(0, f"Server: {server}")
    return found


def internal_details(text: str) -> list[str]:
    """Return the INTERNAL_DETAILS and the private network addresses the body shows."""
    return [detail for detail in INTERNAL_DETAILS if detail in text] + sorted(set(PRIVATE_ADDRESS.findall(text)))


def is_directory_index(text: str) -> bool:
    """Return whether the body is a web server's generated directory index."""
    return DIRECTORY_INDEX.search(text) is not None


def csp_directives(policy: str) -> dict[str, list[str]]:
    """Return the directives of a Content-Security-Policy with their sources, names in lower case."""
    directives: dict[str, list[str]] = {}
    for part in policy.split(";"):
        words = part.split()
        if words:
            directives.setdefault(words[0].lower(), words[1:])
    return directives


def csp_problems(policy: str) -> list[str]:
    """Where a page's Content-Security-Policy falls short of the baseline; empty when it does not.

    The baseline: default-src 'self' or 'none'; frame-ancestors 'self' or 'none'; scripts without 'unsafe-eval', and
    'unsafe-inline' only next to a nonce or hash (browsers then ignore it); no source over plain http.
    """
    directives = csp_directives(policy)
    problems: list[str] = []
    if directives.get("default-src") not in (["'self'"], ["'none'"]):
        problems.append(f"default-src {directives.get('default-src')}")
    if directives.get("frame-ancestors") not in (["'self'"], ["'none'"]):
        problems.append(f"frame-ancestors {directives.get('frame-ancestors')}")
    scripts = directives.get("script-src", directives.get("default-src", []))
    if "'unsafe-eval'" in scripts:
        problems.append("script-src allows 'unsafe-eval'")
    has_nonce = any(source.startswith(("'nonce-", "'sha")) for source in scripts)
    if "'unsafe-inline'" in scripts and not has_nonce:
        problems.append("script-src allows 'unsafe-inline' without a nonce or hash")
    problems.extend(
        f"{name} loads over http: {source}"
        for name, sources in directives.items()
        for source in sources
        if source.lower().startswith("http://")
    )
    return problems


def script_blocking_problem(response: requests.Response) -> str:
    """Why a served file could run scripts when opened; "" when a download or its CSP prevents that."""
    if response.headers.get("Content-Disposition", "").lower().startswith("attachment"):
        return ""
    directives = csp_directives(response.headers.get("Content-Security-Policy", ""))
    scripts = directives.get("script-src", directives.get("default-src"))
    return "" if scripts == ["'none'"] else f"neither an attachment nor script-src 'none' ({scripts})"
