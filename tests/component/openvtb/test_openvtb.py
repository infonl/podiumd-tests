"""Open VTB: verzoeken, taken and berichten through its APIs with the suite's own token."""

from __future__ import annotations

from datetime import UTC
from datetime import datetime
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from podiumd_tests.defects import DefectSymptomError
from podiumd_tests.defects import symptom
from podiumd_tests.json_data import differences
from podiumd_tests.json_data import section
from podiumd_tests.mock_server import Callback
from podiumd_tests.mock_server import cloudevent
from podiumd_tests.responses import invalid_codes
from podiumd_tests.responses import invalid_names
from podiumd_tests.seed.openklant import random_bsn
from podiumd_tests.seed.opennotificaties import make_cloudevent_abonnement
from podiumd_tests.seed.openvtb import AANVRAAG_SCHEMA
from podiumd_tests.seed.openvtb import BERICHT_EVENTS
from podiumd_tests.seed.openvtb import PROFILE_FIELDS
from podiumd_tests.seed.openvtb import PUBLISH_TASK
from podiumd_tests.seed.openvtb import TAAK_DETAILS
from podiumd_tests.seed.openvtb import TAAK_EVENTS
from podiumd_tests.seed.openvtb import TAAK_EVENTS_TASK
from podiumd_tests.seed.openvtb import bericht_body
from podiumd_tests.seed.openvtb import due_berichten
from podiumd_tests.seed.openvtb import enabled_schedules
from podiumd_tests.seed.openvtb import expire_taak
from podiumd_tests.seed.openvtb import make_bericht
from podiumd_tests.seed.openvtb import make_taak
from podiumd_tests.seed.openvtb import make_verzoek
from podiumd_tests.seed.openvtb import make_verzoektype
from podiumd_tests.seed.openvtb import missing_celery
from podiumd_tests.seed.openvtb import page_statuses
from podiumd_tests.seed.openvtb import publish_bericht
from podiumd_tests.seed.openvtb import status_changes
from podiumd_tests.seed.openvtb import statuses_to
from podiumd_tests.seed.openvtb import taak_body
from podiumd_tests.seed.openvtb import without
from podiumd_tests.seed.openvtb import zaak_urn
from podiumd_tests.seed.openzaak import make_zaak
from podiumd_tests.seed.openzaak import today
from podiumd_tests.sources import BERICHTEN
from podiumd_tests.sources import EXTERNE_TAAK
from podiumd_tests.wait import wait_until

if TYPE_CHECKING:
    from collections.abc import Callable

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [pytest.mark.component, pytest.mark.requires("openvtb", "cluster")]


@pytest.mark.core
@pytest.mark.source(
    "podiumd-tests",
    "Open VTB's API authenticates with a per-user token; a verzoektype is created, read and deleted with the suite's token.",
)
@pytest.mark.scenario("""
    When a client creates a verzoektype in Open VTB with the suite's token
    Then the verzoektype reads back with its naam
    When the client deletes the verzoektype
    Then Open VTB no longer finds it
""")
def test_verzoektype_roundtrip(openvtb_verzoeken: ApiClient, registry: ResourceRegistry) -> None:
    """A verzoektype created with a token reads back by url and is gone after DELETE (204)."""
    created = make_verzoektype(openvtb_verzoeken, registry)
    url = str(created["url"])
    assert openvtb_verzoeken.get(url)["naam"] == created["naam"]
    openvtb_verzoeken.delete(url)
    openvtb_verzoeken.request("GET", url, 404)


VERZOEKEN = (
    "PvD Werkgroep: refinement verzoeken"
    " https://platformvoordienstverlening.notion.site/1c778b5f4db4800f8d50c5e715a478d9"
)


