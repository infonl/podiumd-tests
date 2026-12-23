"""Open Inwoner (the portal): a DigiD or eHerkenning login through Keycloak's mock (wiring W1)."""

from __future__ import annotations

import json
import re

from datetime import UTC
from datetime import datetime
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import cast
from urllib.parse import urljoin

import pytest

from playwright.sync_api import expect

from podiumd_tests.auth.keycloak import form_login
from podiumd_tests.auth.keycloak_admin import user_email
from podiumd_tests.bootstrap import steps
from podiumd_tests.bootstrap.openinwoner import KVK_CONFIG
from podiumd_tests.bootstrap.openinwoner import OI_CMS_PAGES
from podiumd_tests.bootstrap.openinwoner import OI_PAGES
from podiumd_tests.bootstrap.openinwoner import OI_SETTINGS
from podiumd_tests.bootstrap.openinwoner import SITE_CONFIGURATION
from podiumd_tests.browser import browser_session
from podiumd_tests.browser import keycloak_login
from podiumd_tests.browser import leave_login_callback
from podiumd_tests.browser import refuse_cookies
from podiumd_tests.django_snippets import run_snippet
from podiumd_tests.django_snippets import set_solo_fields
from podiumd_tests.json_data import entries
from podiumd_tests.mailpit import mail_link
from podiumd_tests.oidc import LOGIN_PATHS
from podiumd_tests.responses import expect_status
from podiumd_tests.seed.openklant import clean_up_object_klantcontacten
from podiumd_tests.seed.openklant import delete_digitale_adressen
from podiumd_tests.seed.openklant import object_klantcontacten
from podiumd_tests.seed.openklant import partijen_of
from podiumd_tests.seed.openzaak import make_rol
from podiumd_tests.seed.openzaak import make_status
from podiumd_tests.seed.openzaak import make_zaak
from podiumd_tests.sources import regressietestscript
from podiumd_tests.wait import wait_until

if TYPE_CHECKING:
    from collections.abc import Callable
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

# The portal's kinds of user: their test identity and login method.
LOGINS = {
    "inwoner": (steps.INWONER, "digid"),
    "bedrijf": (steps.BEDRIJF, "eherkenning"),
    "bedrijf-kvk": (steps.BEDRIJF_KVK, "eherkenning"),
}
# Open Inwoner's OIDC client per portal login method.
LOGIN_CLIENTS = {"digid": "oidc-digid", "eherkenning": "oidc-eherkenning"}
# The kinds of user of a test that opens a zaak's detail or searches Mijn zaken.
WHO = [
    "inwoner",
    pytest.param(
        "bedrijf",
        marks=pytest.mark.xfail(
            strict=True,
            reason="[open-inwoner-2] Open Inwoner 2.4.3 to 2.5.1: with fetch_eherkenning_zaken_with_openzaak_120_params"
            " Mijn zaken lists a zaak by nietNatuurlijkPersoon.vestigingsNummer, but its detail and the search of"
            " Mijn zaken accept only a vestiging rol (fetch_roles_for_zaak_and_vestigingsnummer): the detail answers"
            " 404, the search finds nothing; not yet reported upstream",
        ),
    ),
]
# Where Open Inwoner asks an eHerkenning login without vestigingsnummer to choose the rechtspersoon or a vestiging;
# the page renders its text with JavaScript after the load.
BRANCH_CHOICE = "/kvk/branches/"
# Where Open Inwoner sends a user with an unverified e-mail address (SiteConfiguration.email_verification_required).
EMAIL_VERIFICATION = "/register/email/verification/"
# The name a first login without BRP registers, as the test identities' accounts have it.
REGISTRATION_NAME = {"first_name": "PodiumD", "last_name": "test"}
# Bootstrap steps of Mijn zaken: the logins (wiring W1), pages (W5), zaken (W4) and settings.
MIJN_ZAKEN_WIRING = ("openinwoner-oidc-mock", "openinwoner-cms-pages", "openinwoner-zgw-group", OI_SETTINGS.name)
MIJN_ZAKEN = "/mijn-zaken/"
MIJN_VRAGEN = "/mijn-zaken/contactmomenten/"
# The inwoner's own pages, by the apphook of their CMS page and the path below it.
MIJN_PAGES = (("ProfileApphook", ""), ("ProfileApphook", "edit/"), ("CasesApphook", ""))
# Mijn zaken shows this many zaken a page.
PAGE_SIZE = 9
# The title of the portal's homepage: bootstrap's Welkom bij PodiumD, or an environment's own home page ("Home" on
# ontw-dimp), which the bootstrap keeps.
HOMEPAGE_TITLE = re.compile(r"^home\b|welkom|podiumd", re.IGNORECASE)
# The header's menu of the logged-in user.
USER_MENU = "nav.primary-navigation__authenticated"
# Mijn zaken loads its list and a zaak's status after the page itself, slower with much data.
LIST_TIMEOUT_MS = 30_000
# Mijn zaken loads its list and a zaak's status as htmx fragments; the list answers 400 without this header.
HTMX = {"HX-Request": "true"}
# Source marker origin of Open Inwoner's beheerhandleiding; the reason starts with the chapter.
OI_MANUAL = "upstream maykinmedia/open-inwoner docs/beheerhandleiding"
# Source marker origin of the regression sheet's tab for the Open Inwoner 2.5.0 upgrade.
OI_TESTSCRIPT = regressietestscript("Open Inwoner 2.5.0", "Testscript")
PORTAAL = regressietestscript("Portaal")
# The xdist group of the tests that log the Keycloak test admin in to Open Inwoner's admin: each login takes back the
# superuser that superuser_session gives it.
ADMIN_GROUP = "openinwoner-admin"
# Open Inwoner's default action_required_deadline_days.
ACTION_DEADLINE_DAYS = 15
# Django's Dutch month names.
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


