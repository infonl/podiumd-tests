"""Open Archiefbeheer: roles, and a vernietigingslijst of the test's own zaak through its reviews.

Ported from TA interaction 142 and 168, regression 143, 166 and 169. Lists never
select all zaken: each holds only the test's own closed zaak, which the test puts in OAB's
cache. The destruction tests are in test_vernietiging.py.
"""

from __future__ import annotations

import secrets
import warnings

from contextlib import suppress
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from playwright.sync_api import expect

from podiumd_tests import celery_broker
from podiumd_tests.bootstrap.names import PREFIX
from podiumd_tests.bootstrap.steps import OAB_ROLES
from podiumd_tests.defects import DefectSymptomError
from podiumd_tests.defects import symptom
from podiumd_tests.json_data import entries
from podiumd_tests.json_data import section
from podiumd_tests.oab import assign_coreviewer
from podiumd_tests.oab import expect_review_queue_race
from podiumd_tests.oab import forget_zaken
from podiumd_tests.oab import is_review_queued_after_commit
from podiumd_tests.oab import list_detail
from podiumd_tests.oab import list_status
from podiumd_tests.oab import make_final
from podiumd_tests.oab import mark_ready
from podiumd_tests.oab import new_list
from podiumd_tests.oab import other_selectielijstklasse
from podiumd_tests.oab import process_review_response
from podiumd_tests.oab import review
from podiumd_tests.oab import skip_without_resultaattype
from podiumd_tests.oab import ui_login
from podiumd_tests.oab import user_pk
from podiumd_tests.responses import REFUSED
from podiumd_tests.responses import expect_status
from podiumd_tests.seed.openzaak import after_period
from podiumd_tests.seed.openzaak import audittrail
from podiumd_tests.seed.openzaak import delete_zaak
from podiumd_tests.sources import regressietestscript
from podiumd_tests.wait import WaitTimeoutError
from podiumd_tests.wait import wait_until
from podiumd_tests.workloads import is_older_than

if TYPE_CHECKING:
    from collections.abc import Callable

    import requests

    from playwright.sync_api import Page

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.openzaak import ZaaktypeParts
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [
    pytest.mark.component,
    pytest.mark.cluster,
    pytest.mark.requires("openarchiefbeheer", "openzaak", "cluster"),
]

INT_142 = pytest.mark.source(
    "TA interaction/142-oab-vernietigingslijst.spec.ts",
    "OAB's vernietigingslijst flow: the API enforces auth, a list is made and a reviewer accepts it.",
)
INT_168 = pytest.mark.source(
    "TA interaction/168-oab-archivist-flow.spec.ts",
    "OAB's archivist review: the archivist accepts the list or rejects it back to the record manager.",
)
REG_143 = pytest.mark.source(
    "TA regression/143-oab-vernietigingsflow.spec.ts",
    "OAB's full vernietigingslijst flow of draaiboek cases ABC-001 to ABC-012.",
)
REG_166 = pytest.mark.source(
    "TA regression/166-oab-medebeoordelaar.spec.ts",
    "OAB's co-reviewer: opens the list, cannot change it, and gives feedback that reaches the reviewer.",
)
REG_169 = pytest.mark.source(
    "TA regression/169-oab-process-review-flow.spec.ts",
    "OAB's record manager handles a reviewer's rejection: agrees with all, some or none of the proposals.",
)
UPSTREAM_E2E = "upstream maykinmedia/open-archiefbeheer backend/src/openarchiefbeheer/destruction/tests/e2e"
MANUAL = "upstream maykinmedia/open-archiefbeheer backend/docs/manual"
# The Open Archiefbeheer release that refuses a zaak without archiefactiedatum on a list (CHANGELOG 2.1.0 #1032).
REFUSES_UNDATED = (2, 1, 0)


# What each role may do (whoami role flags).
PERMISSIONS = {
    "recordmanager": {"canStartDestruction": True, "canReviewDestruction": False},
    "reviewer": {"canStartDestruction": False, "canReviewDestruction": True},
    "coreviewer": {"canStartDestruction": False, "canCoReviewDestruction": True},
    "archivist": {"canStartDestruction": False, "canReviewFinalList": True},
    "beheerder": {"canConfigureApplication": True},
}


REVIEWER_RENAMES = pytest.mark.xfail(
    strict=True,
    reason="[open-archiefbeheer-2] Open Archiefbeheer: the reviewer, while the list is assigned to it, can rename (PATCH) the list;"
    " the draaiboek leaves changes to the record manager; not yet reported",
)


def rows(response: requests.Response) -> list[JsonObject]:
    """The objects of an OAB list answer (200), paginated or not."""
    body = expect_status(response, HTTPStatus.OK).json()
    return entries(body.get("results") if isinstance(body, dict) else body)


def zaken_on(oab: Callable[[str], requests.Session], api: str, lijst: str) -> list[object]:
    """The URLs of the zaken on the list; a zaak taken off keeps its item, with status removed."""
    params = {"item-destruction_list": lijst, "item-status": "suggested"}
    items = oab("recordmanager").get(f"{api}/destruction-list-items/", params=params)
    return [section(i, "zaak").get("url") for i in rows(items)]


def reject(oab: Callable[[str], requests.Session], api: str, role: str, lijst: str, zaken: list[JsonObject]) -> int:
    """The role's test user rejects the list, proposing to keep these zaken; the review's pk."""
    proposals = [{"zaakUrl": z["url"], "feedback": "bewaren"} for z in zaken]
    return int(str(review(oab, api, role, lijst, decision="rejected", zakenReviews=proposals)["pk"]))


# The record manager's answers to a proposal: decline it, or take it over (OAB then changes the zaak).
KEEP: dict[str, object] = {"actionItem": "keep"}
TAKE_OVER: dict[str, object] = {
    "actionItem": "remove",
    "actionZaakType": "bewaartermijn",
    "actionZaak": {"archiefactiedatum": (datetime.now(UTC) + timedelta(days=3650)).date().isoformat()},
}


