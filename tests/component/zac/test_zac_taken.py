"""ZAC's CMMN human tasks: Aanvullende informatie in the intake; Goedkeuren, Advies intern, Advies extern and
Document verzenden in behandeling. Started, in Mijn taken and completed.

Partly ported from ZAC's own e2e features taken-toevoegen and taken-verdelen-vrijgeven, through the REST API its UI
calls. The taken in behandeling run on a throwaway zaaktype with every human task on: the estate's zaaktypen keep
their own.
"""

from __future__ import annotations

from datetime import date
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import cast

import pytest

from podiumd_tests import defects
from podiumd_tests import workloads
from podiumd_tests import zac as zac_app
from podiumd_tests import zac_beheer
from podiumd_tests import zac_documents
from podiumd_tests import zac_taken
from podiumd_tests.bootstrap.steps import ADMIN
from podiumd_tests.json_data import entries
from podiumd_tests.json_data import section
from podiumd_tests.json_data import strings
from podiumd_tests.responses import describe
from podiumd_tests.responses import expect_status
from podiumd_tests.wait import wait_until
from podiumd_tests.zac import GERELATEERD
from podiumd_tests.zac import LIST_TIMEOUT
from podiumd_tests.zac import afronden_intake
from podiumd_tests.zac import assignment
from podiumd_tests.zac import koppel
from podiumd_tests.zac import moved_dates
from podiumd_tests.zac import read_zaak
from podiumd_tests.zac import user_events_offered
from podiumd_tests.zac import verlengen
from podiumd_tests.zac import zaak_status
from podiumd_tests.zac_search import is_taak_listed
from podiumd_tests.zac_taken import AANVULLENDE_INFORMATIE
from podiumd_tests.zac_taken import ADVIES_EXTERN
from podiumd_tests.zac_taken import ADVIES_INTERN
from podiumd_tests.zac_taken import DOCUMENT_VERZENDEN
from podiumd_tests.zac_taken import GOEDKEUREN
from podiumd_tests.zac_taken import activate_human_tasks
from podiumd_tests.zac_taken import complete_task
from podiumd_tests.zac_taken import doorlooptijd_end
from podiumd_tests.zac_taken import human_tasks_offered
from podiumd_tests.zac_taken import open_task
from podiumd_tests.zac_taken import read_taak
from podiumd_tests.zac_taken import started_taak
from podiumd_tests.zac_taken import wijzig_taak
from podiumd_tests.zac_taken import zaak_taken

if TYPE_CHECKING:
    from collections.abc import Callable

    import requests

    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.registry import ResourceRegistry

# ZAC's statustype omschrijving while a task Aanvullende informatie is open (ConfigurationService).
WAITING = "Wacht op aanvullende informatie"

# ZAC 5.12 mails when the taak Aanvullende informatie or Advies extern starts (zac_taken.MAIL_TASKS).
pytestmark = [pytest.mark.component, pytest.mark.requires("zac", "openzaak", "keycloak", "mailpit")]

ZAC_TEAM = pytest.mark.source(
    "podiumd-tests",
    "ZAC team's regression scenarios before PodiumD 4.10 (docs/research/zac-scenario-gaps.md, taken-cmmn).",
)
ZAAK_LIFECYCLE = pytest.mark.source(
    "podiumd-tests",
    "ZAC team's regression scenarios before PodiumD 4.10 (docs/research/zac-scenario-gaps.md, zaak-lifecycle).",
)
# Fixture zac_taken_zaaktype: a throwaway zaaktype made known to PABC and deleted with a Django snippet, one per run.
THROWAWAY = pytest.mark.requires("pabc", "cluster")
TAKEN_ZAAKTYPE = pytest.mark.xdist_group("zac-taken-zaaktype")
TOELICHTING = "podiumd-tests toelichting"
# A value of ZAC's referentietabel ADVIES; ZAC stores any text.
ADVIES = "Positief"
VRAAG = "podiumd-tests vraag"
SUSPENSION_DAYS = 7
VERLENGING_DAYS = 10
# Days the zaaktype gives a taak Aanvullende informatie; fewer than a zaak of it has left.
DOORLOOPTIJD = 5