def admin_login(page: Page, env: Environment) -> None:
    """Log the Keycloak test admin in to Open Inwoner's admin: staff, without BSN or KvK number."""
    portal = env.profile.urls["openinwoner"]
    page.goto(portal + LOGIN_PATHS["openinwoner"])
    keycloak_login(page, steps.ADMIN.username, env.credentials.get(steps.ADMIN.store_key))
    leave_login_callback(page, portal, "oidc/callback")


def superuser_session(page: Page, env: Environment, registry: ResourceRegistry) -> requests.Session:
    """Log the Keycloak test admin in to Open Inwoner's admin and make it superuser; cleanup takes that back.

    Its Keycloak groups give it no superuser (admin-oidc superuser_group_names); each login syncs that again.
    """
    admin_login(page, env)
    deployment = env.deployment_for("openinwoner")
    params: dict[str, object] = {"email": user_email(steps.ADMIN.username), "fields": {"is_superuser": True}}
    old = run_snippet(env.kube, deployment, "oi_account", params)
    undo = {**params, "fields": old}
    registry.add_snippet(
        f"superuser of {steps.ADMIN.username} in Open Inwoner", env.kube, deployment, "oi_account", undo
    )
    return browser_session(page, env)


def portal_login(  # noqa: PLR0913  # the login and an optional registration step
    page: Page,
    env: Environment,
    method: str,
    user: KeycloakUser,
    next_path: str = "/",
    *,
    registration: Callable[[Page], None] | None = None,
    verify_email: bool = True,
) -> None:
    """Log the test identity in with "digid" or "eherkenning"; the page ends on the portal, cookie banner closed.

    registration: called on the registration form of a first login, before it is completed.
    verify_email: where Open Inwoner asks for the address's verification, mark it verified and go on.
    """
    portal = env.profile.urls["openinwoner"]
    if next_path.startswith(MIJN_ZAKEN):
        forget_zaken(env, user)
    page.goto(portal_login_url(env, method, next_path))
    keycloak_login(page, user.username, env.credentials.get(user.store_key))
    leave_login_callback(page, portal, "-oidc/callback")
    refuse_cookies(page)
    choice = BRANCH_CHOICE in page.url
    if choice:
        # The preselected choice is the rechtspersoon: the zaken of the company and all its vestigingen.
        with page.expect_navigation():
            page.get_by_role("button", name="Ga door").click()
    registers = has_registered(page, user, registration)
    # Open Inwoner ignores `next` after the registration and the choice of vestiging.
    account = account_lookup(user) if verify_email else None
    _end_on(page, env, portal + next_path, account, reopen=choice or registers)


def _end_on(page: Page, env: Environment, url: str, account: dict[str, str] | None, *, reopen: bool) -> None:
    """Open url after the login's own pages where needed; with an account, pass the verification of its address."""
    if reopen:
        page.goto(url)
    if account:
        pass_email_verification(page, env, account, url)


