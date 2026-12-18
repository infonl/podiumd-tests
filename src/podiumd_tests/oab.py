"""Open Archiefbeheer: a local login per role (API, UI), its zaken cache, its ArchiveConfig and list destruction."""

from __future__ import annotations

import io
import secrets
import zipfile

from concurrent.futures import ThreadPoolExecutor
from datetime import date
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from playwright.sync_api import expect

from podiumd_tests.bootstrap.names import PREFIX
from podiumd_tests.bootstrap.names import TEST_CATALOGUS_RSIN
from podiumd_tests.bootstrap.steps import django_secret_key
from podiumd_tests.django_snippets import run_snippet
from podiumd_tests.django_snippets import set_solo_fields
from podiumd_tests.json_data import entries
from podiumd_tests.json_data import section
from podiumd_tests.responses import expect_status
from podiumd_tests.seed.openzaak import ZAKEN
from podiumd_tests.seed.openzaak import delete_zaak
from podiumd_tests.seed.openzaak import zaak_maker
from podiumd_tests.seed.tagged_types import TaggedTypes
from podiumd_tests.wait import wait_until
from podiumd_tests.workloads import component_versions
from podiumd_tests.workloads import expect_defect

if TYPE_CHECKING:
    from collections.abc import Callable

    import requests

    from playwright.sync_api import Page

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.openzaak import ZaaktypeParts
    from podiumd_tests.seed.registry import ResourceRegistry

    # A logged-in session per role (login).
    Sessions = Callable[[str], requests.Session]

API = "/api/v1"
# Open Archiefbeheer from 2.1 runs on Django 5.2, whose admin logout accepts only POST.
ADMIN_LOGOUT_POST_ONLY = (2, 1)
# Open Archiefbeheer from 2.2 logs out with a form (open-archiefbeheer-7, #1147).
LOGOUT_FORM = (2, 2)
# Open Archiefbeheer from 2.2 writes its audit log through a buffered handler (open-archiefbeheer-15).
AUDIT_LOG_BUFFERED = (2, 2)
# Open Archiefbeheer from 2.2 queues the review response task on commit (open-archiefbeheer-1, PR #1135).
REVIEW_QUEUED_ON_COMMIT = (2, 2)
# Open Archiefbeheer from 2.2 deletes the documents of a destroyed zaak (open-archiefbeheer-8, #1124).
DOCUMENTS_DESTROYED = (2, 2)
# Zaken per Django shell: caching GETs each zaak from Open Zaak within run_snippet's timeout.
CACHE_CHUNK = 200
# Zaken created at a time.
PARALLEL = 8
# The global configs that set_config changes, by model name.
CONFIG_MODELS = {
    "ArchiveConfig": "openarchiefbeheer.config.models.ArchiveConfig",
    "EmailConfig": "openarchiefbeheer.emails.models.EmailConfig",
}


def _credentials(env: Environment, role: str) -> dict[str, str]:
    return {
        "username": f"{PREFIX}-{role}",
        "password": env.credentials.get(django_secret_key("openarchiefbeheer", role)),
    }


def ui_login(page: Page, env: Environment, role: str) -> None:
    """Log the role's test user in through OAB's own login page; the page ends on the vernietigingslijsten."""
    credentials = _credentials(env, role)
    page.goto(f"{env.profile.urls['openarchiefbeheer']}/login")
    # The SPA renders the form after its own requests; filling it earlier loses the input.
    expect(page.get_by_role("button", name="Inloggen")).to_be_enabled()
    # The button is enabled before whoami sets csrftoken; a login without it gets 403 session_expired.
    # Read from the context: OAB's CSP refuses the eval of page.wait_for_function.
    wait_until(
        lambda: any(cookie.get("name") == "csrftoken" for cookie in page.context.cookies()) or None,
        timeout=10,
        interval=0.2,
        description="Open Archiefbeheer sets the csrftoken cookie",
    )
    page.get_by_label("Gebruikersnaam").fill(credentials["username"])
    page.get_by_label("Wachtwoord").fill(credentials["password"])
    page.get_by_role("button", name="Inloggen").click()
    page.wait_for_url("**/destruction-lists")