def post_response(
    oab: Callable[[str], requests.Session], api: str, review_pk: int, actions: dict[str, dict[str, object]]
) -> JsonObject:
    """The record manager answers the review's items (zaak URL -> KEEP or TAKE_OVER); the created review response."""
    items = rows(oab("recordmanager").get(f"{api}/review-items/", params={"item-review-review": str(review_pk)}))
    zaak_of = {item["pk"]: section(section(item, "destructionListItem"), "zaak").get("url") for item in items}
    responses = [{"reviewItem": pk, **actions[str(url)]} for pk, url in zaak_of.items()]
    body = {"review": review_pk, "comment": "podiumd-tests", "itemsResponses": responses}
    return expect_status(oab("recordmanager").post(f"{api}/review-responses/", json=body), HTTPStatus.CREATED).json()


def respond(
    oab: Callable[[str], requests.Session],
    api: str,
    env: Environment,
    lijst: str,
    review_pk: int,
    actions: dict[str, dict[str, object]],
    wanted: str,
) -> None:
    """The record manager answers the review; the list then gets status wanted.

    OAB processes the response in a background task. When the worker dropped it ([open-archiefbeheer-1]), the test
    processes it and warns, so the flow is still checked.
    """
    post_response(oab, api, review_pk, actions)
    try:
        wait_until(lambda: list_status(oab, api, lijst) == wanted, timeout=60, description=f"list {lijst} {wanted}")
    except WaitTimeoutError:
        if not process_review_response(env, lijst):
            raise
        warnings.warn(
            f"[open-archiefbeheer-1] list {lijst}: the test processed the dropped review response", stacklevel=2
        )
        assert list_status(oab, api, lijst) == wanted


@INT_142
@pytest.mark.scenario("""
    When a visitor without a session asks Open Archiefbeheer for the vernietigingslijsten
    Then Open Archiefbeheer refuses the request
""")
def test_anonymous_lists_are_refused(http: requests.Session, api: str) -> None:
    """Without a session the vernietigingslijsten are refused (TA int-142)."""
    expect_status(http.get(f"{api}/destruction-lists/"), *REFUSED)


@pytest.mark.parametrize("role", sorted(OAB_ROLES))
@INT_142
@REG_143
@REG_166
@pytest.mark.scenario("""
    Given a test user with one Open Archiefbeheer role
    When the user asks Open Archiefbeheer for their own account
    Then Open Archiefbeheer gives the user exactly the permissions of that role
""")
def test_role_permissions(oab: Callable[[str], requests.Session], api: str, role: str) -> None:
    """Each role's test user has exactly its role's permissions (TA int-142, reg-143 ABC-006/012, reg-166 ABC-036/037)."""
    me = expect_status(oab(role).get(f"{api}/whoami/"), HTTPStatus.OK).json()
    assert {k: section(me, "role").get(k) for k in PERMISSIONS[role]} == PERMISSIONS[role]


@pytest.mark.core
@pytest.mark.tc("ABC-008", "ABC-018", "ABC-023")
@INT_142
@REG_143
@INT_168
@pytest.mark.scenario("""
    Given the record manager made a vernietigingslijst of one closed zaak
    Then the list holds only that zaak
    When the reviewer accepts the list
    Then the list is internally reviewed
    When the record manager hands it to the archivist and the archivist accepts it
    Then the list is ready to delete
""")
def test_list_goes_through_both_reviews(
    podiumd_env, oab: Callable[[str], requests.Session], api: str, zaak: JsonObject, registry: ResourceRegistry
) -> None:
    """Reviewer and archivist accept the list of the test's zaak, which then waits for destruction (TA 142, 143, 168)."""
    lijst = new_list(podiumd_env, oab, api, zaak, registry)
    assert zaken_on(oab, api, lijst) == [zaak["url"]]
    review(oab, api, "reviewer", lijst, decision="accepted")
    assert list_status(oab, api, lijst) == "internally_reviewed"
    expect_status(make_final(oab, api, lijst), HTTPStatus.CREATED, HTTPStatus.OK)
    assert list_status(oab, api, lijst) == "ready_for_archivist"
    review(oab, api, "archivist", lijst, decision="accepted")
    assert list_status(oab, api, lijst) == "ready_to_delete"


@pytest.mark.tc("ABC-009", "ABC-011", "ABC-016")
@REG_143
@REG_169
@pytest.mark.source(
    f"{MANUAL}/2-beoordelaar-archivaris/2.1-vernietigingslijst-beoordelen.rst",
    "A list without zaak exceptions can only be approved, a list with exceptions can only be rejected.",
)
@pytest.mark.scenario("""
    Given a vernietigingslijst of one closed zaak, ready for review
    When the reviewer approves it with an exception for the zaak
    Then Open Archiefbeheer refuses the review
    When the reviewer rejects it without an exception
    Then Open Archiefbeheer refuses the review
    When the reviewer rejects it, proposing to keep the zaak
    Then the list asks the record manager for changes
    And the record manager cannot hand it to the archivist
""")
def test_rejected_list_goes_back_to_the_record_manager(
    podiumd_env, oab: Callable[[str], requests.Session], api: str, zaak: JsonObject, registry: ResourceRegistry
) -> None:
    """Only a rejection with zaak exceptions asks the record manager for changes; such a list cannot be made final."""
    lijst = new_list(podiumd_env, oab, api, zaak, registry)
    exceptions = [{"zaakUrl": zaak["url"], "feedback": "bewaren"}]
    for decision, zaken in (("accepted", exceptions), ("rejected", [])):
        body = {"destructionList": lijst, "listFeedback": "podiumd-tests", "decision": decision, "zakenReviews": zaken}
        expect_status(oab("reviewer").post(f"{api}/destruction-list-reviews/", json=body), HTTPStatus.BAD_REQUEST)
    assert list_status(oab, api, lijst) == "ready_to_review"
    review(oab, api, "reviewer", lijst, decision="rejected", zakenReviews=exceptions)
    assert list_status(oab, api, lijst) == "changes_requested"
    expect_status(
        make_final(oab, api, lijst),
        HTTPStatus.BAD_REQUEST,
        HTTPStatus.FORBIDDEN,
        HTTPStatus.NOT_FOUND,
        HTTPStatus.CONFLICT,
    )