def account_lookup(user: KeycloakUser) -> dict[str, str]:
    """Return how to find a test identity's Open Inwoner account: its BSN, else the address its registration gave."""
    if "bsn" in user.attributes:
        return {"bsn": user.attributes["bsn"][0]}
    return {"email": user_email(user.username)}


def verify_account_email(env: Environment, account: dict[str, str]) -> None:
    """Mark the account's current e-mail address verified, as the link in Open Inwoner's verification mail does."""
    run_snippet(env.kube, env.deployment_for("openinwoner"), "oi_account", {"verify": account})


def pass_email_verification(page: Page, env: Environment, account: dict[str, str], next_url: str) -> None:
    """On Open Inwoner's verification page, mark the account's address verified and open next_url."""
    if EMAIL_VERIFICATION in page.url:
        verify_account_email(env, account)
        page.goto(next_url)


def portal_logout(page: Page) -> None:
    """Log out with Uitloggen in the user menu and Nu uitloggen on the confirm page."""
    menu = page.locator(USER_MENU)
    menu.locator(".primary-navigation--toggle").click()
    menu.get_by_role("link", name="Uitloggen").click()
    page.wait_for_url(re.compile(r"/accounts/logout-confirm/"))
    # The confirm page also logs out by itself after 4 seconds.
    with page.expect_navigation():
        page.get_by_role("button", name="Nu uitloggen").click()


def has_registered(page: Page, user: KeycloakUser, registration: Callable[[Page], None] | None) -> bool:
    """Return whether a first login showed the registration form, after completing it."""
    if "/register/necessary/" not in page.url:
        return False
    if registration:
        registration(page)
    _complete_registration(page, user)
    return True


def _complete_registration(page: Page, user: KeycloakUser) -> None:
    """Complete the registration a first login asks for: an e-mail address, and without BRP a name."""
    page.locator('input[name="email"]').fill(user_email(user.username))
    for field, value in REGISTRATION_NAME.items():
        name = page.locator(f"input[name={field!r}]")
        if name.count() and not name.input_value():
            name.fill(value)
    page.get_by_role("button", name="Voltooi registratie").click()
    page.wait_for_url(lambda url: "/register/necessary/" not in url)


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
    forget_zaken(env, user)
    http = env.session()
    login = portal_login_url(env, method, MIJN_ZAKEN)
    landed = expect_status(form_login(http, login, user.username, env.credentials.get(user.store_key)), HTTPStatus.OK)
    if EMAIL_VERIFICATION in landed.url:
        verify_account_email(env, account_lookup(user))
    return http


def portal_zaak(  # noqa: PLR0913, PLR0917  # the zaak's initiator
    openzaak: ApiClient,
    registry: ResourceRegistry,
    parts: ZaaktypeParts,
    identity: KeycloakUser = steps.INWONER,
    generiek: str = "initiator",
    machtiging: str = "",
    *,
    first_status: bool = True,
    vestigingsnummer: str = "",
    **fields: object,
) -> JsonObject:
    """Create an openbaar zaak with its first status and the identity's rol.

    generiek and machtiging: the omschrijvingGeneriek of the identity's roltype and its indicatieMachtiging;
    vestigingsnummer: of a company's rol, instead of the identity's; fields override the zaak's, as in make_zaak.
    """
    zaak = make_zaak(openzaak, registry, parts.zaaktype, **fields)
    attributes = identity.attributes
    roltype = parts.roltypen[generiek]
    if "bsn" in attributes:
        make_rol(openzaak, registry, zaak, roltype, "natuurlijk_persoon", machtiging, inpBsn=attributes["bsn"][0])
    else:
        # A login with a vestiging lists only that vestiging's zaken, one without all of the company's.
        vestiging = vestigingsnummer or attributes.get("vestigingsnummer", [""])[0]
        company = {"kvkNummer": attributes["kvk"][0], **({"vestigingsNummer": vestiging} if vestiging else {})}
        make_rol(openzaak, registry, zaak, roltype, "niet_natuurlijk_persoon", machtiging, **company)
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


def filter_on_a_phone(page: Page, status: str) -> None:
    """Filter Mijn zaken on a status as on a phone: its Filters button opens the filters, Toon applies them."""
    page.locator(".filter-bar__mobile-button .show-modal").first.click()
    page.locator("label:visible", has_text=status).click()
    page.locator("button:visible", has_text="Toon").click()