@pytest.mark.provokes_errors("openvtb")
@pytest.mark.source(
    VERZOEKEN,
    "Verzoektypes met valideerschema's: a verzoek that does not match its verzoektype's schema is refused; the"
    " afhandelende component sets the verzoek from geregistreerd to verwerkt.",
)
@pytest.mark.scenario("""
    Given a verzoektype with a schema of the aanvraaggegevens
    When a formulier registers a verzoek whose aanvraaggegevens do not match the schema
    Then Open VTB refuses it as a bad request naming the aanvraaggegevens
    When the formulier registers a verzoek that matches the schema
    Then the verzoek is geregistreerd, with its url, URN and uuid
    When the zaaksysteem has processed the verzoek
    Then the verzoek reads back as verwerkt
""")
def test_verzoek_must_match_its_verzoektype_schema(openvtb_verzoeken: ApiClient, registry: ResourceRegistry) -> None:
    """A verzoek breaking its verzoektype's schema answers 400 invalid-json-schema; a valid one goes to verwerkt."""
    verzoektype = str(make_verzoektype(openvtb_verzoeken, registry, AANVRAAG_SCHEMA)["url"])
    body = {"verzoekType": verzoektype, "aanvraagGegevens": {"diameter": "groot"}}
    response = openvtb_verzoeken.request("POST", "verzoeken", HTTPStatus.BAD_REQUEST, json=body)
    assert (invalid_names(response), invalid_codes(response)) == (
        {"aanvraagGegevens.diameter"},
        ["invalid-json-schema"],
    )
    verzoek = make_verzoek(openvtb_verzoeken, registry, verzoektype, {"diameter": 10})
    url = str(verzoek["url"])
    assert str(verzoek["uuid"]) in url
    assert str(verzoek["uuid"]) in str(verzoek["urn"])
    assert verzoek["verwerkStatus"] == "geregistreerd"
    openvtb_verzoeken.patch(url, {"verwerkStatus": "verwerkt"})
    assert openvtb_verzoeken.get(url)["verwerkStatus"] == "verwerkt"


@pytest.mark.core
@pytest.mark.source("podiumd-tests", "Component coverage of Open VTB 4.10 taken: a url-taak round trip.")
@pytest.mark.scenario("""
    When a client creates a url-taak in Open VTB with the suite's token
    Then the url-taak reads back with its titel
    When the client deletes the url-taak
    Then Open VTB no longer finds it
""")
def test_urltaak_roundtrip(openvtb_taken: ApiClient, registry: ResourceRegistry) -> None:
    """A url-taak created with a token reads back by url and is gone after DELETE (204)."""
    created = make_taak(openvtb_taken, registry, "urltaken")
    url = str(created["url"])
    assert openvtb_taken.get(url)["titel"] == created["titel"]
    openvtb_taken.delete(url)
    openvtb_taken.request("GET", url, 404)


MIJN_SERVICES = "external VNG-Realisatie/mijn-services-documentatie docs/mijn-services/"
TAKEN_PROFILE = f"{MIJN_SERVICES}aansluitprofielen/openvtb-taken-api/v0.1"


@pytest.mark.requires("openzaak")
@pytest.mark.parametrize(
    ("endpoint", "soort"), [("urltaken", "urltaak"), ("formuliertaken", "formuliertaak")], ids=["extern", "standaard"]
)
@pytest.mark.source(
    EXTERNE_TAAK,
    "Klantreis and Standaardformulier: the MijnOmgeving lists the inwoner's open taken, PATCHes the sent data with"
    " status uitgevoerd; the zaakafhandelcomponent GETs the taak and sets it to verwerkt.",
)
@pytest.mark.source(
    f"{MIJN_SERVICES}scenarios/ontbrekende-informatie-aanleveren.md",
    "Scenario 'Ontbrekende informatie aanleveren' and the Open VTB Taken aansluitprofiel at API level: no PodiumD"
    " portal shows Open VTB taken yet.",
)
@pytest.mark.scenario("""
    Given a zaak of an inwoner in Open Zaak
    When the behandelaar asks the inwoner for missing information as a taak on that zaak, by extern or standaard formulier
    Then Open VTB lists the taak as the zaak's open taak and as the inwoner's open taak, with every field Mijn Taken shows
    When the portal reports the taak as uitgevoerd with the gegevens the inwoner sent
    Then neither the zaak nor the inwoner has an open taak left, and the zaaksysteem reads the gegevens from the taak
    When the zaaksysteem has processed the taak
    Then the taak reads back as verwerkt, with the gegevens and its formulier
""")
def test_taak_on_a_zaak_is_found_and_completed(
    openvtb_taken: ApiClient,
    openzaak: ApiClient,
    test_zaaktype: JsonObject,
    registry: ResourceRegistry,
    endpoint: str,
    soort: str,
) -> None:
    """A taak is listed by its zaak's URN and its inwoner while open; uitgevoerd with ontvangenGegevens, then verwerkt."""
    urn = zaak_urn(make_zaak(openzaak, registry, str(test_zaaktype["url"])))
    inwoner = f"urn:nld:brp:bsn:{random_bsn()}"
    created = make_taak(
        openvtb_taken,
        registry,
        endpoint,
        isGerelateerdAan=[{"urn": urn}],
        isToegewezenAan=inwoner,
        handelingsPerspectief="informatie_geven",
        toelichting="Lever het ontbrekende bewijsstuk aan.",
    )
    taak = f"externetaken/{created['uuid']}"

    def open_taken() -> list[list[object]]:
        queries = ({"isGerelateerdAan": urn, "status": "open"}, {"isToegewezenAan": inwoner, "status": "open"})
        return [[found["uuid"] for found in openvtb_taken.list("externetaken", query)] for query in queries]

    read = openvtb_taken.get(taak)
    assert [field for field in PROFILE_FIELDS if field not in read] == []
    assert (read["taakSoort"], read["status"], read["isGerelateerdAan"]) == (soort, "open", [{"urn": urn}])
    assert open_taken() == [[created["uuid"]], [created["uuid"]]]
    gegevens = {"bewijsstuk": "ontvangen"}
    openvtb_taken.patch(taak, {"status": "uitgevoerd", "details": {"ontvangenGegevens": gegevens}})
    assert open_taken() == [[], []]
    assert section(openvtb_taken.get(taak), "details")["ontvangenGegevens"] == gegevens
    openvtb_taken.patch(taak, {"status": "verwerkt"})
    read = openvtb_taken.get(taak)
    assert read["status"] == "verwerkt"
    assert differences({**TAAK_DETAILS[endpoint], "ontvangenGegevens": gegevens}, read["details"]) == []