OPSCHORTEN = {"zaakOpschorten": "true"}


def _dates(zaak: JsonObject) -> dict[str, str]:
    """The zaak's streefdatum and fatale datum, as ZAC shows the zaak."""
    return moved_dates(zaak, 0)


def _human_task_parameters(zaakafhandelparameters: JsonObject, plan_item: str) -> JsonObject:
    """The zaakafhandelparameters' human task parameters of the plan item (GOEDKEUREN, ...)."""
    return next(
        task
        for task in entries(zaakafhandelparameters.get("humanTaskParameters"))
        if section(task, "planItemDefinition").get("id") == plan_item
    )


@pytest.mark.source(
    "ZAC features/5-taken-toevoegen.feature",
    "Lacking information to finish the intake, Bob assigns an Aanvullende informatie task, which the assignee sees in Mijn taken.",
)
@THROWAWAY
@TAKEN_ZAAKTYPE
@pytest.mark.scenario("""
    Given a zaak in ZAC
    When the behandelaar starts the taak Aanvullende informatie for a group and a behandelaar
    Then the taak has that group and behandelaar
    And the taak is listed in Mijn taken
""")
def test_started_task_is_in_mijn_taken(
    zac: requests.Session, urls: dict[str, str], taak: JsonObject, zac_group: str
) -> None:
    """The started task has the chosen group and behandelaar, and ZAC's Mijn taken lists it."""
    assert assignment(taak) == (zac_group, ADMIN.username)
    wait_until(
        lambda: is_taak_listed(zac, urls["zac"], taak, alleenMijnTaken=True),
        timeout=LIST_TIMEOUT,
        description=f"task {taak['id']} in Mijn taken",
    )


@pytest.mark.tc("ZAC-032", "ZAC-033")
@ZAAK_LIFECYCLE
@THROWAWAY
@TAKEN_ZAAKTYPE
@pytest.mark.source(zac_app.MANUAL, "Intake afronden: offered only once every Aanvullende informatie taak is afgerond.")
@pytest.mark.source(
    "ZAC src/e2e/bdd/@zaak/@cmmn/intake.feature",
    "A zaak waits for aanvullende informatie, opgeschort, then continues and finishes its intake.",
)
@pytest.mark.scenario("""
    Given a zaak in ZAC, gerelateerd to another zaak
    When the behandelaar starts the taak Aanvullende informatie with opschorten until its fatale datum
    Then the zaak is opgeschort, its streefdatum and fatale datum moved by those days; the other zaak is not
    And ZAC does not offer to finish the intake
    When the behandelaar completes the taak with hervatten
    Then the zaak is no longer opgeschort, and its dates moved back by the days not used
    And ZAC offers to finish the intake
    And ZAC refuses a second Aanvullende informatie with opschorten: a zaak is opgeschort once
""")
def test_aanvullende_informatie_with_opschorten_suspends_once_until_hervatten(
    zac: requests.Session,
    urls: dict[str, str],
    zac_taken_zaak: Callable[[], JsonObject],
    start_taak: Callable[..., JsonObject],
    zac_group: str,
) -> None:
    """zaakOpschorten suspends only the zaak until the task's fatale datum; zaakHervatten resumes it; never again.

    INTAKE_AFRONDEN is offered only while the taak is not open.
    """
    zac_url = urls["zac"]
    zaak, ander = zac_taken_zaak(), zac_taken_zaak()
    expect_status(koppel(zac, zac_url, zaak, ander, GERELATEERD), HTTPStatus.OK, HTTPStatus.NO_CONTENT)
    fataledatum = (date.today() + timedelta(days=SUSPENSION_DAYS)).isoformat()  # noqa: DTZ011  # ZAC's local date
    taak = start_taak(zaak, fataledatum=fataledatum, taakdata=OPSCHORTEN)
    opgeschort = read_zaak(zac, zac_url, str(zaak["uuid"]))
    assert (opgeschort["isOpgeschort"], _dates(opgeschort)) == (True, moved_dates(zaak, SUSPENSION_DAYS))
    ongemoeid = read_zaak(zac, zac_url, str(ander["uuid"]))
    assert (ongemoeid["isOpgeschort"], _dates(ongemoeid)) == (False, _dates(ander))
    assert "INTAKE_AFRONDEN" not in _acties(zac, zac_url, zaak)

    complete_task(zac, zac_url, taak, {"zaakHervatten": "true"})
    hervat = read_zaak(zac, zac_url, str(zaak["uuid"]))
    assert (hervat["isOpgeschort"], _dates(hervat)) == (False, _dates(zaak))
    assert "INTAKE_AFRONDEN" in _acties(zac, zac_url, zaak)
    again = zac_taken.start_human_task(
        zac, zac_url, zaak, AANVULLENDE_INFORMATIE, zac_group, fataledatum=fataledatum, taakdata=OPSCHORTEN
    )
    # ZAC 5.12 answers 409 msg.error.zaak.cannot.be.suspended.again.
    expect_status(again, HTTPStatus.FORBIDDEN, HTTPStatus.CONFLICT)
    assert read_zaak(zac, zac_url, str(zaak["uuid"]))["isOpgeschort"] is False