def login(env: Environment, role: str) -> requests.Session:
    """Return a session of the role's test user (bootstrap OAB_ROLES); its CSRF token rides along on every request."""
    url = env.profile.urls["openarchiefbeheer"]
    http = env.session()
    # whoami sets the csrftoken cookie that the login and every later write must echo.
    http.get(f"{url}{API}/whoami/")
    http.headers.update({"X-CSRFToken": http.cookies.get("csrftoken") or "", "Referer": f"{url}/login"})
    expect_status(
        http.post(f"{url}{API}/auth/login/", json=_credentials(env, role)), HTTPStatus.OK, HTTPStatus.NO_CONTENT
    )
    # The login rotates the token.
    http.headers["X-CSRFToken"] = http.cookies.get("csrftoken") or ""
    return http


def cache_zaken(env: Environment, urls: list[str], *, cached: bool) -> None:
    """Put zaken in OAB's zaken cache, or take them out with every destruction list holding one."""
    for start in range(0, len(urls), CACHE_CHUNK):
        chunk = urls[start : start + CACHE_CHUNK]
        params: dict[str, object] = {"action": "cache" if cached else "uncache", "urls": chunk}
        run_snippet(env.kube, env.deployment_for("openarchiefbeheer"), "oab_zaken", params)


def cache_for_test(env: Environment, registry: ResourceRegistry, urls: list[str]) -> None:
    """Put the test's zaken in OAB's zaken cache; cleanup takes them out with the lists that hold one."""
    registry.add(f"OAB cache of {len(urls)} zaken", lambda: cache_zaken(env, urls, cached=False))
    cache_zaken(env, urls, cached=True)


def due_date(days: int = -1) -> str:
    """Return the date days from today in Open Zaak's local date; yesterday is an archiefactiedatum that is due."""
    return (date.today() + timedelta(days=days)).isoformat()  # noqa: DTZ011  # Open Zaak's local date


def waiting_period_days(env: Environment) -> int:
    """Return OAB's WAITING_PERIOD in days (setting oab_waiting_period_days)."""
    return int(env.profile.settings.get("oab_waiting_period_days", "7"))


def due_zaken(
    env: Environment, openzaak: ApiClient, parts: ZaaktypeParts, registry: ResourceRegistry, count: int
) -> list[JsonObject]:
    """Create open zaken of the test zaaktype that are due for destruction, in OAB's zaken cache.

    Without a resultaat: Open Zaak 1.29.3 answers 500 to the DELETE of a zaak with one (open-archiefbeheer-4).
    OAB 2.0.0 then needs the zaak's own selectielijstklasse: it fails the item with KeyError 'resultaat' without one.
    """
    fields = {
        "archiefnominatie": "vernietigen",
        "archiefactiedatum": due_date(),
        "selectielijstklasse": openzaak.get(parts.resultaattypen[0])["selectielijstklasse"],
    }
    make = zaak_maker(env, registry.run_tag, registry, parts.zaaktype, **fields)
    with ThreadPoolExecutor(max_workers=PARALLEL) as pool:
        futures = [pool.submit(make) for _ in range(count)]
    zaken = [future.result() for future in futures]
    cache_for_test(env, registry, [str(zaak["url"]) for zaak in zaken])
    return zaken


def forget_zaken(env: Environment, urls: list[str]) -> None:
    """Delete zaken from OAB's zaken cache only, as a zaak deleted in Open Zaak leaves OAB after its sync."""
    run_snippet(env.kube, env.deployment_for("openarchiefbeheer"), "oab_zaken", {"action": "forget", "urls": urls})


def set_config(env: Environment, model: str, fields: dict[str, object]) -> dict[str, object]:
    """Set fields of OAB's global ArchiveConfig or EmailConfig; the old values of those it changed, to set back.

    ArchiveConfig: the destruction report goes to a zaak of zaaktype; zaaktypes in zaaktypes_short_process skip the
    archivist. EmailConfig: OAB sends no mail whose subject or a body is empty.
    """
    return set_solo_fields(env.kube, env.deployment_for("openarchiefbeheer"), CONFIG_MODELS[model], fields)


def destroy_now(env: Environment, lijst: str) -> None:
    """Start the destruction of a queued list now instead of on its planned date."""
    run_snippet(env.kube, env.deployment_for("openarchiefbeheer"), "oab_destroy_now", {"uuid": lijst})