def mijn_zaken_link(portal: requests.Session, env: Environment, zaak: JsonObject) -> str | None:
    """Return the zaak's status page URL in Mijn zaken searched on its identificatie; None when not listed."""
    list_url = f"{env.profile.urls['openinwoner']}{MIJN_ZAKEN}content/"
    found = portal.get(list_url, params={"search": str(zaak["identificatie"])}, headers=HTMX)
    try:
        return zaak_status_url(expect_status(found, HTTPStatus.OK).text, list_url, zaak)
    except LookupError:
        return None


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
    """Log the test begeleider (bootstrap steps.OI_BEGELEIDER) in with its password.

    The login page shows the password form only when registration is allowed, so the browser
    posts it itself, with the CSRF token of the contact form page.
    """
    portal = env.profile.urls["openinwoner"]
    page.goto(f"{portal}/contactformulier/")
    body = {
        "csrfmiddlewaretoken": page.locator('input[name="csrfmiddlewaretoken"]').first.input_value(),
        "username": str(steps.OI_BEGELEIDER.params["email"]),
        "password": env.credentials.get(str(steps.OI_BEGELEIDER.store_key)),
    }
    page.evaluate(
        "([url, body]) => fetch(url, {method: 'POST', body: new URLSearchParams(body), redirect: 'manual'})",
        [f"{portal}/accounts/login/", body],
    )
    refuse_cookies(page)
    page.goto(f"{portal}/")
    pass_email_verification(page, env, {"email": body["username"]}, f"{portal}/")


def reset_begeleider(env: Environment) -> None:
    """Delete the test begeleider's plans and drop its contacts (snippet oi_begeleider_reset)."""
    params = {"email": steps.OI_BEGELEIDER.params["email"]}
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


def ask_about_zaak(page: Page, vraag: str) -> None:
    """Ask the question with the contact form of the zaak status page the browser shows."""
    # htmx loads the form after the page (status/content/); typing before that settles leaves the button disabled.
    question = page.locator('#contact-form textarea[name="question"]')
    question.wait_for()
    page.wait_for_load_state("networkidle")
    question.fill(vraag)
    submit = page.locator("#submit_contact")
    expect(submit).not_to_have_class(re.compile(r"button--disabled"))
    submit.click()
    # Open Inwoner then reloads the status page with the result; a goto during that reload is interrupted.
    expect(page.locator(".notification--success").first).to_be_visible(timeout=LIST_TIMEOUT_MS)


def ask_on_zaak(  # noqa: PLR0913, PLR0917  # the page, the zaak, the question and its cleanup
    page: Page,
    env: Environment,
    openklant: ApiClient,
    registry: ResourceRegistry,
    zaak: JsonObject,
    vraag: str,
    who: str = "inwoner",
) -> list[str]:
    """Log the kind of user of LOGINS in, ask the question on the zaak; return the klantcontacten about the zaak."""
    clean_up_object_klantcontacten(openklant, registry, str(zaak["uuid"]))
    open_zaak_status(page, env, zaak, who)
    ask_about_zaak(page, vraag)
    return wait_until(
        lambda: object_klantcontacten(openklant, str(zaak["uuid"])),
        timeout=30,
        description=f"klantcontact about zaak {zaak['uuid']}",
    )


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


def enabled_logins(env: Environment) -> dict[str, str]:
    """Return the portal login methods Open Inwoner offers, with their provider's authorization endpoint.

    eHerkenning also needs Open Inwoner's site switch.
    """
    clients: dict[str, object] = {client: {} for client in LOGIN_CLIENTS.values()}
    params: dict[str, object] = {"action": "enabled", "clients": clients}
    found = cast("dict[str, object]", run_snippet(env.kube, env.deployment_for("openinwoner"), "oidc_mock", params))
    endpoints = cast("dict[str, str]", found["clients"])
    offered = {method: endpoints.get(client, "") for method, client in LOGIN_CLIENTS.items()}
    if not found.get("eherkenning_site"):
        offered["eherkenning"] = ""
    return {method: endpoint for method, endpoint in offered.items() if endpoint}


def solo_config(env: Environment, action: str, model: str, fields: dict[str, object]) -> dict[str, object]:
    """Run snippet solo_config on one of Open Inwoner's configuration models (bootstrap.openinwoner)."""
    params: dict[str, object] = {"action": action, "configs": {model: fields}}
    return cast("dict[str, object]", run_snippet(env.kube, env.deployment_for("openinwoner"), "solo_config", params))