@ZAAK_LIFECYCLE
@THROWAWAY
@TAKEN_ZAAKTYPE
@pytest.mark.scenario("""
    Given a zaak in its intake in ZAC, opgeschort by the taak Aanvullende informatie
    When the behandelaar completes the taak without hervatten
    Then the zaak stays opgeschort, with its moved streefdatum and fatale datum
    And the behandelaar can still finish the intake as ontvankelijk
""")
def test_aanvullende_informatie_without_hervatten_keeps_the_zaak_opgeschort(
    zac: requests.Session,
    urls: dict[str, str],
    zac_taken_zaak: Callable[[], JsonObject],
    start_taak: Callable[..., JsonObject],
) -> None:
    """zaakHervatten false leaves the opschorting; INTAKE_AFRONDEN then gives status In behandeling."""
    zac_url = urls["zac"]
    zaak = zac_taken_zaak()
    fataledatum = (date.today() + timedelta(days=SUSPENSION_DAYS)).isoformat()  # noqa: DTZ011  # ZAC's local date
    taak = start_taak(zaak, fataledatum=fataledatum, taakdata=OPSCHORTEN)
    complete_task(zac, zac_url, taak, {"zaakHervatten": "false"})
    opgeschort = read_zaak(zac, zac_url, str(zaak["uuid"]))
    assert (opgeschort["isOpgeschort"], _dates(opgeschort)) == (True, moved_dates(zaak, SUSPENSION_DAYS))
    afronden_intake(zac, zac_url, zaak)
    assert zaak_status(zac, zac_url, zaak) == "In behandeling"


@ZAAK_LIFECYCLE
@THROWAWAY
@TAKEN_ZAAKTYPE
@pytest.mark.parametrize("taak_dagen", [VERLENGING_DAYS, 0], ids=["met-taken", "zonder-taken"])
@pytest.mark.scenario("""
    Given a zaak in ZAC with an open taak Aanvullende informatie with a fatale datum
    When the behandelaar verlengt the zaak, with or without the fatale datum of its open taken
    Then the zaak's streefdatum and fatale datum move by the verlenging
    And the taak's fatale datum moves by the verlenging only when the open taken are verlengd too
""")
def test_verlengen_moves_the_fatale_datum_of_open_taken_when_asked(
    zac: requests.Session,
    urls: dict[str, str],
    zac_taken_zaak: Callable[[], JsonObject],
    start_taak: Callable[..., JsonObject],
    taak_dagen: int,
) -> None:
    """takenVerlengen moves the open taak's fataledatum by duurDagen; without it the taak keeps its date."""
    zac_url = urls["zac"]
    zaak = zac_taken_zaak()
    fataledatum = date.today() + timedelta(days=SUSPENSION_DAYS)  # noqa: DTZ011  # ZAC's local date
    taak = start_taak(zaak, fataledatum=fataledatum.isoformat())
    verlengd = verlengen(zac, zac_url, zaak, VERLENGING_DAYS, takenVerlengen=taak_dagen > 0)
    expect_status(verlengd, HTTPStatus.OK)
    assert _dates(read_zaak(zac, zac_url, str(zaak["uuid"]))) == moved_dates(zaak, VERLENGING_DAYS)
    moved = fataledatum + timedelta(days=taak_dagen)
    assert read_taak(zac, zac_url, str(taak["id"]))["fataledatum"] == moved.isoformat()