def is_review_queued_after_commit(env: Environment) -> bool:
    """Whether OAB queues process_review_response only after the review response is committed."""
    return bool(
        run_snippet(env.kube, env.deployment_for("openarchiefbeheer"), "oab_review_response", {"action": "on_commit"})
    )


def process_review_response(env: Environment, lijst: str) -> bool:  # noqa: FNE005  # runs the OAB task
    """Process the list's latest review response now; False when the list no longer waits for it."""
    params: dict[str, object] = {"action": "process", "uuid": lijst}
    return bool(run_snippet(env.kube, env.deployment_for("openarchiefbeheer"), "oab_review_response", params))


def expect_review_queue_race(request: pytest.FixtureRequest, env: Environment) -> None:
    """Mark the test a strict xfail when the deployed Open Archiefbeheer is older than 2.2."""
    expect_defect(
        request,
        env,
        "openarchiefbeheer",
        lambda version: version < REVIEW_QUEUED_ON_COMMIT,
        reason="[open-archiefbeheer-1] Open Archiefbeheer before 2.2.0 queues process_review_response inside the"
        " request's transaction (.delay without on_commit); a quick worker finds no ReviewResponse (DoesNotExist) and"
        " the list stays changes_requested; open-archiefbeheer#1103, fixed in 2.2.0",
    )


def expect_documents_kept(request: pytest.FixtureRequest, env: Environment) -> None:
    """Mark the test a strict xfail when the deployed Open Archiefbeheer is older than 2.2."""
    expect_defect(
        request,
        env,
        "openarchiefbeheer",
        lambda version: version < DOCUMENTS_DESTROYED,
        reason="[open-archiefbeheer-8] Open Archiefbeheer before 2.2.0 keeps the documents of a destroyed zaak"
        " (resource_type enkelvoudiginformatieobject vs enkelvoudiginformatieobjecten); fixed in 2.2.0"
        " (open-archiefbeheer#1124)",
    )


def expect_admin_logout_bug(request: pytest.FixtureRequest, env: Environment) -> None:
    """Mark the test a strict xfail when the deployed Open Archiefbeheer is 2.1.x."""
    expect_defect(
        request,
        env,
        "openarchiefbeheer",
        lambda version: ADMIN_LOGOUT_POST_ONLY <= version < LOGOUT_FORM,
        reason="[open-archiefbeheer-7] Open Archiefbeheer 2.1.2: the admin's 'Log out' link sends a GET,"
        " which Django 5.2's logout answers with 405; fixed in 2.2.0 (open-archiefbeheer#1147)",
    )


def expect_audit_log_lag(request: pytest.FixtureRequest, env: Environment) -> None:
    """Mark the test a non-strict xfail when the deployed Open Archiefbeheer is 2.2 or newer."""
    # Failed 2026-12-02 on minikube in 15 of 16 first destructions and 2 of 2 reassignments.
    expect_defect(
        request,
        env,
        "openarchiefbeheer",
        lambda version: version >= AUDIT_LOG_BUFFERED,
        reason="[open-archiefbeheer-15] Open Archiefbeheer 2.2.0 stores an audit log entry only with the 5th of its"
        " uwsgi process (timeline_logger buffer_size 5): the report crashes on the missing 'deletion triggered' entry"
        " and /logs lacks the newest change; not yet reported upstream",
        strict=False,
    )


def user_pk(oab: Sessions, api: str, role: str, user: str | None = None) -> int:
    """Return the pk of a test user (default: the role's own) that OAB lists for the assignee role."""
    filter_role = {"reviewer": "main_reviewer", "coreviewer": "co_reviewer"}.get(role, role)
    users = expect_status(oab("recordmanager").get(f"{api}/users/", params={"role": filter_role}), HTTPStatus.OK)
    suffix = f"-{user or role}"
    found = (item for item in entries(users.json()) if str(item["username"]).endswith(suffix))
    return int(str(next(found)["pk"]))


def assign_coreviewer(oab: Sessions, api: str, lijst: str, role: str = "recordmanager") -> None:
    """Add the test co-reviewer to the list as the role's test user."""
    add = {"comment": "podiumd-tests", "add": [{"user": user_pk(oab, api, "coreviewer")}]}
    put = oab(role).put(f"{api}/destruction-lists/{lijst}/co-reviewers/", json=add)
    expect_status(put, HTTPStatus.OK, HTTPStatus.CREATED, HTTPStatus.NO_CONTENT)