@pytest.mark.source(
    "podiumd-tests", "OAB queues the review response task before its commit, so the worker can miss the response."
)
@pytest.mark.scenario("""
    Given the record manager answers a review of a vernietigingslijst
    When Open Archiefbeheer stores the answer
    Then it hands the answer to its worker only once the answer is stored
""")
def test_review_response_is_queued_after_its_commit(request: pytest.FixtureRequest, podiumd_env: Environment) -> None:
    """ReviewResponseSerializer.create queues its task with transaction.on_commit, so the worker finds the response."""
    expect_review_queue_race(request, podiumd_env)
    with symptom():
        assert is_review_queued_after_commit(podiumd_env)


@pytest.mark.tc("ABC-015")
@INT_168
@REG_169
@pytest.mark.scenario("""
    Given a vernietigingslijst of one closed zaak
    And the reviewer rejected it, proposing to keep the zaak
    When the record manager declines the proposal
    Then the list is ready for review again
    And the zaak is still on the list
""")
def test_record_manager_response_sends_the_list_back_to_review(
    oab: Callable[[str], requests.Session],
    api: str,
    zaak: JsonObject,
    registry: ResourceRegistry,
    podiumd_env: Environment,
) -> None:
    """The record manager declines the reviewer's proposal: the list goes back to the reviewer unchanged (TA 168, 169)."""
    lijst = new_list(podiumd_env, oab, api, zaak, registry)
    respond(
        oab,
        api,
        podiumd_env,
        lijst,
        reject(oab, api, "reviewer", lijst, [zaak]),
        {str(zaak["url"]): KEEP},
        "ready_to_review",
    )
    assert zaken_on(oab, api, lijst) == [zaak["url"]]


# Open Archiefbeheer's processing of one review response.
PROCESS_REVIEW_RESPONSE = "openarchiefbeheer.destruction.tasks.process_review_response"


@pytest.mark.destructive
@pytest.mark.slow
@pytest.mark.requires("cluster")
@pytest.mark.xfail(
    strict=True,
    raises=DefectSymptomError,
    reason="[open-archiefbeheer-11] Open Archiefbeheer 2.2.0 never processes a review response whose Celery task message"
    " was lost; the list stays changes_requested; not yet reported upstream",
)
@pytest.mark.source(
    "podiumd-tests",
    "helm-charts #754: Redis loses a Celery task message queued just before an unannounced master loss.",
)
@pytest.mark.scenario("""
    Given a vernietigingslijst the reviewer rejected
    And Open Archiefbeheer's worker is stopped
    When the record manager answers the review
    And the task message for that answer is lost
    And the worker is started again
    Then the list is ready for review again within 15 minutes
""")
def test_review_response_is_processed_although_its_task_message_was_lost(
    oab: Callable[[str], requests.Session],
    api: str,
    zaak: JsonObject,
    registry: ResourceRegistry,
    podiumd_env: Environment,
) -> None:
    """A review response whose Celery task message was removed from the queue is still processed."""
    lijst = new_list(podiumd_env, oab, api, zaak, registry)
    review_pk = reject(oab, api, "reviewer", lijst, [zaak])
    with celery_broker.worker_stopped(podiumd_env, "openarchiefbeheer") as database:
        created = post_response(oab, api, review_pk, {str(zaak["url"]): KEEP})
        celery_broker.lose_task(podiumd_env, database, PROCESS_REVIEW_RESPONSE, int(str(created["pk"])))
    with suppress(WaitTimeoutError):
        wait_until(
            lambda: list_status(oab, api, lijst) == "ready_to_review",
            timeout=celery_broker.RECOVERY_LIMIT,
            interval=10,
            description=f"list {lijst} ready for review",
        )
    with symptom():
        assert list_status(oab, api, lijst) == "ready_to_review", f"list {lijst} still waits for its review response"


