"""Open Archiefbeheer: the destruction of a vernietigingslijst of the test's own zaak, also one ZAC closed, and
the short procedure.

Ported from TA regression 170 and 171. The destruction and the short procedure change OAB's global ArchiveConfig, so
these tests are destructive (tier chaos) and run on one worker.
"""

from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from podiumd_tests import oab as oab_app
from podiumd_tests.auth.keycloak_admin import user_email
from podiumd_tests.bootstrap import bpmn
from podiumd_tests.bootstrap.names import PREFIX
from podiumd_tests.bootstrap.names import PRODUCTAANVRAAG_OBJECTTYPE
from podiumd_tests.bootstrap.names import TEST_ZAAKTYPE
from podiumd_tests.bootstrap.steps import ADMIN
from podiumd_tests.defects import DefectSymptomError
from podiumd_tests.defects import symptom
from podiumd_tests.mailpit import received
from podiumd_tests.oab import cache_for_test
from podiumd_tests.oab import destroy
from podiumd_tests.oab import due_date
from podiumd_tests.oab import list_detail
from podiumd_tests.oab import list_status
from podiumd_tests.oab import new_list
from podiumd_tests.oab import ready_to_delete
from podiumd_tests.oab import report_config
from podiumd_tests.oab import review
from podiumd_tests.oab import run_destruction
from podiumd_tests.oab import waiting_period_days
from podiumd_tests.responses import REFUSED
from podiumd_tests.responses import expect_status
from podiumd_tests.seed import objecten as objecten_seed
from podiumd_tests.seed import openklant as klanten
from podiumd_tests.seed.openzaak import DELETE_WITH_RESULTAAT_FIXED
from podiumd_tests.seed.openzaak import DOCUMENTEN
from podiumd_tests.seed.openzaak import ZAKEN
from podiumd_tests.seed.openzaak import link_besluit_document
from podiumd_tests.seed.openzaak import make_besluit
from podiumd_tests.seed.openzaak import make_document
from podiumd_tests.seed.openzaak import today
from podiumd_tests.sources import regressietestscript
from podiumd_tests.workloads import expect_defect
from podiumd_tests.zac import heropenen
from podiumd_tests.zac_documents import uploaded_document
from podiumd_tests.zac_search import wait_unlisted
from podiumd_tests.zac_taken import complete_task
from podiumd_tests.zac_taken import open_task

if TYPE_CHECKING:
    from collections.abc import Callable

    import requests

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.openzaak import ZaaktypeParts
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [
    pytest.mark.component,
    pytest.mark.flow("archiefvernietiging"),
    pytest.mark.cluster,
    pytest.mark.requires("openarchiefbeheer", "openzaak", "cluster"),
]

REG_170 = pytest.mark.source(
    "TA regression/170-oab-destruction-execute.spec.ts",
    "OAB's record manager starts the destruction, after which a report is made.",
)
REG_171 = pytest.mark.source(
    "TA regression/171-oab-short-procedure.spec.ts",
    "OAB's short procedure: the full process with the archivist skipped.",
)
MANUAL = "upstream maykinmedia/open-archiefbeheer backend/docs/manual"


@pytest.mark.tc("ABC-024")
@REG_170
@pytest.mark.scenario("""
    Given a vernietigingslijst that the reviewer and the archivist accepted
    When the record manager starts the destruction
    Then the destruction is planned after today, or today when the environment's waiting period is 0 days
    When the record manager aborts the destruction
    Then the list is new again
""")
def test_destruction_waits_and_can_be_aborted(
    oab: Callable[[str], requests.Session],
    api: str,
    zaak: JsonObject,
    registry: ResourceRegistry,
    podiumd_env: Environment,
) -> None:
    """Started destruction is planned after the waiting period, and aborting returns the list (TA reg-170 ABC-034)."""
    lijst = ready_to_delete(oab, api, zaak, registry)
    planned = oab_app.queue(oab, api, lijst).get("plannedDestructionDate")
    assert planned
    if waiting_period_days(podiumd_env) > 0:
        assert str(planned) > today()
    else:
        assert str(planned) >= today()
    abort = {"comment": "podiumd-tests"}
    expect_status(oab("recordmanager").post(f"{api}/destruction-lists/{lijst}/abort/", json=abort), HTTPStatus.OK)
    assert list_status(oab, api, lijst) == "new"