@ZAC_TEAM
@THROWAWAY
@TAKEN_ZAAKTYPE
@pytest.mark.scenario("""
    Given a zaak in its intake in ZAC, whose taak Aanvullende informatie has no doorlooptijd
    When the behandelaar starts Aanvullende informatie with opschorten but without a fatale datum
    Then the taak has no fatale datum
    And the zaak is not opgeschort and keeps its streefdatum and fatale datum
""")
def test_opschorten_without_a_taak_fatale_datum_leaves_the_zaak_running(
    zac: requests.Session,
    urls: dict[str, str],
    zac_taken_zaak: Callable[[], JsonObject],
    zac_taken_zaaktype: JsonObject,
    zac_group: str,
) -> None:
    """ZAC suspends for the days until the taak's fatale datum; without one it ignores zaakOpschorten."""
    assert _human_task_parameters(zac_taken_zaaktype, "AANVULLENDE_INFORMATIE").get("doorlooptijd") is None
    zaak = zac_taken_zaak()
    taak = started_taak(
        zac, urls["zac"], zaak, AANVULLENDE_INFORMATIE, (zac_group, ADMIN.username), taakdata=OPSCHORTEN
    )
    assert taak.get("fataledatum") is None
    lopend = read_zaak(zac, urls["zac"], str(zaak["uuid"]))
    assert (lopend["isOpgeschort"], _dates(lopend)) == (False, _dates(zaak))


@ZAC_TEAM
@THROWAWAY
@TAKEN_ZAAKTYPE
@pytest.mark.scenario("""
    Given a zaak in ZAC
    When the behandelaar starts the taak Aanvullende informatie without a group
    Then ZAC refuses it, and the zaak has no taak
""")
def test_taak_needs_a_group(
    zac: requests.Session,
    urls: dict[str, str],
    zac_taken_zaak: Callable[[], JsonObject],
) -> None:
    """RESTHumanTaskData's groep is the one field ZAC's backend requires; the forms' other required fields are UI only."""
    zaak = zac_taken_zaak()
    refused = zac_taken.start_human_task(zac, urls["zac"], zaak, AANVULLENDE_INFORMATIE, None)
    expect_status(refused, HTTPStatus.BAD_REQUEST)
    assert zaak_taken(zac, urls["zac"], str(zaak["uuid"])) == []


def _acties(zac: requests.Session, zac_url: str, zaak: JsonObject) -> set[str]:
    """The CMMN user events ZAC offers on the zaak now."""
    offered = user_events_offered(zac, zac_url, str(zaak["uuid"]))
    return set(strings([item.get("userEventListenerActie") for item in offered]))


def _document(zac: requests.Session, zac_url: str, zaak: JsonObject, document: JsonObject) -> JsonObject:
    """ZAC's view of the zaak's document."""
    response = zac.get(zac_documents.document_url(zac_url, document), params={"zaak": str(zaak["uuid"])})
    return cast("JsonObject", expect_status(response, HTTPStatus.OK).json())


