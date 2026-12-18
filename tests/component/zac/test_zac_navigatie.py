"""Where ZAC's screens go after completing a taak or deleting a document: back to where it was opened (PZ-7875)."""

from __future__ import annotations

import re

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from playwright.sync_api import expect

from podiumd_tests.bootstrap.bpmn import HARDCODED
from podiumd_tests.bootstrap.bpmn import TOEWIJZING
from podiumd_tests.bootstrap.bpmn import complete_intake
from podiumd_tests.bootstrap.steps import ADMIN
from podiumd_tests.defects import DefectSymptomError
from podiumd_tests.defects import symptom
from podiumd_tests.mailpit import mail_link
from podiumd_tests.responses import expect_status
from podiumd_tests.seed.openzaak import make_document
from podiumd_tests.seed.openzaak import zaaktype_parts
from podiumd_tests.wait import wait_until
from podiumd_tests.workloads import skip_older_than
from podiumd_tests.zac import AFGEROND
from podiumd_tests.zac import LIST_TIMEOUT
from podiumd_tests.zac import NOTIFICATION_TIMEOUT
from podiumd_tests.zac_documents import inbox_document
from podiumd_tests.zac_screens import admin_login
from podiumd_tests.zac_signaleringen import add_dashboard_card
from podiumd_tests.zac_signaleringen import signalering_mail
from podiumd_tests.zac_taken import AANVULLENDE_INFORMATIE
from podiumd_tests.zac_taken import open_task
from podiumd_tests.zac_taken import read_taak
from podiumd_tests.zac_taken import verdelen_taken

if TYPE_CHECKING:
    from collections.abc import Callable

    import requests

    from playwright.sync_api import Locator
    from playwright.sync_api import Page

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.registry import ResourceRegistry

# ZAC returns to where a taak or document was opened from this release on (ZAC #7363).
RETURNS_TO_ORIGIN = (5, 10)
# ZAC also returns after saving a taak from this release on (ZAC #7910).
RETURNS_AFTER_SAVING = (5, 13)

pytestmark = [
    pytest.mark.component,
    pytest.mark.ui,
    pytest.mark.requires("zac", "openzaak", "keycloak", "pabc"),
    pytest.mark.source(
        "PZW 1145372675 20260722 - Uitzoeken user flows in ZAC",
        "After completing a taak or deleting a document the user returns to where they opened it.",
    ),
    # One worker: ZAC answers 500 to parallel adds of the admin's dashboard card, and fixture zac_taken_zaak's
    # throwaway zaaktype is shared with this group.
    pytest.mark.xdist_group("zac-taken-zaaktype"),
]


@pytest.fixture(name="admin_taak")
def fixture_admin_taak(
    podiumd_env: Environment, zac: requests.Session, urls: dict[str, str], bpmn_zaak: JsonObject, zac_group: str
) -> JsonObject:
    """The open taak Hardcoded of a BPMN zaak, which the process assigns to the test admin."""
    skip_older_than(podiumd_env, "zac", RETURNS_TO_ORIGIN, "no return to where a taak was opened")
    complete_intake(zac, urls["zac"], bpmn_zaak, (zac_group, ""), **{TOEWIJZING: True})
    return open_task(zac, urls["zac"], str(bpmn_zaak["uuid"]), HARDCODED)


def _from_zaak(page: Page, zac_url: str, zaak: JsonObject, taak: JsonObject) -> str:
    page.goto(f"{zac_url}/zaken/{zaak['identificatie']}")
    _open_taak_in(page.get_by_role("row").filter(has_text=str(taak["naam"])))
    return f"/zaken/{zaak['identificatie']}"


def _from_dashboard(page: Page, zac_url: str, zaak: JsonObject, _taak: JsonObject) -> str:
    page.goto(f"{zac_url}/")
    card = page.get_by_role("region", name="Aan mij toegewezen taken")
    _open_taak_in(card.get_by_role("row").filter(has_text=str(zaak["identificatie"])))
    return "/"


def _from_werkvoorraad(page: Page, zac_url: str, zaak: JsonObject, taak: JsonObject) -> str:
    page.goto(f"{zac_url}/taken/werkvoorraad")
    page.get_by_role("textbox", name="Hoort bij zaak").fill(str(zaak["identificatie"]))
    rows = page.get_by_role("row").filter(has_text=str(zaak["identificatie"]))
    _open_taak_in(rows.filter(has_text=str(taak["naam"])))
    return "/taken/werkvoorraad"


def _from_search(page: Page, _zac_url: str, zaak: JsonObject, taak: JsonObject) -> str:
    page.get_by_role("textbox", name="Zoeken").first.fill(str(zaak["omschrijving"]))
    page.get_by_role("button", name="Zoeken").click()
    page.get_by_role("link", name=str(taak["naam"]), exact=True).click()
    return "/"