@pytest.mark.parametrize(("endpoint", "soort"), [("betaaltaken", "betaaltaak"), ("formuliertaken", "formuliertaak")])
@pytest.mark.source(TAKEN_PROFILE, "The aansluitprofiel reads every taak soort through externetaken, by taakSoort.")
@pytest.mark.scenario("""
    When the behandelaar creates a betaaltaak or a formuliertaak for an inwoner
    Then Open VTB returns it as an externe taak of that soort with the details given
""")
def test_taak_soort_reads_back_as_externe_taak(
    openvtb_taken: ApiClient, registry: ResourceRegistry, endpoint: str, soort: str
) -> None:
    """A betaaltaak or formuliertaak reads back through externetaken with its taakSoort and details."""
    created = make_taak(openvtb_taken, registry, endpoint)
    read = openvtb_taken.get(f"externetaken/{created['uuid']}")
    assert read["taakSoort"] == soort
    assert differences(TAAK_DETAILS[endpoint], read["details"]) == []


@pytest.mark.parametrize(
    ("endpoint", "field"),
    [
        ("urltaken", "titel"),
        ("urltaken", "einddatumHandelingsTermijn"),
        ("urltaken", "uitvraagLink"),
        ("betaaltaken", "bedrag"),
        ("betaaltaken", "transactieomschrijving"),
        ("betaaltaken", "doelrekening"),
        ("formuliertaken", "formulierDefinitie"),
    ],
)
@pytest.mark.source(TAKEN_PROFILE, "The aansluitprofiel's OpenAPI snapshot lists the required fields per taak soort.")
@pytest.mark.scenario("""
    When a client creates a taak without one of its required fields
    Then Open VTB refuses it as a bad request naming that field
""")
def test_taak_without_a_required_field_is_refused(
    openvtb_taken: ApiClient, registry: ResourceRegistry, endpoint: str, field: str
) -> None:
    """A taak missing a required field answers 400 naming the field, not 500."""
    body = without(taak_body(registry, endpoint), field)
    response = openvtb_taken.request("POST", endpoint, 400, json=body)
    assert any(name.endswith(field) for name in invalid_names(response)), response.text


def taak_with_status(taken: ApiClient, registry: ResourceRegistry, status: str) -> str:
    """Create a url-taak and bring it to status by allowed changes; its path."""
    taak = f"externetaken/{make_taak(taken, registry, 'urltaken')['uuid']}"
    for step in statuses_to(status):
        taken.patch(taak, {"status": step})
    return taak


@pytest.mark.parametrize(("old", "new"), status_changes(allowed=True))
@pytest.mark.source(EXTERNE_TAAK, "Status model: open, uitgevoerd, niet uitgevoerd, afgebroken and verwerkt.")
@pytest.mark.scenario("""
    Given an externe taak in a status
    When a client changes it to a status the status model allows next
    Then Open VTB accepts the change and the taak reads back in the new status
""")
def test_taak_status_change_allowed_by_the_status_model(
    openvtb_taken: ApiClient, registry: ResourceRegistry, old: str, new: str
) -> None:
    """A status change the status model allows answers 200 and reads back."""
    taak = taak_with_status(openvtb_taken, registry, old)
    openvtb_taken.patch(taak, {"status": new})
    assert openvtb_taken.get(taak)["status"] == new