@pytest.mark.parametrize(
    ("change", "agreed"),
    [
        pytest.param("bewaartermijn", "one", marks=pytest.mark.tc("ABC-014")),
        pytest.param("selectielijstklasse_and_bewaartermijn", "one", marks=pytest.mark.tc("ABC-014")),
        pytest.param("selectielijstklasse", "one", id="selectielijstklasse-one"),
        pytest.param("bewaartermijn", "all", marks=pytest.mark.tc("ABC-013")),
    ],
)
@pytest.mark.source(
    "draaiboek ABC-014",
    "The record manager agrees to one of the reviewer's proposals and declines the other; the list goes back for review.",
)
@pytest.mark.source(
    "draaiboek ABC-013",
    "The record manager agrees to all of the reviewer's proposals; the list goes back to the reviewer.",
)
@pytest.mark.source(
    f"{MANUAL}/1-record-manager/1.5-beoordeling-verwerken.rst",
    "A zaak whose selectielijstklasse or bewaartermijn the record manager changes leaves the list.",
)
@pytest.mark.source(
    f"{UPSTREAM_E2E}/issues/test_1118_zaak_muteren.py",
    "With another selectielijstklasse the record manager chooses a resultaattype; the zaak gets a resultaat of it.",
)
@pytest.mark.source(
    f"{UPSTREAM_E2E}/issues/test_1118_zaak_muteren.py",
    "Changing only the selectielijstklasse must not implicitly submit an archiefactiedatum.",
)
@pytest.mark.source(
    regressietestscript("ABC"),
    "De recordmanager kan akkoord gaan met enkele wijzigingsvoorstellen van de beoordelaar en deze verwerken",
)
@pytest.mark.source(
    regressietestscript("ABC"),
    "De recordmanager kan akkoord gaan met alle wijzigingsvoorstellen van de beoordelaar en deze verwerken",
)
@pytest.mark.source(
    "POO Archief Beheer Component (ABC) architectuur onderlegger (Confluence 378471294)",
    "ABC changes only exceptions to the selectielijst rule, and each change is logged.",
)
@pytest.mark.xfail(
    strict=True,
    raises=DefectSymptomError,
    reason="[open-archiefbeheer-18] Open Archiefbeheer 2.2.0 changes zaken in Open Zaak with a token without user_id:"
    " the audittrail names no gebruiker; not yet reported upstream",
)
@pytest.mark.scenario("""
    Given a vernietigingslijst of three closed zaken
    And the reviewer rejected it, proposing to keep two of them
    When the record manager agrees to one proposal and declines the other, or agrees to both
    And gives each agreed zaak a later archiefactiedatum, another selectielijstklasse and its resultaattype, or both
    Then the list is ready for review again
    And only the third zaak and a declined zaak are on the list
    And each agreed zaak in Open Zaak has the new archiefactiedatum, selectielijstklasse and resultaat
    And a zaak given only another selectielijstklasse gets the archiefactiedatum of its new resultaat, not the old one
    And Open Zaak's audittrail of each agreed zaak records the change and the replaced resultaat, and who made it
""")
def test_record_manager_takes_the_proposals_over(  # fixtures and parameters
    oab: Callable[[str], requests.Session],
    api: str,
    closed_zaak: Callable[..., JsonObject],
    openzaak: ApiClient,
    registry: ResourceRegistry,
    podiumd_env: Environment,
    request: pytest.FixtureRequest,
    change: str,
    agreed: str,
) -> None:
    """The record manager agrees to one or both of the reviewer's proposals: OAB changes those zaken; they leave the list.

    The archief zaaktype has resultaattypen besides the one that closed the zaak, all of one selectielijstklasse; its
    zaken start with another.
    """
    zaak_change = {} if change == "selectielijstklasse" else dict(section(TAKE_OVER, "actionZaak"))
    if change == "bewaartermijn":
        proposed, stays = [closed_zaak(), closed_zaak()], closed_zaak()
    else:
        skip_without_resultaattype(podiumd_env)
        archief: ZaaktypeParts = request.getfixturevalue("archief_parts")
        stays = closed_zaak(of=archief)
        resultaattype = archief.resultaattypen[-1]
        klasse = str(openzaak.get(resultaattype)["selectielijstklasse"])
        before = other_selectielijstklasse(oab("recordmanager"), api, str(stays["url"]), klasse)
        proposed = [closed_zaak(of=archief, selectielijstklasse=before) for _ in range(2)]
        zaak_change |= {"selectielijstklasse": klasse, "resultaattype": resultaattype}
    lijst = new_list(podiumd_env, oab, api, [*proposed, stays], registry)
    taken = proposed if agreed == "all" else proposed[:1]
    # OAB has no action type for the selectielijstklasse alone: its UI sends it without an archiefactiedatum.
    action = "selectielijstklasse_and_bewaartermijn" if change == "selectielijstklasse" else change
    take_over = {**TAKE_OVER, "actionZaakType": action, "actionZaak": zaak_change}
    logged_before = {str(zaak["url"]): len(audittrail(podiumd_env, str(zaak["url"]))) for zaak in taken}
    respond(
        oab,
        api,
        podiumd_env,
        lijst,
        reject(oab, api, "reviewer", lijst, proposed),
        {str(zaak["url"]): take_over if zaak in taken else KEEP for zaak in proposed},
        "ready_to_review",
    )
    remaining = [str(zaak["url"]) for zaak in (*proposed, stays) if zaak not in taken]
    assert sorted(map(str, zaken_on(oab, api, lijst))) == sorted(remaining)
    for zaak in taken:
        changed = openzaak.get(str(zaak["url"]))
        found = {field: changed.get(field) for field in zaak_change if field != "resultaattype"}
        if "resultaattype" in zaak_change:
            found["resultaattype"] = openzaak.get(str(changed["resultaat"]))["resultaattype"]
        assert found == zaak_change
        if "archiefactiedatum" not in zaak_change:  # Open Zaak derives it from the new resultaat
            new_type = openzaak.get(str(zaak_change["resultaattype"]))
            assert section(new_type, "brondatumArchiefprocedure").get("afleidingswijze") == "afgehandeld"
            derived = after_period(str(changed["einddatum"]), str(new_type["archiefactietermijn"]))
            assert changed.get("archiefactiedatum") == derived
        # Another resultaattype replaces the zaak's resultaat.
        replaced = [("resultaat", "destroy"), ("resultaat", "create")] if "resultaattype" in zaak_change else []
        logged = audittrail(podiumd_env, str(zaak["url"]))[logged_before[str(zaak["url"])] :]
        assert [entry[:2] for entry in logged] == [*replaced, ("zaak", "partial_update")]
        with symptom():
            assert all(entry[3] for entry in logged), f"no gebruiker in Open Zaak's audittrail: {logged}"


@pytest.mark.tc("ABC-012")
@pytest.mark.xfail(
    strict=True,
    reason="[open-archiefbeheer-3] Open Archiefbeheer: a review response cannot empty the archiefactiedatum ('Dit veld mag niet leeg"
    " zijn'), so a proposal to keep a zaak forever cannot be taken over as the draaiboek asks; not yet reported",
)
@pytest.mark.source(
    "draaiboek ABC-012", "A proposal to keep a zaak forever must be able to leave its archiefactiedatum empty."
)
@pytest.mark.scenario("""
    Given a vernietigingslijst of two closed zaken
    And the reviewer rejected it, proposing to keep one zaak forever
    When the record manager agrees and empties that zaak's archiefactiedatum
    Then the list is ready for review again
    And the zaak in Open Zaak has no archiefactiedatum
""")
def test_keeping_forever_empties_the_archiefactiedatum(
    oab: Callable[[str], requests.Session],
    api: str,
    closed_zaak: Callable[[], JsonObject],
    openzaak: ApiClient,
    registry: ResourceRegistry,
    podiumd_env: Environment,
) -> None:
    """Agreeing to keep a zaak forever leaves its archiefactiedatum empty in Open Zaak."""
    forever, stays = closed_zaak(), closed_zaak()
    lijst = new_list(podiumd_env, oab, api, [forever, stays], registry)
    forever_action = {**TAKE_OVER, "actionZaak": {"archiefactiedatum": None}}
    respond(
        oab,
        api,
        podiumd_env,
        lijst,
        reject(oab, api, "reviewer", lijst, [forever]),
        {str(forever["url"]): forever_action},
        "ready_to_review",
    )
    assert openzaak.get(str(forever["url"])).get("archiefactiedatum") is None