# Intermittent: 2 in 12 tries on minikube.
@pytest.mark.tc("ZAC-046")
@pytest.mark.xfail(
    strict=False,
    reason="[zac-16] ZAC 5.9.1 indexes a completed taak again when a zaak update is indexed at the same moment, so it "
    "stays in Mijn taken; not yet reported upstream",
)
@ZAC_TEAM
@THROWAWAY
@TAKEN_ZAAKTYPE
@pytest.mark.scenario("""
    Given a zaak in behandeling in ZAC, of a zaaktype with every human task on
    When the behandelaar starts Advies intern with a vraag and a toelichting
    Then the taak keeps both and is in Mijn taken, and the zaak cannot be afgehandeld
    When the behandelaar completes the taak with an advies
    Then the taak is afgerond with that advies and leaves Mijn taken
    And the zaak can be afgehandeld
""")
def test_open_advies_intern_holds_off_afhandelen(
    zac: requests.Session, urls: dict[str, str], behandeling: JsonObject, zac_group: str
) -> None:
    """ZAAK_AFHANDELEN waits until the open Advies intern is afgerond."""
    zac_url = urls["zac"]
    taak = started_taak(
        zac,
        zac_url,
        behandeling,
        ADVIES_INTERN,
        (zac_group, ADMIN.username),
        toelichting=TOELICHTING,
        taakdata={"vraag": VRAAG},
    )
    assert (taak.get("toelichting"), section(taak, "taakdata").get("vraag")) == (TOELICHTING, VRAAG)
    assert "ZAAK_AFHANDELEN" not in _acties(zac, zac_url, behandeling)
    wait_until(
        lambda: is_taak_listed(zac, zac_url, taak, alleenMijnTaken=True),
        timeout=LIST_TIMEOUT,
        description=f"task {taak['id']} listed",
    )

    afgerond = complete_task(zac, zac_url, taak, {"advies": ADVIES})
    assert (afgerond.get("status"), section(afgerond, "taakdata").get("advies")) == ("AFGEROND", ADVIES)
    wait_until(
        lambda: not is_taak_listed(zac, zac_url, taak, alleenMijnTaken=True),
        timeout=LIST_TIMEOUT,
        description=f"task {taak['id']} gone",
    )
    assert "ZAAK_AFHANDELEN" in _acties(zac, zac_url, behandeling)


@pytest.mark.xfail(
    strict=True,
    raises=defects.DefectSymptomError,
    reason="[zac-57] ZAC 5.13.0 starts a human task switched off in the zaakafhandelparameters at a plan item id read"
    " before; only the list of plan items checks actief; not yet reported upstream",
)
@ZAC_TEAM
@THROWAWAY
@TAKEN_ZAAKTYPE
@pytest.mark.source(zac_app.MANUAL, "Taakgegevens: a taak switched off in the zaakafhandelparameters is not offered.")
@pytest.mark.scenario("""
    Given a zaak in behandeling in ZAC, of a zaaktype with every human task on
    Then ZAC offers the taken Goedkeuren, Advies intern, Advies extern and Document verzenden
    When the beheerder switches Document verzenden off for the zaaktype
    Then ZAC no longer offers Document verzenden on the zaak
    And ZAC refuses to start it from the offer the behandelaar read before
""")
def test_switched_off_taak_is_not_offered_or_started(  # the zaak, its zaaktype and the cleanup
    zac: requests.Session,
    urls: dict[str, str],
    zac_taken_zaaktype: JsonObject,
    behandeling: JsonObject,
    zac_group: str,
    registry: ResourceRegistry,
) -> None:
    """The stage In behandeling offers the active human tasks; a switched-off one is not started at its plan item."""
    zac_url = urls["zac"]

    def offered() -> dict[str, JsonObject]:
        return {str(item.get("naam")): item for item in human_tasks_offered(zac, zac_url, behandeling)}

    every = wait_until(
        lambda: offered() or None, timeout=LIST_TIMEOUT, description=f"human tasks on {behandeling['identificatie']}"
    )
    assert set(every) == {GOEDKEUREN, ADVIES_INTERN, ADVIES_EXTERN, DOCUMENT_VERZENDEN}
    uuid = str(section(zac_taken_zaaktype, "zaaktype")["uuid"])
    registry.add(f"human tasks of {uuid}", lambda: activate_human_tasks(zac, zac_url, uuid))
    activate_human_tasks(zac, zac_url, uuid, DOCUMENT_VERZENDEN_POST={"actief": False})
    assert set(offered()) == {GOEDKEUREN, ADVIES_INTERN, ADVIES_EXTERN}
    response = zac_taken.start_plan_item(zac, zac_url, every[DOCUMENT_VERZENDEN], zac_group)
    with defects.symptom():
        expect_status(response, HTTPStatus.BAD_REQUEST, HTTPStatus.FORBIDDEN, HTTPStatus.CONFLICT)