def _direct_link(page: Page, zac_url: str, _zaak: JsonObject, taak: JsonObject) -> str:
    page.goto(f"{zac_url}/taken/{taak['id']}")
    return "/"


def _open_taak_in(row: Locator) -> None:
    row.get_by_role("link", name="Taak bekijken").click()


# How the admin opens the taak; each returns the path ZAC shows after completing it.
type Opener = Callable[[Page, str, JsonObject, JsonObject], str]
ORIGINS: dict[str, Opener] = {
    "zaak": _from_zaak,
    "dashboard": _from_dashboard,
    "takenwerkvoorraad": _from_werkvoorraad,
    "zoeken": _from_search,
    "directe link": _direct_link,
}
# The origins that are lists of open taken.
LISTS = frozenset(("dashboard", "takenwerkvoorraad"))


def _complete(page: Page) -> None:
    """Complete the open taak Hardcoded on its page; its form has only Submit."""
    expect(page.get_by_role("heading", name=HARDCODED, level=1)).to_be_visible()
    page.get_by_role("form", name="Confirm").get_by_role("button", name="Submit").click()


@pytest.mark.parametrize("origin", ORIGINS)
@pytest.mark.scenario("""
    Given an open taak assigned to the test admin, on a BPMN zaak
    And the Aan mij toegewezen taken card on the admin's dashboard
    When the admin opens the taak from the zaak, the dashboard, the takenwerkvoorraad, the search results or a direct link
    And completes it
    Then ZAC shows the zaak, the dashboard or the takenwerkvoorraad they came from
    And after the search results or a direct link, the dashboard
    And the taak is afgerond, and gone from the list ZAC returned to
""")
def test_completing_a_taak_returns_to_where_it_was_opened(  # fixtures
    page: Page,
    podiumd_env: Environment,
    zac: requests.Session,
    urls: dict[str, str],
    bpmn_zaak: JsonObject,
    admin_taak: JsonObject,
    registry: ResourceRegistry,
    origin: str,
) -> None:
    """TakenService.leaveTaak goes to the previous breadcrumb, or to the dashboard when there is none."""
    zac_url = urls["zac"]
    add_dashboard_card(zac, zac_url, registry, "MIJN_TAKEN")
    admin_login(page, podiumd_env)
    landing = ORIGINS[origin](page, zac_url, bpmn_zaak, admin_taak)
    _complete(page)
    expect(page).to_have_url(re.compile(f"{re.escape(landing)}$"))
    _wait_afgerond(zac, zac_url, admin_taak)
    if origin in LISTS:
        expect(page.locator(f"a[href='/taken/{admin_taak['id']}']")).to_have_count(0)


# Starting Aanvullende informatie mails (zac_taken.MAIL_TASKS).
@pytest.mark.requires("cluster", "mailpit")
@pytest.mark.parametrize("origin", ORIGINS)
@pytest.mark.scenario("""
    Given an open taak Aanvullende informatie assigned to the test admin
    And the Aan mij toegewezen taken card on the admin's dashboard
    When the admin opens the taak from the zaak, the dashboard, the takenwerkvoorraad, the search results or a direct link
    And answers it with a toelichting and chooses Opslaan
    Then ZAC shows the zaak, the dashboard or the takenwerkvoorraad they came from
    And after the search results or a direct link, the dashboard
    And the taak stays open with the toelichting
""")
def test_saving_a_taak_returns_to_where_it_was_opened(  # fixtures
    page: Page,
    podiumd_env: Environment,
    zac: requests.Session,
    urls: dict[str, str],
    zac_taken_zaak: Callable[[], JsonObject],
    start_taak: Callable[..., JsonObject],
    registry: ResourceRegistry,
    origin: str,
) -> None:
    """TakenService.updateTaakdata leaves the taak as complete() does."""
    skip_older_than(podiumd_env, "zac", RETURNS_AFTER_SAVING, "no return to where a taak was opened after saving")
    zac_url, toelichting, zaak = urls["zac"], registry.tagged("toelichting"), zac_taken_zaak()
    taak = start_taak(zaak)
    add_dashboard_card(zac, zac_url, registry, "MIJN_TAKEN")
    admin_login(page, podiumd_env)
    landing = ORIGINS[origin](page, zac_url, zaak, taak)
    expect(page.get_by_role("heading", name=AANVULLENDE_INFORMATIE, level=1)).to_be_visible()
    page.get_by_role("radio", name="Niet geleverd").check()
    page.get_by_role("textbox", name="Toelichting").fill(toelichting)
    page.get_by_role("button", name="Opslaan", exact=True).click()
    expect(page).to_have_url(re.compile(f"{re.escape(landing)}$"))
    saved = read_taak(zac, zac_url, str(taak["id"]))
    assert saved.get("status") != AFGEROND, saved
    assert toelichting in str(saved.get("taakdata")), saved