def list_detail(oab: Sessions, api: str, lijst: str) -> JsonObject:
    """Return the list as the record manager sees it."""
    return expect_status(oab("recordmanager").get(f"{api}/destruction-lists/{lijst}/"), HTTPStatus.OK).json()


def list_status(oab: Sessions, api: str, lijst: str) -> str:
    """Return the list's status, as the record manager sees it."""
    return str(list_detail(oab, api, lijst)["status"])


def mark_ready(oab: Sessions, api: str, lijst: str) -> None:
    """Offer the list for review as the record manager."""
    expect_status(
        oab("recordmanager").post(f"{api}/destruction-lists/{lijst}/mark_ready_review/", json={}),
        HTTPStatus.CREATED,
        HTTPStatus.OK,
    )


# Lists of the tests: a list protects the users assigned to it, so unbootstrap needs them gone.
DESTRUCTION_LISTS = TaggedTypes("vernietigingslijst", "openarchiefbeheer", "oab_destruction_lists")


def new_list(  # noqa: PLR0913  # the list's zaken, where it goes and its cleanup
    env: Environment,
    oab: Sessions,
    api: str,
    zaak: JsonObject | list[JsonObject],
    registry: ResourceRegistry,
    *,
    ready: bool = True,
) -> str:
    """Create a vernietigingslijst of the zaken for the test reviewer, by default ready to review; its uuid."""
    zaken = zaak if isinstance(zaak, list) else [zaak]
    name = registry.tagged(f"vernietigingslijst-{secrets.token_hex(3)}")
    body = {
        # OAB requires unique names, and the run tag is shared by all workers.
        "name": name,
        "comment": "podiumd-tests",
        "containsSensitiveInfo": False,
        "add": [{"zaak": item["url"]} for item in zaken],
        "reviewer": {"user": user_pk(oab, api, "reviewer")},
    }
    created = expect_status(
        oab("recordmanager").post(f"{api}/destruction-lists/", json=body), HTTPStatus.CREATED
    ).json()
    lijst = str(created["uuid"])
    DESTRUCTION_LISTS.forget(env, registry, name)
    if ready:
        mark_ready(oab, api, lijst)
    return lijst


# A review response takes a resultaattype with a new selectielijstklasse from this version on (changelog #1118).
RESULTAATTYPE_FROM = (2, 2, 0)


def skip_without_resultaattype(env: Environment) -> None:
    """Skip the test where the deployed Open Archiefbeheer takes no resultaattype in a review response."""
    version = component_versions(env, ["openarchiefbeheer"]).get("openarchiefbeheer", RESULTAATTYPE_FROM)
    if version < RESULTAATTYPE_FROM:
        pytest.skip("Open Archiefbeheer before 2.2.0 takes no resultaattype with a new selectielijstklasse (#1118)")


def other_selectielijstklasse(session: requests.Session, api: str, zaak: str, current: str) -> str:
    """Return a selectielijstklasse other than current, with a bewaartermijn, that OAB offers for the zaak."""
    choices = expect_status(
        session.get(f"{api}/_selectielijstklasse-choices/", params={"zaak": zaak}), HTTPStatus.OK
    ).json()
    # A choice without bewaartermijn has waardering blijvend_bewaren, which takes no archiefactiedatum.
    found = [
        str(choice["value"])
        for choice in entries(choices)
        if section(choice, "extraData").get("bewaartermijn") and choice["value"] != current
    ]
    if not found:
        msg = f"OAB offers no selectielijstklasse with a bewaartermijn other than {current} for zaak {zaak}"
        raise AssertionError(msg)
    return found[0]


def make_final(oab: Sessions, api: str, lijst: str) -> requests.Response:
    """Hand the list to the test archivist as the record manager; OAB's answer."""
    final = {"user": user_pk(oab, api, "archivist"), "comment": "podiumd-tests"}
    return oab("recordmanager").post(f"{api}/destruction-lists/{lijst}/make_final/", json=final)


def review(oab: Sessions, api: str, role: str, lijst: str, **fields: object) -> JsonObject:
    """Review the list as the role's test user; the review."""
    body = {"destructionList": lijst, "listFeedback": "podiumd-tests", **fields}
    return expect_status(oab(role).post(f"{api}/destruction-list-reviews/", json=body), HTTPStatus.CREATED).json()


