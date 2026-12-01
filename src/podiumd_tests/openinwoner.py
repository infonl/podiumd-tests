"""Open Inwoner (the portal): a DigiD or eHerkenning login through Keycloak's mock (wiring W1)."""

from __future__ import annotations

import re

from datetime import UTC
from datetime import datetime
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import cast
from urllib.parse import urljoin

from podiumd_tests.auth.keycloak import form_login
from podiumd_tests.auth.keycloak_admin import user_email
from podiumd_tests.bootstrap.steps import IDENTITIES
from podiumd_tests.bootstrap.steps import OI_BEGELEIDER
from podiumd_tests.bootstrap.steps import OI_ZAAKTYPE_CONFIG
from podiumd_tests.browser import keycloak_login
from podiumd_tests.browser import leave_login_callback
from podiumd_tests.browser import refuse_cookies
from podiumd_tests.django_snippets import run_snippet
from podiumd_tests.responses import expect_status
from podiumd_tests.seed.openzaak import make_rol
from podiumd_tests.seed.openzaak import make_status
from podiumd_tests.seed.openzaak import make_zaak

if TYPE_CHECKING:
    from collections.abc import Mapping

    import requests

    from playwright.sync_api import Locator
    from playwright.sync_api import Page

    from podiumd_tests.bootstrap.keycloak import KeycloakUser
    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.openzaak import ZaaktypeParts
    from podiumd_tests.seed.registry import ResourceRegistry

INWONER, _, BEDRIJF = IDENTITIES
# The portal's kinds of user: their test identity and login method.
LOGINS = {"inwoner": (INWONER, "digid"), "bedrijf": (BEDRIJF, "eherkenning")}
# Bootstrap steps of Mijn zaken: the logins (wiring W1), pages (W5) and zaken (W4).
MIJN_ZAKEN_WIRING = ("openinwoner-oidc-mock", "openinwoner-cms-pages", "openinwoner-zgw-group")
MIJN_ZAKEN = "/mijn-zaken/"
# Mijn zaken loads its list and a zaak's status after the page itself, slower with much data.
LIST_TIMEOUT_MS = 30_000
# Mijn zaken loads its list and a zaak's status as htmx fragments; the list answers 400 without this header.
HTMX = {"HX-Request": "true"}
# Source marker origin of Open Inwoner's beheerhandleiding; the reason starts with the chapter.
OI_MANUAL = "upstream maykinmedia/open-inwoner docs/beheerhandleiding"
# Open Inwoner's default action_required_deadline_days.
ACTION_DEADLINE_DAYS = 15
# Django's Dutch month names, as Open Inwoner's mails write a date: "16 december 2026".
MONTHS = (
    "januari",
    "februari",
    "maart",
    "april",
    "mei",
    "juni",
    "juli",
    "augustus",
    "september",
    "oktober",
    "november",
    "december",
)


def portal_login_url(env: Environment, method: str, next_path: str = "/") -> str:
    """Return the URL that starts the portal's login with "digid" or "eherkenning" and returns to next_path."""
    return f"{env.profile.urls['openinwoner']}/{method}-oidc/authenticate/?next={next_path}"


def portal_login(page: Page, env: Environment, method: str, user: KeycloakUser, next_path: str = "/") -> None:
    """Log the test identity in with "digid" or "eherkenning"; the page ends on the portal, cookie banner closed."""
    portal = env.profile.urls["openinwoner"]
    page.goto(portal_login_url(env, method, next_path))
    keycloak_login(page, user.username, env.credentials.get(user.store_key))
    leave_login_callback(page, portal, "-oidc/callback")
    refuse_cookies(page)
    if "/register/necessary/" in page.url:
        # A first eHerkenning login makes a new account that still needs an e-mail address.
        page.locator('input[name="email"]').fill(user_email(user.username))
        page.get_by_role("button", name="Voltooi registratie").click()
        page.wait_for_url(lambda url: "/register/necessary/" not in url)
        # Open Inwoner ignores `next` after the registration.
        page.goto(portal + next_path)