def _wait_afgerond(zac: requests.Session, zac_url: str, taak: JsonObject) -> None:
    wait_until(
        lambda: read_taak(zac, zac_url, str(taak["id"])).get("status") == AFGEROND,
        timeout=NOTIFICATION_TIMEOUT,
        description=f"taak {taak['id']} afgerond",
    )


@pytest.mark.requires("mailpit", "opennotificaties")
# The test admin's signalering settings are shared with the tests of this group.
@pytest.mark.xdist_group("zac-signaleringen")
@pytest.mark.scenario("""
    Given an open taak on a BPMN zaak, and the test admin wants a mail for taken put on their name
    When the coordinator assigns the taak to the admin
    And the admin opens the taak from the link in that mail and completes it
    Then ZAC stays on the completed taak
""")
def test_completing_a_taak_opened_from_its_mail_stays_on_the_taak(  # fixtures
    page: Page,
    podiumd_env: Environment,
    zac: requests.Session,
    zac_as: Callable[[str], requests.Session],
    urls: dict[str, str],
    admin_taak: JsonObject,
    zac_group: str,
    signaleringen: Callable[..., None],
    mailpit: ApiClient,
    registry: ResourceRegistry,
) -> None:
    """A mail's taak link carries bron=email, and TakenService.leaveTaak does not navigate for it."""
    zac_url, taak_path = urls["zac"], f"/taken/{admin_taak['id']}"
    signaleringen(mail=True, TAAK_OP_NAAM=False)
    verdeeld = verdelen_taken(zac_as("coordinator"), zac_url, [admin_taak], zac_group, ADMIN.username)
    expect_status(verdeeld, HTTPStatus.NO_CONTENT)
    mail = signalering_mail(mailpit, registry, ADMIN.username, taak_path, timeout=LIST_TIMEOUT)
    admin_login(page, podiumd_env)
    page.goto(mail_link(str(mail["HTML"]), taak_path))
    _complete(page)
    _wait_afgerond(zac, zac_url, admin_taak)
    expect(page).to_have_url(re.compile(f"{re.escape(taak_path)}\\?bron=email$"))
    expect(page.get_by_role("heading", name=HARDCODED, level=1)).to_be_visible()


@pytest.mark.xfail(
    raises=DefectSymptomError,
    reason="[zac-69] ZAC 5.13.0 returns to Inbox documenten after a delete but lists the deleted document until a"
    " reload: the delete does not refresh the cached list; not yet reported upstream",
)
@pytest.mark.scenario("""
    Given a document on no zaak in ZAC's Inbox documenten
    When the test admin opens it from the Inbox documenten and deletes it
    Then ZAC shows the Inbox documenten again, not the Ontkoppelde documenten
    And the inbox no longer lists the document
""")
def test_deleting_a_document_from_the_inbox_returns_to_the_inbox(  # fixtures
    page: Page,
    podiumd_env: Environment,
    zac: requests.Session,
    urls: dict[str, str],
    openzaak: ApiClient,
    bpmn_zaaktype: JsonObject,
    registry: ResourceRegistry,
) -> None:
    """InformatieObjectViewComponent goes to the previous breadcrumb after a delete."""
    skip_older_than(podiumd_env, "zac", RETURNS_TO_ORIGIN, "no return to where a document was opened")
    zac_url = urls["zac"]
    document = make_document(openzaak, registry, zaaktype_parts(openzaak, bpmn_zaaktype).informatieobjecttype)
    wait_until(
        lambda: inbox_document(zac, zac_url, document),
        timeout=NOTIFICATION_TIMEOUT,
        description=f"{document['url']} in ZAC's Inbox documenten",
    )
    admin_login(page, podiumd_env)
    page.goto(f"{zac_url}/documenten/inbox")
    row = page.get_by_role("row").filter(has_text=str(document["identificatie"]))
    _delete_on_the_document_screen(page, row, document)
    expect(page).to_have_url(re.compile(r"/documenten/inbox$"))
    expect(page.get_by_role("heading", name="Inbox documenten", level=1)).to_be_visible()
    with symptom():
        expect(row).to_have_count(0)


def _delete_on_the_document_screen(page: Page, row: Locator, document: JsonObject) -> None:
    """Open the document from its inbox row and delete it on its own page."""
    row.get_by_role("link", name="Document bekijken").click()
    expect(page.get_by_role("heading", name=str(document["identificatie"]), level=1)).to_be_visible()
    page.get_by_role("navigation").get_by_role("button", name="Verwijderen").click()
    page.get_by_role("dialog").get_by_role("button", name="Ja", exact=True).click()