@pytest.mark.source(zac_app.POLICIES, "A raadpleger reads a zaak's taken but starts none.")
@THROWAWAY
@TAKEN_ZAAKTYPE
@pytest.mark.scenario("""
    Given a zaak in behandeling in ZAC, of a zaaktype with every human task on
    And a test user with only ZAC base role raadpleger on that zaaktype
    When the user starts the taak Advies intern
    Then ZAC refuses it with 403
""")
def test_raadpleger_cannot_start_a_taak(
    zac_as: Callable[[str], requests.Session], urls: dict[str, str], behandeling: JsonObject, zac_group: str
) -> None:
    """ZAC answers 403 when the raadpleger starts a human task it offers on the zaak."""
    refused = zac_taken.start_human_task(zac_as("raadpleger"), urls["zac"], behandeling, ADVIES_INTERN, zac_group)
    assert refused.status_code == HTTPStatus.FORBIDDEN, describe(refused)


# From this release ZAC offers the Advies values after one save in most runs (zac-12, #8006).
ADVIES_MOSTLY_AFTER_FIRST_SAVE = (5, 13, 0)


@ZAC_TEAM
@THROWAWAY
@TAKEN_ZAAKTYPE
@pytest.mark.scenario("""
    Given a zaaktype whose human tasks the beheerder switched on in one save
    When the behandelaar starts Advies intern on a zaak in behandeling
    Then the taak offers the values of the referentietabel Advies to choose from
""")
def test_advies_intern_offers_the_advies_referentietabel(  # fixtures
    request: pytest.FixtureRequest,
    podiumd_env: Environment,
    zac: requests.Session,
    urls: dict[str, str],
    behandeling: JsonObject,
    zac_group: str,
) -> None:
    """The taak's tabellen hold the values of the referentietabel the human task parameters name for field ADVIES."""
    workloads.expect_defect(
        request,
        podiumd_env,
        "zac",
        lambda _version: True,
        # Not strict from ZAC 5.13.0: 1 failure in 3 runs there (kees00, 2026-11-30); before, every run.
        strict=workloads.is_older_than(podiumd_env, "zac", ADVIES_MOSTLY_AFTER_FIRST_SAVE),
        reason="[zac-12] ZAC does not always store the referentietabel of human task parameters on their first save, "
        "so Advies intern offers no Advies values: every time before 5.13.0, sometimes on 5.13.0; not yet reported "
        "upstream",
    )
    zac_url = urls["zac"]
    taak = started_taak(
        zac, zac_url, behandeling, ADVIES_INTERN, (zac_group, ADMIN.username), taakdata={"vraag": VRAAG}
    )
    wanted = zac_beheer.referentietabel_values(zac_beheer.referentietabel(zac, zac_url, "ADVIES"))
    with defects.symptom():
        assert sorted(strings(section(taak, "tabellen").get("ADVIES"))) == sorted(wanted)