def mijn_zaken_login(page: Page, env: Environment, who: str = "inwoner") -> None:
    """Log the kind of user of LOGINS in; the page ends on Mijn zaken."""
    identity, method = LOGINS[who]
    portal_login(page, env, method, identity, MIJN_ZAKEN)


def open_zaak_status(page: Page, env: Environment, zaak: JsonObject, who: str = "inwoner") -> None:
    """Log the kind of user of LOGINS in and open the zaak's status page from Mijn zaken."""
    mijn_zaken_login(page, env, who)
    page.locator(f'a[href*="{zaak["uuid"]}"]').first.click()  # noqa: B907  # CSS selector


def portal_session(env: Environment, method: str, user: KeycloakUser) -> requests.Session:
    """Return a session logged in to the portal with "digid" or "eherkenning", without a browser.

    A first eHerkenning login needs portal_login: it completes a registration form.
    """
    http = env.session()
    login = portal_login_url(env, method, MIJN_ZAKEN)
    expect_status(form_login(http, login, user.username, env.credentials.get(user.store_key)), HTTPStatus.OK)
    return http


def portal_zaak(  # noqa: PLR0913, PLR0917  # the zaak's initiator
    openzaak: ApiClient,
    registry: ResourceRegistry,
    parts: ZaaktypeParts,
    identity: KeycloakUser = INWONER,
    generiek: str = "initiator",
    machtiging: str = "",
    *,
    first_status: bool = True,
    **fields: object,
) -> JsonObject:
    """Create an openbaar zaak with its first status (Open Inwoner hides zaken without one) and the identity's rol.

    generiek and machtiging: the omschrijvingGeneriek of the identity's roltype and its indicatieMachtiging;
    fields override the zaak's, as in make_zaak.
    """
    zaak = make_zaak(openzaak, registry, parts.zaaktype, **fields)
    attributes = identity.attributes
    roltype = parts.roltypen[generiek]
    if "bsn" in attributes:
        make_rol(openzaak, registry, zaak, roltype, "natuurlijk_persoon", machtiging, inpBsn=attributes["bsn"][0])
    else:
        # The login carries the vestiging, and Open Inwoner filters on it too.
        vestiging = {"kvkNummer": attributes["kvk"][0], "vestigingsNummer": attributes["vestigingsnummer"][0]}
        make_rol(openzaak, registry, zaak, roltype, "niet_natuurlijk_persoon", machtiging, **vestiging)
    if first_status:
        make_status(openzaak, zaak, str(parts.statustypen[0]["url"]))
    return zaak


def zaak_status_url(fragment: str, list_url: str, zaak: JsonObject) -> str:
    """Return the URL of the zaak's status page that the Mijn zaken fragment from list_url links to.

    LookupError when the fragment does not list the zaak.
    """
    match = re.search(rf'href="([^"]*/{re.escape(str(zaak["uuid"]))}/status/)"', fragment)
    if not match:
        msg = f"Mijn zaken at {list_url} does not list zaak {zaak['identificatie']}"
        raise LookupError(msg)
    return urljoin(list_url, match[1])


def is_zaak_listed(portal: requests.Session, env: Environment, zaak: JsonObject) -> bool:
    """Whether the logged-in portal session's Mijn zaken, searched on the zaak's identificatie, lists the zaak."""
    list_url = f"{env.profile.urls['openinwoner']}{MIJN_ZAKEN}content/"
    found = portal.get(list_url, params={"search": str(zaak["identificatie"])}, headers=HTMX)
    try:
        zaak_status_url(expect_status(found, HTTPStatus.OK).text, list_url, zaak)
    except LookupError:
        return False
    return True


def ask_anonymously(page: Page, env: Environment, subject: str, vraag: str, email: str) -> None:
    """Ask a question in the contact form without a login, as "Anoniem Test" with this e-mail address."""
    page.goto(f"{env.profile.urls['openinwoner']}/contactformulier/")
    refuse_cookies(page)
    form = page.locator("#contactmoment-form")
    form.locator('select[name="subject"]').select_option(label=subject)
    fields = {
        'input[name="first_name"]': "Anoniem",
        'input[name="last_name"]': "Test",
        'input[name="email"]': email,
        'textarea[name="question"]': vraag,
    }
    for selector, text in fields.items():
        form.locator(selector).fill(text)
    solve_captcha(page)
    form.get_by_role("button", name="Verzenden").click()