@pytest.mark.tc("ABC-019", "ABC-022")
@pytest.mark.source(
    "draaiboek ABC-019", "The archivist can reject the list; it goes back to the record manager with change requests."
)
@pytest.mark.scenario("""
    Given a vernietigingslijst of one closed zaak, accepted by the reviewer and handed to the archivist
    When the archivist rejects it, proposing to keep the zaak
    Then the list asks the record manager for changes
    When the record manager declines the proposal
    Then the list is back with the archivist
    And the zaak is still on the list
""")
def test_archivist_rejection_goes_back_and_returns_to_the_archivist(
    oab: Callable[[str], requests.Session],
    api: str,
    zaak: JsonObject,
    registry: ResourceRegistry,
    podiumd_env: Environment,
) -> None:
    """The archivist's rejection goes back to the record manager; declined, the list returns to the archivist unchanged."""
    lijst = new_list(podiumd_env, oab, api, zaak, registry)
    review(oab, api, "reviewer", lijst, decision="accepted")
    expect_status(make_final(oab, api, lijst), HTTPStatus.CREATED, HTTPStatus.OK)
    rejection = reject(oab, api, "archivist", lijst, [zaak])
    assert list_status(oab, api, lijst) == "changes_requested"
    respond(oab, api, podiumd_env, lijst, rejection, {str(zaak["url"]): KEEP}, "ready_for_archivist")
    assert zaken_on(oab, api, lijst) == [zaak["url"]]


@pytest.mark.tc("ABC-020", "ABC-021")
@pytest.mark.source(
    "draaiboek ABC-021",
    "The record manager can agree with some of the archivist's proposals; the list returns to the archivist.",
)
@pytest.mark.source(
    regressietestscript("ABC"),
    "De recordmanager kan akkoord gaan met alle wijzigingsvoorstellen van de archivaris en deze verwerken",
)
@pytest.mark.parametrize("agreed", ["one", "both"])
@pytest.mark.scenario("""
    Given a vernietigingslijst of three closed zaken, accepted by the reviewer and handed to the archivist
    And the archivist rejected it, proposing to keep two of the zaken
    When the record manager agrees to one proposal and declines the other, or agrees to both
    Then the list is back with the archivist
    And the third zaak and any declined zaak are on the list, the agreed zaken are not
""")
def test_record_manager_takes_archivist_proposals_over(  # OAB, its zaken and the agreed proposals
    oab: Callable[[str], requests.Session],
    api: str,
    closed_zaak: Callable[[], JsonObject],
    registry: ResourceRegistry,
    podiumd_env: Environment,
    agreed: str,
) -> None:
    """Agreeing to one or both of the archivist's two proposals: those zaken leave, the list returns to the archivist."""
    taken, declined, stays = closed_zaak(), closed_zaak(), closed_zaak()
    lijst = new_list(podiumd_env, oab, api, [taken, declined, stays], registry)
    review(oab, api, "reviewer", lijst, decision="accepted")
    expect_status(make_final(oab, api, lijst), HTTPStatus.CREATED, HTTPStatus.OK)
    rejection = reject(oab, api, "archivist", lijst, [taken, declined])
    respond(
        oab,
        api,
        podiumd_env,
        lijst,
        rejection,
        {str(taken["url"]): TAKE_OVER, str(declined["url"]): TAKE_OVER if agreed == "both" else KEEP},
        "ready_for_archivist",
    )
    left = [stays] if agreed == "both" else [declined, stays]
    assert sorted(map(str, zaken_on(oab, api, lijst))) == sorted(str(zaak["url"]) for zaak in left)


@pytest.mark.tc("ABC-004")
@pytest.mark.source(
    "draaiboek ABC-004",
    "A saved list not yet offered for review can be edited by the record manager, also to add zaken.",
)
@pytest.mark.source(
    f"{MANUAL}/1-record-manager/1.4-beoordelingsproces-afbreken.rst",
    "A list offered for review cannot be edited; aborting the review makes it new and editable again.",
)
@pytest.mark.source(
    "upstream maykinmedia/open-archiefbeheer CHANGELOG 2.1.0 #1032",
    "A zaak without archiefactiedatum cannot be put on a vernietigingslijst.",
)
@pytest.mark.xfail(
    strict=True,
    raises=DefectSymptomError,
    reason="[open-archiefbeheer-2] Open Archiefbeheer 2.0.0: PATCH skips CanUpdateDestructionList, so the record manager"
    " can change a list in review; not yet reported",
)
@pytest.mark.scenario("""
    Given a vernietigingslijst of one closed zaak, not yet offered for review
    When the record manager adds a closed zaak without archiefactiedatum
    Then Open Archiefbeheer refuses it
    When the record manager adds a second closed zaak
    Then both zaken are on the list
    When the record manager offers the list for review and aborts the review
    Then the list is new
    And the record manager can remove the second zaak
    When the record manager offers the list for review again
    Then Open Archiefbeheer refuses a change to the list
""")
def test_record_manager_adds_zaken_before_review(
    podiumd_env,
    oab: Callable[[str], requests.Session],
    api: str,
    closed_zaak: Callable[..., JsonObject],
    registry: ResourceRegistry,
) -> None:
    """Only a new list can be changed, before review and after an aborted review; never with a zaak without archiefactiedatum."""
    first, second = closed_zaak(), closed_zaak()
    lijst = new_list(podiumd_env, oab, api, first, registry, ready=False)
    url = f"{api}/destruction-lists/{lijst}/"
    if not is_older_than(podiumd_env, "openarchiefbeheer", REFUSES_UNDATED):
        undated = closed_zaak(archiefactiedatum=None)
        expect_status(oab("recordmanager").patch(url, json={"add": [{"zaak": undated["url"]}]}), HTTPStatus.BAD_REQUEST)
    add = {"add": [{"zaak": second["url"]}]}
    expect_status(oab("recordmanager").patch(url, json=add), HTTPStatus.OK)
    assert sorted(map(str, zaken_on(oab, api, lijst))) == sorted([str(first["url"]), str(second["url"])])
    mark_ready(oab, api, lijst)
    expect_status(oab("recordmanager").post(f"{url}abort/", json={"comment": "podiumd-tests"}), HTTPStatus.OK)
    assert list_status(oab, api, lijst) == "new"
    expect_status(oab("recordmanager").patch(url, json={"remove": add["add"]}), HTTPStatus.OK)
    assert zaken_on(oab, api, lijst) == [first["url"]]
    mark_ready(oab, api, lijst)
    with symptom():
        expect_status(oab("recordmanager").patch(url, json=add), *REFUSED)