@pytest.fixture(name="destruction_fails_before_1_31")
def fixture_destruction_fails_before_1_31(request: pytest.FixtureRequest, podiumd_env: Environment) -> None:
    """Expect the destruction to fail on Open Zaak before 1.31.0."""
    expect_defect(
        request,
        podiumd_env,
        "openzaak",
        lambda version: version < DELETE_WITH_RESULTAAT_FIXED,
        reason="[open-archiefbeheer-4] Open Zaak before 1.31.0 answers 500 on DELETE of a zaak with a resultaat although"
        " it deletes it (test_closed_zaak_delete_answers_204); Open Archiefbeheer marks the item failed, so the list"
        " never reaches deleted and files no report; open-zaak#2484, fixed in Open Zaak 1.31.0",
    )


# Columns of the report's sheet "Deleted zaken": the metadata OAB keeps of a destroyed zaak.
REPORT_COLUMNS = ("Zaak Identificatie", "Zaaktype Identificatie", "Resultaat", "Zaak Startdatum", "Zaak Einddatum")


# Also takes a failed destruction (open-archiefbeheer-4, -15); the short-procedure test marks those.
@pytest.mark.xfail(
    strict=True,
    raises=DefectSymptomError,
    reason="[open-archiefbeheer-13] Open Archiefbeheer 2.0.0 creates the report zaak blijvend_bewaren, but Open Zaak"
    " 1.31.1 takes the configured resultaattype's archiefnominatie when the eindstatus is set (vernietigen here); not"
    " yet reported upstream",
)
@pytest.mark.destructive
@pytest.mark.usefixtures("destruction_fails_before_1_31")
@pytest.mark.tc("ABC-032", "ABC-033")
@REG_170
@pytest.mark.source(
    f"{MANUAL}/3-administrator/3.4-vernietigingsrapport-configureren.rst",
    "The destruction report is a zaak with the configured resultaat, status and informatieobjecttype, always kept"
    " (archiefnominatie blijvend bewaren).",
)
@pytest.mark.scenario("""
    Given a vernietigingslijst of one closed zaak that the reviewer and the archivist accepted
    When the record manager starts the destruction and it runs
    Then the destruction succeeds
    And the list is deleted
    And the zaak is gone from Open Zaak
    And the destruction report names the zaak with its metadata columns
    And the report is a zaak with the configured resultaat, status and document type
    And the report zaak is to be kept forever
""")
def test_destruction_deletes_the_zaak_and_leaves_a_report(
    podiumd_env: Environment,
    oab: Callable[[str], requests.Session],
    api: str,
    openzaak: ApiClient,
    zaak: JsonObject,
    parts: ZaaktypeParts,
    registry: ResourceRegistry,
    oab_config: Callable[..., None],
) -> None:
    """The destruction deletes the zaak in Open Zaak; the report keeps its metadata in a zaak of the configured types.

    The report zaak has archiefnominatie blijvend_bewaren.
    """
    config = report_config(parts)
    oab_config("ArchiveConfig", **config)
    lijst = ready_to_delete(oab, api, zaak, registry)
    with symptom():
        report = destroy(podiumd_env, oab, api, lijst, openzaak=openzaak, parts=parts, registry=registry)
    openzaak.request("GET", str(zaak["url"]), HTTPStatus.NOT_FOUND)
    assert str(zaak["identificatie"]) in report
    assert [c for c in REPORT_COLUMNS if c not in report] == []
    rapporten = oab_app.report_zaken(openzaak, parts, str(list_detail(oab, api, lijst)["name"]))
    expected = {
        "resultaattype": config["resultaattype"],
        "statustype": config["statustype"],
        "informatieobjecttypen": [config["informatieobjecttype"]],
    }
    assert [_report_types(openzaak, rapport) for rapport in rapporten] == [expected]
    with symptom():
        assert [rapport.get("archiefnominatie") for rapport in rapporten] == ["blijvend_bewaren"]