@pytest.mark.xfail(
    strict=True,
    raises=DefectSymptomError,
    reason="[open-vtb-1] Open VTB 0.2.0 accepts every status change of an externe taak (200), also out of afgebroken"
    " and verwerkt; not yet reported upstream",
)
@pytest.mark.parametrize(("old", "new"), status_changes(allowed=False))
@pytest.mark.source(
    EXTERNE_TAAK, "Status model: afgebroken and verwerkt are final; only uitgevoerd and niet uitgevoerd go to verwerkt."
)
@pytest.mark.scenario("""
    Given an externe taak in a status
    When a client changes it to a status the status model does not allow next
    Then Open VTB refuses the change as a bad request and the taak keeps its status
""")
def test_taak_status_change_refused_by_the_status_model(
    openvtb_taken: ApiClient, registry: ResourceRegistry, old: str, new: str
) -> None:
    """A status change the status model does not allow answers 400 and leaves the status."""
    taak = taak_with_status(openvtb_taken, registry, old)
    with symptom():
        openvtb_taken.request("PATCH", taak, HTTPStatus.BAD_REQUEST, json={"status": new})
    assert openvtb_taken.get(taak)["status"] == old


@pytest.mark.source(
    "podiumd-tests", "Component coverage of Open VTB 4.10 berichten: a bericht created against a berichttype."
)
@pytest.mark.scenario("""
    Given a berichttype in Open VTB
    When a client creates a bericht of that berichttype
    Then the bericht reads back with its onderwerp
""")
def test_bericht_needs_a_berichttype(
    openvtb_berichten: ApiClient, podiumd_env: Environment, registry: ResourceRegistry
) -> None:
    """A bericht created against a berichttype reads back (Open VTB 0.2.0 berichten API)."""
    created = make_bericht(podiumd_env, openvtb_berichten, registry, "urn:ptest:ontvanger:1")
    assert openvtb_berichten.get(str(created["url"]))["onderwerp"] == registry.tagged("bericht")


# Open VTB's maximum length of bericht fields: the Berichtenbox's limits from Logius' aansluithandleiding.
BERICHT_LIMITS = {"onderwerp": 50, "berichtTekst": 4000, "referentie": 25, "bijlagen.0.omschrijving": 40}


def field_of_length(field: str, length: int) -> dict[str, object]:
    """Return the bericht field (a BERICHT_LIMITS key) with a text of length."""
    text = "x" * length
    if field.startswith("bijlagen"):
        return {"bijlagen": [{"informatieObject": "urn:ptest:informatieobject:1", "omschrijving": text}]}
    return {field: text}


@pytest.mark.parametrize(("field", "limit"), BERICHT_LIMITS.items())
@pytest.mark.source(
    BERICHTEN, "A formal bericht has the content of its Mijn Overheid Berichtenbox bericht, within its limits."
)
@pytest.mark.scenario("""
    Given a berichttype in Open VTB
    When a client creates a bericht whose onderwerp, tekst, referentie or bijlage omschrijving is as long as the Berichtenbox allows
    Then Open VTB registers it
    When the field is one character longer
    Then Open VTB refuses the bericht as a bad request naming that field
""")
def test_bericht_over_the_berichtenbox_limits_is_refused(
    openvtb_berichten: ApiClient, podiumd_env: Environment, registry: ResourceRegistry, field: str, limit: int
) -> None:
    """A bericht field at its maximum length is accepted (201); one character more answers 400 naming the field."""
    ontvanger = "urn:ptest:ontvanger:1"
    at_limit = field_of_length(field, limit)
    berichttype = str(
        make_bericht(podiumd_env, openvtb_berichten, registry, ontvanger, berichtenbox=False, **at_limit)["berichtType"]
    )
    body = bericht_body(registry, berichttype, ontvanger, **field_of_length(field, limit + 1))
    response = openvtb_berichten.request("POST", "berichten", HTTPStatus.BAD_REQUEST, json=body)
    assert invalid_names(response) == {field}


# Open VTB's worker and Open Notificaties each hand the event on in a background task.
EVENT_TIMEOUT = 120
SOURCE_IN_3501 = (
    "Jira IN-3501",
    "Open VTB's Celery worker and beat send its bericht CloudEvents through Open Notificaties.",
)