@pytest.mark.source(
    "ZAC src/e2e/bdd/@zaak/@cmmn/taak-afhandelen.feature", "A behandelaar starts and completes a Goedkeuren task."
)
@pytest.mark.tc("ZAC-046")
@ZAC_TEAM
@THROWAWAY
@TAKEN_ZAAKTYPE
@pytest.mark.scenario("""
    Given a zaak in behandeling in ZAC with a document
    When the behandelaar starts Goedkeuren with a vraag about the document, and saves it akkoord without afronden
    Then the taak keeps the choice, and the document is not yet ondertekend
    When the behandelaar completes it, ondertekenen the document
    Then the taak is afgerond and the document is ondertekend
    And a second Goedkeuren that ondertekent the same document cannot be completed
""")
def test_goedkeuren_signs_the_selected_document(
    zac: requests.Session,
    urls: dict[str, str],
    behandeling: JsonObject,
    zac_group: str,
    registry: ResourceRegistry,
) -> None:
    """Opslaan keeps Goedkeuren's taakdata unsigned; afronden signs the documents in ondertekenen, once only."""
    zac_url = urls["zac"]
    document = zac_documents.uploaded_document(zac, zac_url, behandeling, registry, suffix="pdf")
    vraag = {"vraag": VRAAG, "relevanteDocumenten": str(document["uuid"])}
    akkoord = {"ondertekenen": str(document["uuid"]), "goedkeuren": "goedkeuren.AKKOORD"}
    taak = started_taak(zac, zac_url, behandeling, GOEDKEUREN, (zac_group, ADMIN.username), taakdata=vraag)
    wijzig_taak(zac, zac_url, str(taak["id"]), taakdata={**section(taak, "taakdata"), **akkoord})
    taak = read_taak(zac, zac_url, str(taak["id"]))
    assert {key: section(taak, "taakdata").get(key) for key in akkoord} == akkoord
    assert "ONDERTEKEND" not in strings(_document(zac, zac_url, behandeling, document).get("indicaties"))
    assert complete_task(zac, zac_url, taak, akkoord).get("status") == "AFGEROND"
    assert "ONDERTEKEND" in strings(_document(zac, zac_url, behandeling, document).get("indicaties"))

    tweede = started_taak(zac, zac_url, behandeling, GOEDKEUREN, (zac_group, ADMIN.username), taakdata=vraag)
    expect_status(zac_taken.submit_task(zac, zac_url, tweede, akkoord), HTTPStatus.BAD_REQUEST)


@pytest.mark.tc("ZAC-039", "ZAC-046")
@ZAC_TEAM
@THROWAWAY
@TAKEN_ZAAKTYPE
@pytest.mark.scenario("""
    Given a zaak in behandeling in ZAC with a definitief PDF
    When the behandelaar starts Document verzenden for the PDF
    And completes the taak with yesterday as verzenddatum
    Then the document has yesterday as verzenddatum and shows as verzonden
""")
def test_document_verzenden_records_the_verzenddatum(
    zac: requests.Session,
    urls: dict[str, str],
    behandeling: JsonObject,
    zac_group: str,
    registry: ResourceRegistry,
) -> None:
    """Completing Document verzenden sets the verzenddatum of the documents in taakdata documentenVerzendenPost."""
    zac_url = urls["zac"]
    document = zac_documents.uploaded_document(zac, zac_url, behandeling, registry, suffix="pdf")
    taakdata = {"documentenVerzendenPost": str(document["uuid"]), "toelichting": TOELICHTING}
    taak = started_taak(zac, zac_url, behandeling, DOCUMENT_VERZENDEN, (zac_group, ADMIN.username), taakdata=taakdata)
    gisteren = date.today() - timedelta(days=1)  # noqa: DTZ011  # ZAC's local date
    # ZAC parses the verzenddatum its UI sends: a date and time with offset.
    afgerond = complete_task(zac, zac_url, taak, {"verzenddatum": f"{gisteren}T12:00:00+01:00"})
    assert afgerond.get("status") == "AFGEROND"
    verzonden = _document(zac, zac_url, behandeling, document)
    assert verzonden.get("verzenddatum") == gisteren.isoformat()
    assert "VERZONDEN" in strings(verzonden.get("indicaties"))