def _report_types(openzaak: ApiClient, rapport: JsonObject) -> dict[str, object]:
    """The types of the report zaak's resultaat, status and documents."""
    documenten = openzaak.list(f"{ZAKEN}/zaakinformatieobjecten", {"zaak": str(rapport["url"])})
    return {
        "resultaattype": openzaak.get(str(rapport["resultaat"])).get("resultaattype"),
        "statustype": openzaak.get(str(rapport["status"])).get("statustype"),
        "informatieobjecttypen": [
            openzaak.get(str(d["informatieobject"])).get("informatieobjecttype") for d in documenten
        ],
    }


@pytest.mark.destructive
@pytest.mark.requires("objecten")
@pytest.mark.source(
    "podiumd-tests",
    "Destroying a zaak also deletes its productaanvraag in Objecten, which needs OAB's token to write that objecttype.",
)
@pytest.mark.scenario("""
    Given a closed zaak linked to a productaanvraag in Objecten
    And a vernietigingslijst of the zaak that the reviewer and the archivist accepted
    When the destruction runs
    Then the productaanvraag is gone from Objecten
""")
def test_destruction_deletes_the_productaanvraag_of_the_zaak(
    podiumd_env: Environment,
    oab: Callable[[str], requests.Session],
    api: str,
    openzaak: ApiClient,
    objecten: ApiClient,
    zaak: JsonObject,
    registry: ResourceRegistry,
) -> None:
    """OAB deletes the productaanvraag object linked to the zaak before it deletes the zaak itself."""
    kenmerk = registry.tagged("oab-productaanvraag")
    aanvraag = objecten_seed.make_productaanvraag(
        objecten, registry, objecten_seed.objecttype_url(podiumd_env, PRODUCTAANVRAAG_OBJECTTYPE), kenmerk, kenmerk
    )
    link = {
        "zaak": zaak["url"],
        "object": aanvraag["url"],
        "objectType": "overige",
        "objectTypeOverige": "productaanvraag",
    }
    zaakobject = openzaak.post(f"{ZAKEN}/zaakobjecten", link)
    registry.add("zaakobject", lambda: openzaak.delete(str(zaakobject["url"])))
    # The list itself may fail on the zaak (open-archiefbeheer-4); the objects go first.
    run_destruction(podiumd_env, oab, api, ready_to_delete(oab, api, zaak, registry))
    objecten.request("GET", str(aanvraag["url"]), HTTPStatus.NOT_FOUND)


def _is_in(client: ApiClient, url: str) -> bool:
    return client.request("GET", url, HTTPStatus.OK, HTTPStatus.NOT_FOUND).status_code == HTTPStatus.OK


@pytest.mark.xfail(
    strict=True,
    raises=DefectSymptomError,
    reason="[open-archiefbeheer-12] Open Archiefbeheer 2.0.0 deletes only onderwerpobjecten a zaakobject points to;"
    " Open Zaak 1.31.1 in PodiumD refuses such a zaakobject (no credentials for Open Klant), so the onderwerpobject"
    " of a destroyed zaak stays; not yet reported upstream",
)
@pytest.mark.destructive
@pytest.mark.requires("openklant")
@pytest.mark.source(
    "podiumd-tests",
    "A klantcontact about a zaak is a record of the KCC; destroying the zaak in Open Archiefbeheer must not delete it.",
)
@pytest.mark.source(
    "upstream maykinmedia/open-archiefbeheer"
    " backend/src/openarchiefbeheer/external_registers/contrib/openklant/plugin.py",
    "Destroying a zaak deletes the onderwerpobjecten in Open Klant that point to it, not their klantcontact.",
)
@pytest.mark.scenario("""
    Given a closed zaak with a klantcontact about it in Open Klant, as KISS records it
    And a vernietigingslijst of the zaak that the reviewer and the archivist accepted
    When the destruction runs
    Then the zaak is gone from Open Zaak
    And the klantcontact is still in Open Klant
    And the onderwerpobject that linked it to the zaak is gone
""")
def test_destruction_keeps_the_klantcontact_about_the_zaak(
    podiumd_env: Environment,
    oab: Callable[[str], requests.Session],
    api: str,
    openzaak: ApiClient,
    openklant: ApiClient,
    zaak: JsonObject,
    registry: ResourceRegistry,
) -> None:
    """Open Archiefbeheer deletes the zaak and its onderwerpobject, and leaves the klantcontact in Open Klant."""
    klantcontact = klanten.make_klantcontact(openklant, registry)
    onderwerpobject = klanten.make_onderwerpobject(openklant, registry, klantcontact, str(zaak["uuid"]))
    run_destruction(podiumd_env, oab, api, ready_to_delete(oab, api, zaak, registry))
    assert (_is_in(openzaak, str(zaak["url"])), _is_in(openklant, str(klantcontact["url"]))) == (False, True)
    with symptom():
        assert not _is_in(openklant, str(onderwerpobject["url"]))