def wait_for_event(callback: Callback, event_type: str, subject: str) -> None:
    """Wait until the callback got the CloudEvent of this type about subject."""
    callback.wait_for(cloudevent(event_type, subject), timeout=EVENT_TIMEOUT, description=f"{event_type} {subject}")


def expect_celery(env: Environment) -> None:
    """Fail where Open VTB runs without its worker or beat: then no bericht event ever leaves Open VTB."""
    failure = missing_celery(env)
    if failure:
        pytest.fail(failure)


@pytest.mark.provokes_errors("omc")
@pytest.mark.requires("opennotificaties")
@pytest.mark.source(*SOURCE_IN_3501)
@pytest.mark.source(BERICHTEN, "A bericht has a publicatiedatum as in the Mijn Overheid Berichtenbox.")
@pytest.mark.scenario("""
    Given a subscriber in Open Notificaties to Open VTB's bericht events
    When a client creates a bericht in Open VTB, and one with a publicatiedatum of tomorrow
    Then the subscriber gets the event that each bericht was registered
    And Open VTB's next publication run publishes only the bericht without a later publicatiedatum
    When Open VTB publishes that bericht
    Then the subscriber gets the event that it was published, and none for the bericht of tomorrow
""")
def test_bericht_events_reach_open_notificaties_subscribers(  # the chain's clients
    podiumd_env: Environment,
    need_bootstrap: Callable[..., None],
    run_tag: str,
    openvtb_berichten: ApiClient,
    opennotificaties: ApiClient,
    registry: ResourceRegistry,
) -> None:
    """Open VTB's worker sends bericht-geregistreerd and bericht-gepubliceerd to Open Notificaties as CloudEvents.

    A bericht with a future publicatiedatum is registered but not yet due for send_berichten_events.
    """
    need_bootstrap("infra-mock-server")
    expect_celery(podiumd_env)
    callback = Callback.new(podiumd_env, run_tag)
    make_cloudevent_abonnement(opennotificaties, registry, callback.url, BERICHT_EVENTS)
    ontvanger = f"urn:nld:brp:bsn:{random_bsn()}"
    tomorrow = (datetime.now(tz=UTC) + timedelta(days=1)).isoformat()
    uuid = str(make_bericht(podiumd_env, openvtb_berichten, registry, ontvanger)["uuid"])
    later = str(make_bericht(podiumd_env, openvtb_berichten, registry, ontvanger, publicatiedatum=tomorrow)["uuid"])
    for registered in (uuid, later):
        wait_for_event(callback, f"{BERICHT_EVENTS}bericht-geregistreerd", registered)
    assert due_berichten(podiumd_env, [uuid, later]) == [uuid]
    publish_bericht(podiumd_env, uuid)
    wait_for_event(callback, f"{BERICHT_EVENTS}bericht-gepubliceerd", uuid)
    assert not any(cloudevent(f"{BERICHT_EVENTS}bericht-gepubliceerd", later)(entry) for entry in callback.received())


@pytest.mark.provokes_errors("omc")
@pytest.mark.requires("opennotificaties")
@pytest.mark.parametrize(
    "statuses", [("uitgevoerd", "verwerkt"), ("niet_uitgevoerd", "verwerkt"), ("afgebroken",)], ids="-".join
)
@pytest.mark.source(
    EXTERNE_TAAK,
    "Events: Taak aangemaakt (open), Taak geüpdatet (uitgevoerd or afgebroken), Taak geüpdatet (verwerkt).",
)
@pytest.mark.scenario("""
    Given a subscriber in Open Notificaties to Open VTB's taak events
    When the zaaksysteem creates an externe taak
    Then the subscriber gets the event that the taak was registered
    When the taak changes status up to its final status
    Then the subscriber gets an event for each change to uitgevoerd, afgebroken or verwerkt
""")
def test_taak_events_reach_open_notificaties_subscribers(  # the chain's clients
    podiumd_env: Environment,
    need_bootstrap: Callable[..., None],
    run_tag: str,
    openvtb_taken: ApiClient,
    opennotificaties: ApiClient,
    registry: ResourceRegistry,
    statuses: tuple[str, ...],
) -> None:
    """Open VTB sends externetaak-geregistreerd and externetaak-<status> for uitgevoerd, verwerkt and afgebroken.

    The refinement defines no event for a change to niet uitgevoerd; Open VTB 0.2.0 sends none.
    """
    need_bootstrap("infra-mock-server")
    expect_celery(podiumd_env)
    callback = Callback.new(podiumd_env, run_tag)
    make_cloudevent_abonnement(opennotificaties, registry, callback.url, TAAK_EVENTS)
    uuid = str(make_taak(openvtb_taken, registry, "urltaken")["uuid"])
    wait_for_event(callback, f"{TAAK_EVENTS}externetaak-geregistreerd", uuid)
    for status in statuses:
        openvtb_taken.patch(f"externetaken/{uuid}", {"status": status})
        if status != "niet_uitgevoerd":
            wait_for_event(callback, f"{TAAK_EVENTS}externetaak-{status}", uuid)