@ZAC_TEAM
@THROWAWAY
@TAKEN_ZAAKTYPE
@pytest.mark.scenario("""
    Given a zaak in behandeling in ZAC, whose taak Goedkeuren takes longer than the zaak has left
    When the behandelaar starts Goedkeuren with a fatale datum after the zaak's
    Then ZAC refuses it
    When the behandelaar starts Goedkeuren without a fatale datum
    Then the taak's fatale datum is the zaak's
""")
def test_taak_fatale_datum_stays_within_the_zaaks(
    zac: requests.Session,
    urls: dict[str, str],
    behandeling: JsonObject,
    zac_group: str,
    zac_taken_zaaktype: JsonObject,
) -> None:
    """A later fatale datum is refused; the doorlooptijd of the human task parameters is capped at the zaak's."""
    zac_url = urls["zac"]
    einde = date.fromisoformat(str(behandeling["uiterlijkeEinddatumAfdoening"]))
    goedkeuren = _human_task_parameters(zac_taken_zaaktype, "GOEDKEUREN")
    assert date.today() + timedelta(days=int(str(goedkeuren["doorlooptijd"]))) > einde  # noqa: DTZ011  # a local date
    later = (einde + timedelta(days=1)).isoformat()
    refused = zac_taken.start_human_task(zac, zac_url, behandeling, GOEDKEUREN, zac_group, fataledatum=later)
    expect_status(refused, HTTPStatus.BAD_REQUEST)
    taak = started_taak(zac, zac_url, behandeling, GOEDKEUREN, (zac_group, ADMIN.username), taakdata={"vraag": VRAAG})
    assert taak.get("fataledatum") == einde.isoformat()


@ZAC_TEAM
@THROWAWAY
@TAKEN_ZAAKTYPE
@pytest.mark.scenario("""
    Given the zaaktype gives the taak Aanvullende informatie a groep and a doorlooptijd of five days
    When the behandelaar opens the form to start Aanvullende informatie on a new zaak
    Then the form offers that groep and a fatale datum five days from today
    When the behandelaar starts it with that groep and no fatale datum
    Then the taak has that groep and a fatale datum five days from today
""")
def test_zaaktype_gives_aanvullende_informatie_its_groep_and_doorlooptijd(
    zac: requests.Session,
    urls: dict[str, str],
    zac_taken_zaaktype: JsonObject,
    zac_taken_zaak: Callable[[], JsonObject],
    zac_group: str,
    registry: ResourceRegistry,
) -> None:
    """humanTaskParameters defaultGroepId and doorlooptijd give the plan item's groepId and fataleDatum and the taak's."""
    zac_url = urls["zac"]
    uuid = str(section(zac_taken_zaaktype, "zaaktype")["uuid"])
    before = _human_task_parameters(zac_taken_zaaktype, "AANVULLENDE_INFORMATIE")
    restore = {field: before.get(field) for field in ("defaultGroepId", "doorlooptijd")}
    registry.add(
        f"taakgegevens of {uuid}", lambda: activate_human_tasks(zac, zac_url, uuid, AANVULLENDE_INFORMATIE=restore)
    )
    taakgegevens = {"defaultGroepId": zac_group, "doorlooptijd": DOORLOOPTIJD}
    activate_human_tasks(zac, zac_url, uuid, AANVULLENDE_INFORMATIE=taakgegevens)
    zaak = zac_taken_zaak()
    fataal = doorlooptijd_end(DOORLOOPTIJD)
    plan_item = zac_taken.offered_plan_item(zac, zac_url, zaak, AANVULLENDE_INFORMATIE)
    assert (plan_item.get("groepId"), plan_item.get("fataleDatum")) == (zac_group, fataal)
    response = zac_taken.start_plan_item(zac, zac_url, plan_item, str(plan_item["groepId"]))
    expect_status(response, HTTPStatus.OK, HTTPStatus.NO_CONTENT)
    taak = open_task(zac, zac_url, str(zaak["uuid"]), AANVULLENDE_INFORMATIE)
    assert (section(taak, "groep").get("id"), taak.get("fataledatum")) == (zac_group, fataal)