@pytest.mark.destructive
@pytest.mark.source(
    f"{MANUAL}/1-record-manager/1.7-vernietigingslijst-vernietigen.rst",
    "A zaak is destroyed only once its archiefactiedatum has passed.",
)
@pytest.mark.scenario("""
    Given a closed zaak whose archiefactiedatum is tomorrow
    And a vernietigingslijst of the zaak that the reviewer and the archivist accepted
    When the record manager starts the destruction and it runs at once
    Then the destruction fails, or is refused where the waiting period is 0 days
    And the zaak is still in Open Zaak
""")
def test_zaak_not_yet_due_is_not_destroyed(
    podiumd_env: Environment,
    oab: Callable[[str], requests.Session],
    api: str,
    openzaak: ApiClient,
    closed_zaak: Callable[..., JsonObject],
    registry: ResourceRegistry,
) -> None:
    """OAB refuses to plan, or fails to destroy, a zaak whose archiefactiedatum has not passed."""
    zaak = closed_zaak(archiefactiedatum=due_date(days=1))
    lijst = ready_to_delete(oab, api, zaak, registry)
    if waiting_period_days(podiumd_env) > 0:
        assert run_destruction(podiumd_env, oab, api, lijst) == "failed"
    else:
        started = oab("recordmanager").post(f"{api}/destruction-lists/{lijst}/queue_destruction/", json={})
        expect_status(started, HTTPStatus.BAD_REQUEST)
    assert _is_in(openzaak, str(zaak["url"]))


@pytest.mark.destructive
@pytest.mark.source(
    "upstream maykinmedia/open-archiefbeheer backend/src/openarchiefbeheer/destruction/destruction_logic.py",
    "Before the zaak, OAB deletes the zaak's besluiten, their besluitinformatieobjecten and the documents they link.",
)
@pytest.mark.scenario("""
    Given a closed zaak with a besluit that has a document
    And a vernietigingslijst of the zaak that the reviewer and the archivist accepted
    When the destruction runs
    Then the besluit, its link to the document and the document are gone from Open Zaak
""")
def test_destruction_deletes_the_besluit_and_its_document(
    podiumd_env: Environment,
    oab: Callable[[str], requests.Session],
    api: str,
    openzaak: ApiClient,
    zaak: JsonObject,
    parts: ZaaktypeParts,
    registry: ResourceRegistry,
) -> None:
    """OAB deletes the zaak's besluit with its besluitinformatieobject and the document it links."""
    besluit = make_besluit(openzaak, registry, parts.besluittype, zaak=zaak["url"])
    document = make_document(openzaak, registry, parts.informatieobjecttype)
    link = link_besluit_document(openzaak, registry, besluit, document)
    # The list itself may fail on the zaak (open-archiefbeheer-4); the besluiten go first.
    run_destruction(podiumd_env, oab, api, ready_to_delete(oab, api, zaak, registry))
    left = [url for url in (besluit["url"], link["url"], document["url"]) if _is_in(openzaak, str(url))]
    assert left == []