@pytest.mark.tc("ABC-006", "ABC-017", "ABC-026")
@pytest.mark.parametrize("role", [pytest.param("reviewer", marks=REVIEWER_RENAMES), "archivist", "coreviewer"])
@pytest.mark.source("draaiboek ABC-006", "A reviewer cannot change the list itself; that is the record manager's work.")
@pytest.mark.scenario("""
    Given a vernietigingslijst ready for review
    When the reviewer, the co-reviewer or the archivist renames the list
    Then Open Archiefbeheer refuses the change
""")
def test_only_the_record_manager_changes_the_list(
    podiumd_env,
    oab: Callable[[str], requests.Session],
    api: str,
    zaak: JsonObject,
    registry: ResourceRegistry,
    role: str,
) -> None:
    """Reviewers, co-reviewers and the archivist cannot rename the list; that is the record manager's work.

    OAB answers 404 to a user who may not see the list, 403 to one who may see it.
    """
    lijst = new_list(podiumd_env, oab, api, zaak, registry)
    changed = oab(role).patch(f"{api}/destruction-lists/{lijst}/", json={"name": registry.tagged("hernoemd")})
    expect_status(changed, *REFUSED, HTTPStatus.NOT_FOUND)


def main_reviewer(oab: Callable[[str], requests.Session], api: str, lijst: str) -> object:
    """The username of the list's main reviewer."""
    detail = list_detail(oab, api, lijst)
    reviewers = [a for a in entries(detail.get("assignees")) if a.get("role") == "main_reviewer"]
    return section(reviewers[0], "user").get("username") if reviewers else None


def reviewer_of(extra: JsonObject) -> object:
    """The username of the reviewer a reassignment log entry names."""
    assignee = section(extra, "assignee")
    # Open Archiefbeheer 2.0 nests the user under "user"; 2.2 logs the user itself.
    return (section(assignee, "user") or assignee).get("username")


@pytest.mark.source(
    f"{UPSTREAM_E2E}/features/test_feature_list_reassign.py", "The record manager changes the reviewer of a list."
)
@pytest.mark.source(
    f"{UPSTREAM_E2E}/issues/test_841_reassign_when_changes_requested.py",
    "The reviewer can also be changed after the reviewer requested changes.",
)
@pytest.mark.source(
    f"{MANUAL}/1-record-manager/1.8-audit-log-bekijken.rst",
    "The audit log of a list shows each change with its date, time and user.",
)
@pytest.mark.scenario("""
    Given a vernietigingslijst ready for review
    When the record manager assigns it to another reviewer, giving a reason
    Then that user is the list's reviewer
    And the list's audit log shows the change with the record manager, its time and the reason
    When that reviewer rejects the list
    Then the list asks the record manager for changes
    And the record manager can assign it back to the first reviewer
""")
@pytest.mark.usefixtures("audit_log_lags")
def test_record_manager_assigns_another_reviewer(
    podiumd_env, oab: Callable[[str], requests.Session], api: str, zaak: JsonObject, registry: ResourceRegistry
) -> None:
    """The record manager hands a list to another reviewer, which its audit log records, and back later."""
    lijst = new_list(podiumd_env, oab, api, zaak, registry)
    reason = registry.tagged("andere-beoordelaar")

    def assign(user: str) -> None:
        body = {
            "comment": reason,
            "assignee": {"user": user_pk(oab, api, "reviewer", user), "role": "main_reviewer"},
        }
        changed = oab("recordmanager").post(f"{api}/destruction-lists/{lijst}/update_assignee/", json=body)
        expect_status(changed, HTTPStatus.OK)

    before = datetime.now(UTC) - timedelta(minutes=1)
    assign("beheerder")
    assert str(main_reviewer(oab, api, lijst)).endswith("-beheerder")
    params = {"destruction_list": lijst, "event": "destruction_list_updated_assignees"}
    logged = rows(oab("recordmanager").get(f"{api}/logs/", params=params))
    with symptom():
        assert [
            {
                "user": section(log, "user").get("username"),
                "logged after the change began": datetime.fromisoformat(str(log["timestamp"])) >= before,
                "reason": section(log, "extraData").get("comment"),
                "reviewer": reviewer_of(section(log, "extraData")),
            }
            for log in logged
        ] == [
            {
                "user": f"{PREFIX}-recordmanager",
                "logged after the change began": True,
                "reason": reason,
                "reviewer": f"{PREFIX}-beheerder",
            }
        ]
    reject(oab, api, "beheerder", lijst, [zaak])
    assert list_status(oab, api, lijst) == "changes_requested"
    assign("reviewer")
    assert str(main_reviewer(oab, api, lijst)).endswith("-reviewer")