@pytest.mark.provokes_errors("omc")
@pytest.mark.requires("opennotificaties")
@pytest.mark.source(EXTERNE_TAAK, "Status model: an open taak whose handelingstermijn has passed is niet uitgevoerd.")
@pytest.mark.scenario("""
    Given a subscriber in Open Notificaties to Open VTB's taak events
    And an open externe taak whose handelingstermijn ends today
    When Open VTB's beat looks for expired taken
    Then the taak is niet uitgevoerd and the subscriber gets the event that the taak has expired
    And the zaaksysteem can still process the taak, and the subscriber gets the event that it was processed
""")
def test_expired_taak_is_niet_uitgevoerd(  # the chain's clients
    podiumd_env: Environment,
    need_bootstrap: Callable[..., None],
    run_tag: str,
    openvtb_taken: ApiClient,
    opennotificaties: ApiClient,
    registry: ResourceRegistry,
) -> None:
    """The expiry of send_taak_events sets an open taak past its einddatumHandelingsTermijn to niet_uitgevoerd."""
    need_bootstrap("infra-mock-server")
    expect_celery(podiumd_env)
    callback = Callback.new(podiumd_env, run_tag)
    make_cloudevent_abonnement(opennotificaties, registry, callback.url, TAAK_EVENTS)
    uuid = str(make_taak(openvtb_taken, registry, "urltaken", einddatumHandelingsTermijn=today())["uuid"])
    taak = f"externetaken/{uuid}"
    expire_taak(podiumd_env, uuid)
    wait_for_event(callback, f"{TAAK_EVENTS}externetaak-verlopen", uuid)
    wait_until(
        lambda: openvtb_taken.get(taak)["status"] == "niet_uitgevoerd",
        timeout=EVENT_TIMEOUT,
        description=f"taak {uuid} niet_uitgevoerd",
    )
    openvtb_taken.patch(taak, {"status": "verwerkt"})
    # Also keeps cleanup from deleting the abonnement while Open Notificaties schedules this event (open-notificaties-2).
    wait_for_event(callback, f"{TAAK_EVENTS}externetaak-verwerkt", uuid)


@pytest.mark.parametrize(
    "task",
    [
        pytest.param(PUBLISH_TASK, marks=pytest.mark.source(*SOURCE_IN_3501), id="berichten"),
        pytest.param(
            TAAK_EVENTS_TASK,
            marks=pytest.mark.source(EXTERNE_TAAK, "Events herinnerd and verlopen of open taken."),
            id="taken",
        ),
    ],
)
@pytest.mark.scenario("""
    Given Open VTB with its worker and beat
    When the beat looks at its schedule
    Then a schedule that is switched on publishes due berichten
    And a schedule that is switched on announces open taken due for a herinnering or expired
""")
def test_due_events_are_sent_on_a_schedule(podiumd_env: Environment, task: str) -> None:
    """Open VTB's beat has an enabled periodic task for the task (send_berichten_events, send_taak_events)."""
    expect_celery(podiumd_env)
    assert enabled_schedules(podiumd_env, task), f"Open VTB has no enabled periodic task {task}"


@pytest.mark.source("podiumd-tests", "Component coverage of Open VTB: its admin, index and schema pages.")
@pytest.mark.scenario("""
    Given Open VTB
    When an administrator opens the admin pages of berichten, verzoeken and taken, the index pages and the schema
    Then every page renders without a server error
""")
def test_pages_render(podiumd_env: Environment) -> None:
    """No admin page, index page or the Berichten schema answers 500."""
    statuses = page_statuses(podiumd_env)
    assert {path: status for path, status in statuses.items() if status >= HTTPStatus.INTERNAL_SERVER_ERROR} == {}
    assert statuses["/berichten/api/v1/openapi.yaml"] == HTTPStatus.OK