def is_virus_scan_enabled(env: Environment) -> bool:
    """Return True when Open Inwoner scans uploads with ClamAV."""
    return bool(solo_config(env, "read", SITE_CONFIGURATION, {"enable_virus_scan": None})["enable_virus_scan"])


def kvk_api_root(env: Environment) -> str:
    """Open Inwoner's KvK API root; empty when unset (podiumd before 4.10.0 leaves it to the admin)."""
    return str(solo_config(env, "read", KVK_CONFIG, {"api_root": None})["api_root"] or "")


def openklant_settings(env: Environment, *fields: str) -> dict[str, str]:
    """Return fields of Open Inwoner's Open Klant 2 configuration, such as mijn_vragen_kanaal, as text."""
    params: dict[str, object] = {"action": "read", "fields": list(fields)}
    return cast("dict[str, str]", run_snippet(env.kube, env.deployment_for("openinwoner"), "oi_openklant", params))


def forget_questions(env: Environment, partij_uuid: str) -> None:
    """Drop the partij's cached Mijn vragen, which hide an answer registered outside the portal for up to 5 minutes."""
    run_snippet(env.kube, env.deployment_for("openinwoner"), "oi_cache", {"partij": partij_uuid})


def forget_zaken(env: Environment, user: KeycloakUser) -> None:
    """Drop the identity's cached zaak lists, which hide a new zaak for up to 5 minutes."""
    identifiers = [value for key in ("bsn", "kvk", "rsin") for value in user.attributes.get(key, [])]
    run_snippet(env.kube, env.deployment_for("openinwoner"), "oi_cache", {"identifiers": identifiers})


def add_page(env: Environment, registry: ResourceRegistry, wanted: Mapping[str, object]) -> None:
    """Add a CMS page under the home page, as bootstrap's pages are (snippet oi_cms_pages); cleanup removes it."""
    params: dict[str, object] = {
        **OI_CMS_PAGES.params,
        "pages": [OI_PAGES[0], wanted],
        "author": f"{registry.tagged('cms')}@example.invalid",
    }
    deployment = env.deployment_for("openinwoner")
    applied = cast("JsonObject", run_snippet(env.kube, deployment, "oi_cms_pages", {**params, "action": "apply"}))
    undo = {**params, "action": "remove", "record": applied["record"]}
    registry.add(f"Open Inwoner page {wanted['slug']}", lambda: run_snippet(env.kube, deployment, "oi_cms_pages", undo))


def follow_verification_link(page: Page, env: Environment, html: str) -> None:
    """Open the e-mail verification link of Open Inwoner's verification mail (its HTML) in the browser."""
    page.goto(urljoin(env.profile.urls["openinwoner"], mail_link(html, "/verification/")))


def sidenav_items(page: Page) -> list[JsonObject]:
    """Return the side navigation's items (label, href, current) on the page the browser shows; none without it."""
    data = page.locator("#sidenav-menu-data")
    return entries(json.loads(data.text_content() or "[]")) if data.count() else []


def set_account(env: Environment, bsn: str, **fields: object) -> dict[str, object]:
    """Set fields of the Open Inwoner account with this BSN; their old values, to set back."""
    params: dict[str, object] = {"bsn": bsn, "fields": fields}
    return cast("dict[str, object]", run_snippet(env.kube, env.deployment_for("openinwoner"), "oi_account", params))


def delete_account(env: Environment, bsn: str, prepared: dict[str, str] | None = None) -> None:
    """Delete the Open Inwoner accounts with this BSN; then create the prepared account, as bootstrap does."""
    params: dict[str, object] = {"delete": bsn, **({"prepare": [prepared]} if prepared else {})}
    run_snippet(env.kube, env.deployment_for("openinwoner"), "oi_account", params)


def forget_inwoner(env: Environment, openklant: ApiClient, bsn: str) -> None:
    """Delete the Open Inwoner accounts with this BSN and its partijen's digitale adressen.

    Open Inwoner skips the registration form, and its channel choice, when the partij has an e-mail address.
    """
    delete_account(env, bsn)
    for partij in partijen_of(openklant, bsn):
        delete_digitale_adressen(openklant, partij)


