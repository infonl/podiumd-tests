"""Chain: a gemeente begeleider starts a samenwerking (a plan) with an inwoner or company in Open Inwoner.

The begeleider adds the identity's account as a contact, the identity approves, and the plan the
begeleider then makes with it shows in the identity's Samenwerken.
"""

from __future__ import annotations

from datetime import UTC
from datetime import datetime
from datetime import timedelta
from typing import TYPE_CHECKING

import pytest

from playwright.sync_api import expect

from podiumd_tests.auth.keycloak_admin import user_email
from podiumd_tests.bootstrap.steps import OI_BEGELEIDER
from podiumd_tests.mailpit import forget_mails
from podiumd_tests.mailpit import quoted
from podiumd_tests.openinwoner import LOGINS
from podiumd_tests.openinwoner import OI_TESTSCRIPT
from podiumd_tests.openinwoner import begeleider_login
from podiumd_tests.openinwoner import portal_login
from podiumd_tests.openinwoner import reset_begeleider

if TYPE_CHECKING:
    from collections.abc import Callable

    from playwright.sync_api import Page

    from podiumd_tests.bootstrap.keycloak import KeycloakUser
    from podiumd_tests.environment import Environment
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [
    pytest.mark.integration,
    pytest.mark.ui,
    pytest.mark.requires("openinwoner", "keycloak", "cluster"),
    # Every case resets the one begeleider's plans and contacts.
    pytest.mark.xdist_group("openinwoner-begeleider"),
    pytest.mark.source("draaiboek OI-089", "From the portal a gemeente can seek collaboration with a citizen."),
    pytest.mark.source("draaiboek OI-090", "From the portal a gemeente can seek collaboration with a company."),
]

CONTACTS = "/mijn-profiel/contacts/"
# Files of each type the samenwerking takes, with the content type a browser sends for them.
UPLOADS = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "png": "image/png",
}
SAMENWERKEN = "/samenwerken/"


def _prepare(
    page: Page, podiumd_env: Environment, registry: ResourceRegistry, method: str, identity: KeycloakUser
) -> None:
    """Drop the begeleider's plans, contacts and mails, also after the test, and give the identity an account."""
    reset_begeleider(podiumd_env)
    registry.add("plans and contacts of the begeleider", lambda: reset_begeleider(podiumd_env))
    # Open Inwoner mails both sides about the contact request.
    forget_mails(podiumd_env, registry, f"to:{quoted(str(OI_BEGELEIDER.params['email']))}")
    forget_mails(podiumd_env, registry, f'to:{quoted(user_email(identity.username))} subject:"contactpersoon"')
    # The first login makes the identity's account, which the begeleider finds by its e-mail address.
    portal_login(page, podiumd_env, method, identity, CONTACTS)
    page.context.clear_cookies()


def _add_contact(page: Page, podiumd_env: Environment, who: str, identity: KeycloakUser) -> None:
    """The begeleider adds the identity's account as a contact, found by its e-mail address."""
    begeleider_login(page, podiumd_env)
    page.goto(f"{podiumd_env.profile.urls['openinwoner']}{CONTACTS}create/")
    page.locator('input[name="first_name"]').fill("PodiumD")
    page.locator('input[name="last_name"]').fill(who)
    page.locator('input[name="email"]').fill(user_email(identity.username))
    # Clearing the cookies before the POST's answer could log out before the form is saved.
    with page.expect_navigation():
        page.locator('form:has(input[name="email"]) [type="submit"]').click()
    page.context.clear_cookies()


def _approve_contact(page: Page, podiumd_env: Environment, method: str, identity: KeycloakUser) -> None:
    """The identity approves the begeleider's contact request."""
    portal_login(page, podiumd_env, method, identity, CONTACTS)
    with page.expect_navigation():
        page.locator('button[name="contact_approve"]').first.click()
    page.context.clear_cookies()


def _make_plan(page: Page, podiumd_env: Environment, title: str) -> None:
    """The begeleider makes a samenwerking with its only contact."""
    begeleider_login(page, podiumd_env)
    page.goto(f"{podiumd_env.profile.urls['openinwoner']}{SAMENWERKEN}create/")
    page.locator('input[name="title"]').fill(title)
    page.locator('[name="goal"]').fill("Samen een doel halen")
    # A read-only flatpickr field: set the date through flatpickr, which formats it for the form.
    end_date = (datetime.now(tz=UTC) + timedelta(days=30)).date().isoformat()
    page.locator('input[name="end_date"]').evaluate("(field, date) => field._flatpickr.setDate(date, true)", end_date)
    # The begeleider's only contact, after the reset. The checkbox is hidden behind its label,
    # which is empty for a company: its account has no name.
    page.locator('input[name="plan_contacts"]').first.dispatch_event("click")
    with page.expect_navigation():
        page.locator('form:has(input[name="title"]) [type="submit"]').click()
    page.context.clear_cookies()


def _upload_files(page: Page, title: str) -> list[str]:
    """Open the samenwerking from Samenwerken and upload a file of each type of UPLOADS; their names."""
    page.locator("main a", has_text=title).first.click()
    names = []
    for extension, content_type in UPLOADS.items():
        name = f"{title}-{extension}.{extension}"
        # htmx loads the upload form once its place scrolls into view.
        page.locator("#form_upload_wrapper").scroll_into_view_if_needed()
        upload = page.locator("#document-upload")
        upload.locator('input[name="file"]').set_input_files(
            files=[{"name": name, "mimeType": content_type, "buffer": f"podiumd-tests {extension}".encode()}]
        )
        with page.expect_navigation():
            upload.get_by_role("button", name="Upload document").click()
        # The message sits in a web component's slot, which Playwright counts as hidden.
        expect(page.get_by_text("succesvol geüpload")).to_be_attached()
        names.append(name)
    return names


@pytest.mark.tc("OI-089", "OI-090")
@pytest.mark.parametrize("who", ["bedrijf", "inwoner"])
@pytest.mark.scenario("""
    Given an inwoner or company has an account in Open Inwoner
    When the begeleider of the gemeente adds the account as contact
    And the inwoner or company approves the contact
    And the begeleider makes a samenwerking with the contact
    Then the inwoner or company sees the samenwerking in Samenwerken
    When the inwoner or company uploads a pdf, docx and png file to the samenwerking
    Then each upload succeeds and the samenwerking lists the file
""")
@pytest.mark.source(OI_TESTSCRIPT, "B3 Upload in Samenwerkingen bestanden van verschillende typen (pdf, docx, png).")
def test_begeleider_starts_a_samenwerking(
    page: Page, podiumd_env: Environment, registry: ResourceRegistry, need_bootstrap: Callable[..., None], who: str
) -> None:
    """A plan the begeleider makes with the identity as contact shows in its Samenwerken and takes pdf, docx and png."""
    identity, method = LOGINS[who]
    need_bootstrap(identity.name, OI_BEGELEIDER.name, "openinwoner-oidc-mock", "openinwoner-cms-pages")
    _prepare(page, podiumd_env, registry, method, identity)
    _add_contact(page, podiumd_env, who, identity)
    _approve_contact(page, podiumd_env, method, identity)
    title = registry.tagged("samenwerking")
    _make_plan(page, podiumd_env, title)
    portal_login(page, podiumd_env, method, identity, SAMENWERKEN)
    expect(page.locator("main")).to_contain_text(title)
    names = _upload_files(page, title)
    # The newest file is a web component that holds its name in an attribute.
    html = page.content()
    assert [name for name in names if name.rsplit(".", 1)[0] not in html] == []