def begeleider_login(page: Page, env: Environment) -> None:
    """Log the test begeleider (bootstrap OI_BEGELEIDER) in with its password.

    The login page shows the password form only when registration is allowed, so the browser
    posts it itself, with the CSRF token of the contact form page.
    """
    portal = env.profile.urls["openinwoner"]
    page.goto(f"{portal}/contactformulier/")
    body = {
        "csrfmiddlewaretoken": page.locator('input[name="csrfmiddlewaretoken"]').first.input_value(),
        "username": str(OI_BEGELEIDER.params["email"]),
        "password": env.credentials.get(str(OI_BEGELEIDER.store_key)),
    }
    page.evaluate(
        "([url, body]) => fetch(url, {method: 'POST', body: new URLSearchParams(body), redirect: 'manual'})",
        [f"{portal}/accounts/login/", body],
    )
    refuse_cookies(page)


def reset_begeleider(env: Environment) -> None:
    """Delete the test begeleider's plans and drop its contacts (snippet oi_begeleider_reset)."""
    params = {"email": OI_BEGELEIDER.params["email"]}
    run_snippet(env.kube, env.deployment_for("openinwoner"), "oi_begeleider_reset", params)


def solve_captcha(page: Page) -> None:
    """Answer the sum ("Wat is 6 - 3?") the contact form asks anonymous users."""
    question = page.locator(".captcha__check").inner_text()
    match = re.search(r"(\d+)\s*([+-])\s*(\d+)", question)
    if not match:
        msg = f"no sum in Open Inwoner's captcha: {question!r}"
        raise AssertionError(msg)
    first, second = int(match[1]), int(match[3])
    answer = first + second if match[2] == "+" else first - second
    page.locator('input[name="captcha"]').fill(str(answer))


def choose_document(page: Page, name: str, content: bytes) -> Locator:
    """Choose a file in the upload form on the zaak status page; returns the form's upload button."""
    upload = page.locator("#document-upload")
    upload.locator('input[name="file"]').set_input_files(
        files=[{"name": name, "mimeType": "text/plain", "buffer": content}]
    )
    return upload.get_by_role("button", name="Upload documenten")


def upload_document(page: Page, name: str, content: bytes) -> None:
    """Upload a file with the form on the zaak status page the browser shows; returns when Open Inwoner answered."""
    button = choose_document(page, name, content)
    with page.expect_response(lambda response: response.request.method == "POST" and "/document-form/" in response.url):
        button.click()


def is_virus_scan_enabled(env: Environment) -> bool:
    """Return True when Open Inwoner scans uploads with ClamAV."""
    return bool(run_snippet(env.kube, env.deployment_for("openinwoner"), "oi_virus_scan", {"action": "read"}))


def kvk_api_root(env: Environment) -> str:
    """Open Inwoner's KvK API root; empty when unset (podiumd before 4.10.0 leaves it to the admin)."""
    return str(run_snippet(env.kube, env.deployment_for("openinwoner"), "oi_kvk_api_root", {}))


def openklant_settings(env: Environment, *fields: str) -> dict[str, str]:
    """Return fields of Open Inwoner's Open Klant 2 configuration, such as mijn_vragen_kanaal, as text."""
    params: dict[str, object] = {"action": "read", "fields": list(fields)}
    return cast("dict[str, str]", run_snippet(env.kube, env.deployment_for("openinwoner"), "oi_openklant", params))


def forget_questions(env: Environment, partij_uuid: str) -> None:
    """Drop the partij's cached Mijn vragen, which hide an answer registered outside the portal for up to 5 minutes."""
    run_snippet(env.kube, env.deployment_for("openinwoner"), "oi_questions_cache", {"partij": partij_uuid})


def set_account(env: Environment, bsn: str, **fields: object) -> dict[str, object]:
    """Set fields of the Open Inwoner account with this BSN; their old values, to set back."""
    params: dict[str, object] = {"bsn": bsn, "fields": fields}
    return cast("dict[str, object]", run_snippet(env.kube, env.deployment_for("openinwoner"), "oi_account", params))