def register_anew(page: Page, env: Environment, openklant: ApiClient, user: KeycloakUser) -> None:
    """Delete the DigiD identity's account and its partij's digitale adressen, then register it by a login.

    The account then has one e-mail address, the identity's, in Open Inwoner and Open Klant. The partij stays: Open
    Inwoner caches its uuid (OpenKlant2Config.partij_cache_timeout).
    """
    forget_inwoner(env, openklant, user.attributes["bsn"][0])
    portal_login(page, env, "digid", user)
    page.context.clear_cookies()


def count_accounts(env: Environment, **lookup: str) -> int:
    """How many Open Inwoner accounts match the lookup, e.g. bsn=... or kvk=..."""
    params: dict[str, object] = {"count": lookup}
    return int(str(run_snippet(env.kube, env.deployment_for("openinwoner"), "oi_account", params)))


def make_account(
    env: Environment, registry: ResourceRegistry, bsn: str, email: str, *, notifications: bool = True
) -> None:
    """Create an Open Inwoner DigiD account with this BSN and e-mail address, its case notifications on or off."""
    deployment = env.deployment_for("openinwoner")
    account = {"bsn": bsn, "email": email, "cases_notifications": notifications}
    run_snippet(env.kube, deployment, "oi_account", {"create": account})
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
    params = {**steps.OI_ZAAKTYPE_CONFIG.params, "identificatie": identificatie, "fields": fields}
    if notify is not None:
        params["notify"] = notify
    _apply_zaaktype_config(env, registry, params)


def configure_informatieobjecttype(
    env: Environment, registry: ResourceRegistry, identificatie: str, omschrijving: str
) -> None:
    """Configure another informatieobjecttype of a zaaktype of the test catalogus in Open Inwoner, uploads on."""
    params = {**steps.OI_ZAAKTYPE_CONFIG.params, "identificatie": identificatie, "iot_omschrijving": omschrijving}
    _apply_zaaktype_config(env, registry, {**params, "fields": {}})


def _apply_zaaktype_config(env: Environment, registry: ResourceRegistry, params: dict[str, object]) -> None:
    """Apply the zaaktype configuration snippet with params and register its undo."""
    deployment = env.deployment_for("openinwoner")
    applied = cast(
        "JsonObject", run_snippet(env.kube, deployment, steps.OI_ZAAKTYPE_CONFIG.snippet, {**params, "action": "apply"})
    )
    undo = {**params, "action": "remove", "record": applied["record"]}
    registry.add_snippet(
        f"Open Inwoner zaaktype {params['identificatie']}", env.kube, deployment, steps.OI_ZAAKTYPE_CONFIG.snippet, undo
    )


def action_deadline(now: datetime | None = None) -> str:
    """Return the deadline an Actie nodig mail sent now names; Open Inwoner's workers take the UTC date."""
    return dutch_date((now or datetime.now(tz=UTC)) + timedelta(days=ACTION_DEADLINE_DAYS))


def dutch_date(day: datetime) -> str:
    """Return the day as Open Inwoner writes it: "16 december 2026"."""
    return f"{day.day} {MONTHS[day.month - 1]} {day.year}"


def notification_outcome(env: Environment, resource_url: str) -> JsonObject | None:
    """Id, status and processing output of Open Inwoner's latest notification about the resource; None before one."""
    params: dict[str, object] = {"resource_url": resource_url}
    found = run_snippet(env.kube, env.deployment_for("openinwoner"), "oi_notification_record", params)
    return cast("JsonObject | None", found)


def set_config_fields(env: Environment, model: str, **fields: object) -> dict[str, object]:
    """Set fields of one of Open Inwoner's configuration models; the old values of those it changed, to set back."""
    return set_solo_fields(env.kube, env.deployment_for("openinwoner"), model, fields)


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


def mijn_pages(env: Environment) -> list[str]:
    """Return the paths of MIJN_PAGES on the environment; LookupError names an apphook no page has."""
    apphooks = sorted({apphook for apphook, _ in MIJN_PAGES})
    found = cast(
        "dict[str, str]",
        run_snippet(env.kube, env.deployment_for("openinwoner"), "oi_apphook_paths", {"apphooks": apphooks}),
    )
    missing = [apphook for apphook in apphooks if apphook not in found]
    if missing:
        msg = f"Open Inwoner has no page with apphook {', '.join(missing)}"
        raise LookupError(msg)
    return [f"{found[apphook]}{below}" for apphook, below in MIJN_PAGES]