@pytest.mark.source(
    f"{UPSTREAM_E2E}/features/test_feature_list_delete.py",
    "A new list can be deleted; a list past status new cannot.",
)
@pytest.mark.scenario("""
    Given a new vernietigingslijst and a vernietigingslijst ready for review
    When the record manager deletes both
    Then the new list is deleted
    But deleting the list ready for review is refused
    And that list stays ready for review
""")
def test_only_a_new_list_can_be_deleted(
    podiumd_env,
    oab: Callable[[str], requests.Session],
    api: str,
    closed_zaak: Callable[[], JsonObject],
    registry: ResourceRegistry,
) -> None:
    """The record manager deletes a list that is still new; a list ready to review is refused."""
    new = new_list(podiumd_env, oab, api, closed_zaak(), registry, ready=False)
    expect_status(oab("recordmanager").delete(f"{api}/destruction-lists/{new}/"), HTTPStatus.NO_CONTENT)
    expect_status(oab("recordmanager").get(f"{api}/destruction-lists/{new}/"), HTTPStatus.NOT_FOUND)
    ready = new_list(podiumd_env, oab, api, closed_zaak(), registry)
    expect_status(oab("recordmanager").delete(f"{api}/destruction-lists/{ready}/"), *REFUSED)
    assert list_status(oab, api, ready) == "ready_to_review"


@pytest.mark.xfail(
    strict=True,
    reason="[open-archiefbeheer-6] Open Archiefbeheer 2.0.0 to 2.2.0: process_review_response reads item.zaak.url"
    " of every suggested item (prepopulate_selection_after_review_response); an item whose zaak left the zaken cache"
    " has zaak None, the task fails and the list stays changes_requested; open-archiefbeheer#1129 (closed without a fix)",
)
@pytest.mark.source(
    f"{UPSTREAM_E2E}/features/test_feature_list_process_review.py",
    "test_zaak_removed_outside_process: a zaak deleted by something else does not break processing the review.",
)
@pytest.mark.scenario("""
    Given a vernietigingslijst of two closed zaken that the reviewer rejected, proposing to keep both
    And one zaak is deleted in Open Zaak and removed from Open Archiefbeheer's zaken
    When the record manager declines the proposal for the other zaak
    Then the answer is accepted
    And the list is ready for review again
""")
def test_review_is_processed_after_a_zaak_was_deleted_elsewhere(
    oab: Callable[[str], requests.Session],
    api: str,
    closed_zaak: Callable[[], JsonObject],
    registry: ResourceRegistry,
    podiumd_env: Environment,
    openzaak: ApiClient,
) -> None:
    """A zaak on a rejected list is deleted in Open Zaak and left OAB's cache; answering the review for the other works.

    OAB keeps the list item with the zaak's URL and zaak empty; the list must still go back to review.
    """
    gone, stays = closed_zaak(), closed_zaak()
    lijst = new_list(podiumd_env, oab, api, [gone, stays], registry)
    review_pk = reject(oab, api, "reviewer", lijst, [gone, stays])
    delete_zaak(openzaak, str(gone["url"]))
    forget_zaken(podiumd_env, [str(gone["url"])])
    items = rows(oab("recordmanager").get(f"{api}/review-items/", params={"item-review-review": str(review_pk)}))
    zaak_of = {item["pk"]: section(section(item, "destructionListItem"), "zaak").get("url") for item in items}
    assert stays["url"] in zaak_of.values()
    responses = [{"reviewItem": pk, **KEEP} for pk, url in zaak_of.items() if url == stays["url"]]
    body = {"review": review_pk, "comment": "podiumd-tests", "itemsResponses": responses}
    answered = oab("recordmanager").post(f"{api}/review-responses/", json=body)
    expect_status(answered, HTTPStatus.CREATED)
    wait_until(
        lambda: list_status(oab, api, lijst) == "ready_to_review",
        timeout=60,
        description=f"list {lijst} ready_to_review",
    )


@pytest.mark.tc("ABC-031")
@pytest.mark.source("draaiboek ABC-031", "The reviewer may forward a list whether or not the co-reviewer has reacted.")
@pytest.mark.scenario("""
    Given a vernietigingslijst ready for review, with a co-reviewer who has not reacted
    When the reviewer accepts the list
    Then the list is internally reviewed
""")
def test_reviewer_forwards_without_the_coreviewer(
    podiumd_env, oab: Callable[[str], requests.Session], api: str, zaak: JsonObject, registry: ResourceRegistry
) -> None:
    """With a co-reviewer assigned who has not reacted, the reviewer can still accept the list."""
    lijst = new_list(podiumd_env, oab, api, zaak, registry)
    assign_coreviewer(oab, api, lijst)
    review(oab, api, "reviewer", lijst, decision="accepted")
    assert list_status(oab, api, lijst) == "internally_reviewed"


def _compose_list(page: Page, identificatie: str, naam: str) -> None:
    """Select the zaak, name the new list, assign the test reviewer and submit the dialog."""
    page.get_by_role("row", name=identificatie).get_by_role("checkbox").check()
    page.get_by_role("button", name="Vernietigingslijst opstellen").last.click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Naam").fill(naam)
    dialog.get_by_role("combobox", name="Reviewer").click()
    # The options are a listbox without option roles.
    dialog.get_by_role("listbox").get_by_text(f"{PREFIX}-reviewer", exact=True).click()
    dialog.get_by_label("Toelichting").fill("podiumd-tests")
    dialog.get_by_role("button", name="Vernietigingslijst opstellen").click()


def _expect_link_to_zac(page: Page, zac_url: str, zac: requests.Session, identificatie: str) -> None:
    """The zaaknummer links to ZAC's route /zaken/<identificatie>, and ZAC finds the zaak by it.

    ZAC answers 404 for an unknown identificatie; the test admin may lack rights on the test zaaktype (403).
    """
    expect(page.get_by_role("link", name=identificatie)).to_have_attribute("href", f"{zac_url}/zaken/{identificatie}")
    expect_status(zac.get(f"{zac_url}/rest/zaken/zaak/id/{identificatie}"), HTTPStatus.OK, *REFUSED)