@pytest.mark.destructive
@pytest.mark.tc("ABC-034", "ABC-035")
@pytest.mark.source(
    "draaiboek ABC-034", "A functioneel beheerder chooses in OAB's settings which zaaktypen take the short procedure."
)
@pytest.mark.scenario("""
    When the record manager sets which zaaktypen take the short procedure
    Then Open Archiefbeheer refuses the change
    When the functioneel beheerder sets the test zaaktype to take the short procedure
    Then the record manager sees that setting
""")
def test_beheerder_sets_the_short_procedure_zaaktypen(
    oab: Callable[[str], requests.Session], api: str, registry: ResourceRegistry
) -> None:
    """Only the functioneel beheerder changes which zaaktypen take the short procedure, and the choice is kept."""
    config = f"{api}/archive-config"
    old = expect_status(oab("beheerder").get(config), HTTPStatus.OK).json()["zaaktypesShortProcess"]
    registry.add(
        "short procedure zaaktypen",
        lambda: expect_status(oab("beheerder").patch(config, json={"zaaktypesShortProcess": old}), HTTPStatus.OK),
    )
    refused = oab("recordmanager").patch(config, json={"zaaktypesShortProcess": [TEST_ZAAKTYPE]})
    expect_status(refused, *REFUSED)
    expect_status(oab("beheerder").patch(config, json={"zaaktypesShortProcess": [TEST_ZAAKTYPE]}), HTTPStatus.OK)
    assert expect_status(oab("recordmanager").get(config), HTTPStatus.OK).json()["zaaktypesShortProcess"] == [
        TEST_ZAAKTYPE
    ]


@pytest.mark.destructive
@pytest.mark.tc("ABC-036", "ABC-038")
@REG_171
@pytest.mark.source(
    "draaiboek ABC-036",
    "Zaaktypen with the short procedure can only follow it; the route through the archivist is closed.",
)
@pytest.mark.scenario("""
    Given the test zaaktype takes the short procedure
    And a vernietigingslijst of a closed zaak of that zaaktype, ready for review
    When the reviewer accepts the list
    Then the list is ready to delete
    When the archivist reviews the list
    Then Open Archiefbeheer refuses the review
    And the list stays ready to delete
""")
def test_short_procedure_list_cannot_go_to_the_archivist(
    oab: Callable[[str], requests.Session],
    api: str,
    zaak: JsonObject,
    registry: ResourceRegistry,
    oab_config: Callable[..., None],
) -> None:
    """With the short procedure, the reviewer's acceptance makes the list ready to delete; the archivist cannot review it."""
    oab_config("ArchiveConfig", zaaktypes_short_process=[TEST_ZAAKTYPE])
    lijst = new_list(oab, api, zaak, registry)
    review(oab, api, "reviewer", lijst, decision="accepted")
    assert list_status(oab, api, lijst) == "ready_to_delete"
    body = {"destructionList": lijst, "listFeedback": "podiumd-tests", "decision": "accepted"}
    response = oab("archivist").post(f"{api}/destruction-list-reviews/", json=body)
    expect_status(response, HTTPStatus.FORBIDDEN, HTTPStatus.BAD_REQUEST)
    assert list_status(oab, api, lijst) == "ready_to_delete"


@pytest.mark.destructive
@pytest.mark.usefixtures("destruction_fails_before_1_31", "audit_log_lags")
@pytest.mark.tc("ABC-039", "ABC-040", "ABC-041")
@pytest.mark.source(
    "draaiboek ABC-039",
    "After a short-procedure destruction a report is made that can be exported for the destruction statement.",
)
@pytest.mark.scenario("""
    Given the test zaaktype takes the short procedure
    And the reviewer accepted a vernietigingslijst of a closed zaak of that zaaktype
    When the destruction runs
    Then the destruction succeeds
    And the list is deleted
    And the destruction report names the zaak with its metadata columns
""")
def test_short_procedure_destruction_leaves_a_report(
    podiumd_env: Environment,
    oab: Callable[[str], requests.Session],
    api: str,
    openzaak: ApiClient,
    zaak: JsonObject,
    parts: ZaaktypeParts,
    registry: ResourceRegistry,
    oab_config: Callable[..., None],
) -> None:
    """After a short-procedure destruction the report lists the zaak with its metadata columns."""
    oab_config("ArchiveConfig", zaaktypes_short_process=[TEST_ZAAKTYPE], **report_config(parts))
    lijst = new_list(oab, api, zaak, registry)
    review(oab, api, "reviewer", lijst, decision="accepted")
    with symptom():
        report = destroy(podiumd_env, oab, api, lijst, openzaak=openzaak, parts=parts, registry=registry)
    assert str(zaak["identificatie"]) in report
    assert [c for c in REPORT_COLUMNS if c not in report] == []