def ready_to_delete(
    env: Environment, oab: Sessions, api: str, zaak: JsonObject | list[JsonObject], registry: ResourceRegistry
) -> str:
    """Create a list of the zaken that the reviewer and the archivist accepted; its uuid."""
    lijst = new_list(env, oab, api, zaak, registry)
    review(oab, api, "reviewer", lijst, decision="accepted")
    expect_status(make_final(oab, api, lijst), HTTPStatus.CREATED, HTTPStatus.OK)
    review(oab, api, "archivist", lijst, decision="accepted")
    return lijst


def queue(oab: Sessions, api: str, lijst: str) -> JsonObject:
    """Start the destruction as the record manager; the list afterwards."""
    expect_status(
        oab("recordmanager").post(f"{api}/destruction-lists/{lijst}/queue_destruction/", json={}),
        HTTPStatus.OK,
        HTTPStatus.NO_CONTENT,
    )
    return list_detail(oab, api, lijst)


def run_destruction(env: Environment, oab: Sessions, api: str, lijst: str, timeout: float = 120) -> str:
    """Queue the list and destroy it now; its processingStatus once OAB has finished (succeeded, failed)."""
    queue(oab, api, lijst)
    destroy_now(env, lijst)
    return processed_status(oab, api, lijst, timeout)


def processed_status(oab: Sessions, api: str, lijst: str, timeout: float) -> str:
    """Wait until OAB has finished processing the list; its processingStatus (succeeded, failed)."""

    def processed() -> str | None:
        found = list_detail(oab, api, lijst)
        return None if found["processingStatus"] in {"new", "queued", "processing"} else str(found["processingStatus"])

    return wait_until(processed, timeout=timeout, description=f"destruction of list {lijst}")


def report_config(parts: ZaaktypeParts) -> dict[str, object]:
    """ArchiveConfig fields that file the destruction report as a zaak of the test zaaktype."""
    return {
        "bronorganisatie": TEST_CATALOGUS_RSIN,
        "zaaktype": parts.zaaktype,
        "statustype": str(parts.statustypen[-1]["url"]),
        "resultaattype": parts.resultaattypen[0],
        "informatieobjecttype": parts.informatieobjecttype,
    }


def report_zaken(openzaak: ApiClient, parts: ZaaktypeParts, naam: str) -> list[JsonObject]:
    """Return the zaken of the test zaaktype that hold the destruction report of the list named naam."""
    return [
        zaak
        for zaak in openzaak.list(f"{ZAKEN}/zaken", {"zaaktype": parts.zaaktype})
        if naam in str(zaak.get("toelichting") or "")
    ]


def destroy(  # noqa: PLR0913  # the list, OAB, and Open Zaak that gets its report
    env: Environment,
    oab: Sessions,
    api: str,
    lijst: str,
    *,
    openzaak: ApiClient,
    parts: ZaaktypeParts,
    registry: ResourceRegistry,
    timeout: float = 120,
    retry: bool = False,
) -> str:
    """Destroy the list now (retry: a failed list again); once it is deleted, the text of its report.

    The report goes to a zaak of the test zaaktype (ArchiveConfig fields of report_config).
    """
    naam = str(list_detail(oab, api, lijst)["name"])

    def delete_report() -> None:
        for rapport in report_zaken(openzaak, parts, naam):
            delete_zaak(openzaak, str(rapport["url"]), with_documents=True)

    registry.add(f"destruction report of {naam}", delete_report)
    if retry:  # OAB processes a failed list at once when it is queued again
        queue(oab, api, lijst)
        processed = processed_status(oab, api, lijst, timeout)
    else:
        processed = run_destruction(env, oab, api, lijst, timeout)
    status = list_status(oab, api, lijst)
    if (processed, status) != ("succeeded", "deleted"):
        msg = f"destruction of list {lijst} ended {processed} with status {status}, not succeeded and deleted"
        raise AssertionError(msg)
    report = oab("recordmanager").get(f"{api}/destruction-lists/{lijst}/download_report/")
    # An xlsx: its cell texts are in the shared strings.
    with zipfile.ZipFile(io.BytesIO(expect_status(report, HTTPStatus.OK).content)) as workbook:
        return workbook.read("xl/sharedStrings.xml").decode()