@pytest.mark.ui
@pytest.mark.tc("ABC-001", "ABC-002", "ABC-037", "ABC-042")
@pytest.mark.requires("zac")
@REG_143
@pytest.mark.source(
    regressietestscript("ABC"),
    "Vanuit een vernietigingslijst kan op een zaaknummer geklikt worden: het zaaksysteem opent die zaak (ZAC).",
)
@pytest.mark.scenario("""
    Given the record manager is logged in to Open Archiefbeheer
    When the record manager selects a closed zaak and makes a vernietigingslijst of it for the reviewer
    Then the new list is shown
    And the list holds only that zaak
    When the record manager opens the list
    Then the page shows the list's name and the zaak
    And the zaaknummer links to that zaak in ZAC
""")
def test_record_manager_creates_a_list_in_the_ui(  # fixtures
    page: Page,
    podiumd_env: Environment,
    oab: Callable[[str], requests.Session],
    api: str,
    zaak: JsonObject,
    zac: requests.Session,
    registry: ResourceRegistry,
) -> None:
    """The record manager makes a list of the test's zaak in the UI; its zaaknummer opens the zaak in ZAC (TA 143 ABC-001-003)."""
    oab("recordmanager")  # bootstraps the test user
    naam = registry.tagged(f"ui-lijst-{secrets.token_hex(3)}")
    ui_login(page, podiumd_env, "recordmanager")
    identificatie = str(zaak["identificatie"])
    page.goto(
        f"{podiumd_env.profile.urls['openarchiefbeheer']}/destruction-lists/create?identificatie__icontains={identificatie}"
    )
    _compose_list(page, identificatie, naam)
    expect(page.get_by_text(naam)).to_be_visible()
    lijsten = rows(oab("recordmanager").get(f"{api}/destruction-lists/", params={"name": naam}))
    lijst = next(str(found["uuid"]) for found in lijsten if found.get("name") == naam)
    assert zaken_on(oab, api, lijst) == [zaak["url"]]
    page.get_by_text(naam).click()
    expect(page.get_by_role("heading", name=naam)).to_be_visible()
    # The zaak shows as its zaaknummer, a link.
    _expect_link_to_zac(page, podiumd_env.profile.urls["zac"], zac, identificatie)


@pytest.mark.ui
@pytest.mark.tc("ABC-009", "ABC-010", "ABC-011")
@REG_143
@pytest.mark.scenario("""
    Given a vernietigingslijst that the reviewer rejected with a proposal for its zaak
    When the record manager opens the list in Open Archiefbeheer
    Then the page shows the zaak
    And the page shows the reviewer's proposal
""")
def test_record_manager_sees_the_proposals_in_the_ui(
    page: Page,
    podiumd_env: Environment,
    oab: Callable[[str], requests.Session],
    api: str,
    zaak: JsonObject,
    registry: ResourceRegistry,
) -> None:
    """After a rejection, the list's page shows the record manager the reviewer's proposal for the zaak (TA 143 ABC-011)."""
    lijst = new_list(podiumd_env, oab, api, zaak, registry)
    feedback = registry.tagged("voorstel")
    review(
        oab, api, "reviewer", lijst, decision="rejected", zakenReviews=[{"zaakUrl": zaak["url"], "feedback": feedback}]
    )
    ui_login(page, podiumd_env, "recordmanager")
    page.goto(f"{podiumd_env.profile.urls['openarchiefbeheer']}/destruction-lists/{lijst}")
    expect(page.get_by_text(str(zaak["identificatie"])).first).to_be_visible()
    expect(page.get_by_text(feedback).first).to_be_visible()


@pytest.mark.tc("ABC-025", "ABC-027", "ABC-028", "ABC-030")
@pytest.mark.ui
@pytest.mark.tc("ABC-005")
@pytest.mark.source("draaiboek ABC-005", "A new list can be assigned to a reviewer, who can then open the site.")
@pytest.mark.scenario("""
    Given a vernietigingslijst assigned to the reviewer
    When the reviewer logs in to Open Archiefbeheer
    Then the reviewer sees the list
""")
def test_reviewer_finds_the_assigned_list_in_the_ui(
    page: Page,
    podiumd_env: Environment,
    oab: Callable[[str], requests.Session],
    api: str,
    zaak: JsonObject,
    registry: ResourceRegistry,
) -> None:
    """The reviewer the list is assigned to sees it after logging in on OAB's own site."""
    lijst = new_list(podiumd_env, oab, api, zaak, registry)
    naam = str(list_detail(oab, api, lijst)["name"])
    ui_login(page, podiumd_env, "reviewer")
    expect(page.get_by_text(naam)).to_be_visible()


@pytest.mark.tc("ABC-029")
@REG_166
@pytest.mark.source(
    f"{MANUAL}/2-beoordelaar-archivaris/2.2-medebeoordelaars-toewijzen.rst",
    "The reviewer assigns co-reviewers; only the reviewer can approve or reject the list.",
)
@pytest.mark.scenario("""
    Given a vernietigingslijst ready for review
    When the reviewer assigns a co-reviewer
    And the co-reviewer gives feedback on the list
    Then the reviewer sees that feedback
    When the co-reviewer approves the list
    Then Open Archiefbeheer refuses the review
    And the list is still ready for review
""")
def test_coreviewer_feedback_reaches_the_reviewer(
    podiumd_env, oab: Callable[[str], requests.Session], api: str, zaak: JsonObject, registry: ResourceRegistry
) -> None:
    """The reviewer's co-reviewer gives feedback that the reviewer sees, but cannot decide on the list (TA reg-166)."""
    lijst = new_list(podiumd_env, oab, api, zaak, registry)
    assign_coreviewer(oab, api, lijst, "reviewer")
    feedback = registry.tagged("medebeoordeling")
    co_review = {"destructionList": lijst, "listFeedback": feedback}
    expect_status(oab("coreviewer").post(f"{api}/destruction-list-co-reviews/", json=co_review), HTTPStatus.CREATED)
    seen = oab("reviewer").get(f"{api}/destruction-list-co-reviews/", params={"destruction_list__uuid": lijst})
    assert feedback in [str(r.get("listFeedback")) for r in entries(expect_status(seen, HTTPStatus.OK).json())]
    decision = {"destructionList": lijst, "listFeedback": "podiumd-tests", "decision": "accepted"}
    expect_status(oab("coreviewer").post(f"{api}/destruction-list-reviews/", json=decision), *REFUSED)
    assert list_status(oab, api, lijst) == "ready_to_review"