def count_accounts(env: Environment, **lookup: str) -> int:
    """How many Open Inwoner accounts match the lookup, e.g. bsn=... or kvk=..."""
    params: dict[str, object] = {"count": lookup}
    return int(str(run_snippet(env.kube, env.deployment_for("openinwoner"), "oi_account", params)))


def make_account(env: Environment, registry: ResourceRegistry, bsn: str, email: str) -> None:
    """Create an Open Inwoner DigiD account with this BSN and e-mail address, case notifications on."""
    deployment = env.deployment_for("openinwoner")
    run_snippet(env.kube, deployment, "oi_account", {"create": {"bsn": bsn, "email": email}})
    registry.add_snippet(f"Open Inwoner account {bsn}", env.kube, deployment, "oi_account", {"delete": bsn})


def configure_zaaktype(
    env: Environment,
    registry: ResourceRegistry,
    identificatie: str,
    *,
    notify: bool | None = None,
    **fields: Mapping[str, object],
) -> None:
    """Configure a zaaktype of the test catalogus in Open Inwoner like the test zaaktype.

    notify: the portal's mail on each status and on a document of the test informatieobjecttype, on or off; it also
    configures each statustype. fields zaaktype, iot and statustype: fields of the zaaktype's, the test
    informatieobjecttype's and (with notify) each statustype's configuration, such as zaken_visible_from.
    """
    deployment = env.deployment_for("openinwoner")
    params = {**OI_ZAAKTYPE_CONFIG.params, "identificatie": identificatie, "fields": fields}
    if notify is not None:
        params["notify"] = notify
    applied = cast(
        "JsonObject", run_snippet(env.kube, deployment, OI_ZAAKTYPE_CONFIG.snippet, {**params, "action": "apply"})
    )
    undo = {**params, "action": "remove", "record": applied["record"]}
    registry.add_snippet(
        f"Open Inwoner zaaktype {identificatie}", env.kube, deployment, OI_ZAAKTYPE_CONFIG.snippet, undo
    )


def action_deadline(now: datetime | None = None) -> str:
    """Return the deadline an Actie nodig mail sent now names; Open Inwoner's workers take the UTC date."""
    day = (now or datetime.now(tz=UTC)).date() + timedelta(days=ACTION_DEADLINE_DAYS)
    return f"{day.day} {MONTHS[day.month - 1]} {day.year}"


def notification_outcome(env: Environment, resource_url: str) -> JsonObject | None:
    """Status and processing output of Open Inwoner's latest notification about the resource; None before one."""
    params: dict[str, object] = {"resource_url": resource_url}
    found = run_snippet(env.kube, env.deployment_for("openinwoner"), "oi_notification_record", params)
    return cast("JsonObject | None", found)


def set_site_configuration(env: Environment, **fields: object) -> dict[str, object]:
    """Set fields of Open Inwoner's SiteConfiguration; their old values, to set back."""
    deployment = env.deployment_for("openinwoner")
    return cast("dict[str, object]", run_snippet(env.kube, deployment, "oi_site_configuration", {"fields": fields}))


def search_data(env: Environment, action: str, tag: str, products: list[dict[str, object]] | None = None) -> JsonObject:
    """Seed, read or remove the search test data whose slugs and remarks start with the tag (snippet oi_search_data)."""
    params: dict[str, object] = {"action": action, "tag": tag, "products": products or []}
    return cast("JsonObject", run_snippet(env.kube, env.deployment_for("openinwoner"), "oi_search_data", params))


def search_page(http: requests.Session, oi_url: str, **params: str) -> str:
    """Return the HTML of Open Inwoner's search results page; fails when Open Inwoner says its search is down."""
    html = expect_status(http.get(f"{oi_url}/search/", params=params), HTTPStatus.OK).text
    # Shown when Elasticsearch refuses or cannot answer the query.
    if "zoekfunctie is tijdelijk niet beschikbaar" in html:
        msg = "Open Inwoner's search failed (search error)"
        raise AssertionError(msg)
    return html