ZAC_TEAM = pytest.mark.source(
    "podiumd-tests",
    "ZAC team's regression scenarios before PodiumD 4.10 (docs/research/zac-scenario-gaps.md, integraties-intake):"
    " a zaak handled in ZAC is destroyed with its documents through a vernietigingslijst, which mails its users; a"
    " reopened zaak is not.",
)
# A zaak of the BPMN test zaaktype through ZAC.
ZAC_ZAAK = pytest.mark.requires("zac", "pabc", "keycloak")


@pytest.fixture(name="zac_zaak_on_list")
def fixture_zac_zaak_on_list(
    podiumd_env: Environment,
    zac: requests.Session,
    urls: dict[str, str],
    bpmn_zaak: JsonObject,
    zac_group: str,
    openzaak: ApiClient,
    oab: Callable[[str], requests.Session],
    api: str,
    registry: ResourceRegistry,
) -> tuple[JsonObject, str, str]:
    """A BPMN zaak with a PDF, closed by its process in ZAC, due for destruction and on an accepted list.

    Returns the zaak in Open Zaak, its document's URL there and the list's uuid.
    """
    zac_url, uuid = urls["zac"], str(bpmn_zaak["uuid"])
    document = uploaded_document(zac, zac_url, bpmn_zaak, registry, suffix="pdf")
    bpmn.complete_intake(zac, zac_url, bpmn_zaak, (zac_group, ADMIN.username))
    for task, field in (
        (bpmn.SELECT, "ZAAK_Documenten_Ondertekenen_Selectie"),
        (bpmn.SIGN, "ZAAK_Documenten_Te_Ondertekenen"),
    ):
        complete_task(zac, zac_url, open_task(zac, zac_url, uuid, task), {field: []})
    complete_task(zac, zac_url, open_task(zac, zac_url, uuid, bpmn.SUMMARY), {})
    url = openzaak.url(f"{ZAKEN}/zaken/{uuid}")
    zaak = openzaak.request("PATCH", url, HTTPStatus.OK, json={"archiefactiedatum": due_date()}).json()
    if zaak.get("archiefnominatie") != "vernietigen":
        pytest.skip(
            f"zaak {zaak.get('identificatie')} has archiefnominatie {zaak.get('archiefnominatie')!r}, not vernietigen"
        )
    cache_for_test(podiumd_env, registry, [url])
    lijst = ready_to_delete(oab, api, zaak, registry)
    return zaak, openzaak.url(f"{DOCUMENTEN}/enkelvoudiginformatieobjecten/{document['uuid']}"), lijst


@pytest.mark.xfail(
    strict=True,
    raises=DefectSymptomError,
    reason="[open-archiefbeheer-8] Open Archiefbeheer 2.0.0 keeps the documents of a destroyed zaak (resource_type "
    "enkelvoudiginformatieobject vs enkelvoudiginformatieobjecten); fixed on main (open-archiefbeheer#1124), not released",
)
@pytest.mark.destructive
@ZAC_ZAAK
# ZAC drops the zaak from its search on Open Notificaties' notification.
@pytest.mark.requires("opennotificaties")
@ZAC_TEAM
@pytest.mark.scenario("""
    Given a zaak with a document that ZAC closed, due for destruction
    And a vernietigingslijst of the zaak that the reviewer and the archivist accepted
    When the destruction runs
    Then the zaak is gone from Open Zaak
    And ZAC's search no longer finds it, and ZAC answers not found for its zaak page
    And the document is gone from Open Zaak
""")
def test_destruction_deletes_a_zac_zaak_and_its_document(  # OAB, Open Zaak and ZAC
    podiumd_env: Environment,
    oab: Callable[[str], requests.Session],
    api: str,
    openzaak: ApiClient,
    zac: requests.Session,
    urls: dict[str, str],
    zac_zaak_on_list: tuple[JsonObject, str, str],
) -> None:
    """OAB deletes the documents of the zaak, then the zaak; ZAC drops the zaak."""
    zaak, document, lijst = zac_zaak_on_list
    run_destruction(podiumd_env, oab, api, lijst)
    assert not _is_in(openzaak, str(zaak["url"]))
    wait_unlisted(zac, urls["zac"], zaak)
    expect_status(zac.get(f"{urls['zac']}/rest/zaken/zaak/{zaak['uuid']}"), HTTPStatus.NOT_FOUND)
    with symptom():
        assert not _is_in(openzaak, document)


@pytest.mark.xfail(
    strict=True,
    reason="[open-archiefbeheer-9] Open Archiefbeheer 2.0.0 destroys a zaak reopened after its list was accepted: it "
    "checks only its cached archiefactiedatum; not yet reported upstream",
)
@pytest.mark.destructive
@ZAC_ZAAK
@ZAC_TEAM
@pytest.mark.scenario("""
    Given a zaak with a document that ZAC closed, due for destruction
    And a vernietigingslijst of the zaak that the reviewer and the archivist accepted
    When the behandelaar reopens the zaak in ZAC
    And the destruction runs
    Then the zaak and its document are still in Open Zaak
""")
def test_zaak_reopened_in_zac_is_not_destroyed(
    podiumd_env: Environment,
    zac: requests.Session,
    urls: dict[str, str],
    bpmn_zaak: JsonObject,
    oab: Callable[[str], requests.Session],
    api: str,
    openzaak: ApiClient,
    zac_zaak_on_list: tuple[JsonObject, str, str],
) -> None:
    """Reopening clears the zaak's archiefnominatie and archiefactiedatum in Open Zaak, so the zaak is not due."""
    zaak, document, lijst = zac_zaak_on_list
    expect_status(heropenen(zac, urls["zac"], bpmn_zaak), HTTPStatus.OK)
    run_destruction(podiumd_env, oab, api, lijst)
    assert (_is_in(openzaak, document), _is_in(openzaak, str(zaak["url"]))) == (True, True)


# OAB's mails per event: (EmailConfig field prefix, the user who gets it), in the order of the flow.
MAILS = (("review_required", "reviewer"), ("co_review_request", "coreviewer"), ("changes_requested", "recordmanager"))
MAIL_TIMEOUT = 60


@pytest.mark.destructive
@pytest.mark.requires("mailpit")
@ZAC_TEAM
@pytest.mark.source(regressietestscript("ABC"), "De beoordelaar kan een medebeoordelaar kiezen")
@pytest.mark.scenario("""
    Given Open Archiefbeheer has mails for a list to review, a co-review request and changes requested
    When the record manager makes a vernietigingslijst ready to review
    Then the reviewer gets the mail naming the list
    When the reviewer assigns a co-reviewer
    Then the co-reviewer gets the mail naming the list
    When the reviewer rejects the list
    Then the record manager gets the mail naming the list
""")
def test_reviewer_and_record_manager_get_their_mails(  # OAB, its config and Mailpit
    oab: Callable[[str], requests.Session],
    api: str,
    zaak: JsonObject,
    registry: ResourceRegistry,
    oab_config: Callable[..., None],
    mailpit: ApiClient,
) -> None:
    """OAB mails the reviewer when a list is ready to review, the co-reviewer when assigned, the author on changes."""
    subjects = {event: registry.tagged(f"oab-{event}") for event, _ in MAILS}
    fields = {
        f"{part}_{event}{suffix}": value
        for event, subject in subjects.items()
        for part, suffix, value in (
            ("subject", "", subject),
            ("body", "_text", "{{ list_name }}"),
            ("body", "_html", "<p>{{ list_name }}</p>"),
        )
    }
    oab_config("EmailConfig", **fields)
    lijst = new_list(oab, api, zaak, registry)
    naam = str(list_detail(oab, api, lijst)["name"])
    proposals = [{"zaakUrl": zaak["url"], "feedback": "bewaren"}]
    for event, role in MAILS:
        if event == "co_review_request":
            oab_app.assign_coreviewer(oab, api, lijst, "reviewer")
        if event == "changes_requested":
            review(oab, api, "reviewer", lijst, decision="rejected", zakenReviews=proposals)
        to = user_email(f"{PREFIX}-{role}")
        assert naam in received(mailpit, registry, timeout=MAIL_TIMEOUT, to=to, subject=subjects[event])
