"""Continuity of queued work: an app completes its work although the Celery task message for it was lost.

Redis replicates asynchronously, so a task message queued just before an unannounced loss of the master can be
lost (helm-charts #754). Each test stops the app's Celery worker, has the app queue the work, removes exactly that
task's message from the queue and starts the worker again.
"""

from __future__ import annotations

import time

from contextlib import suppress
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest

from podiumd_tests import openformulieren as forms
from podiumd_tests.bootstrap.names import ITA_OBJECTTYPES
from podiumd_tests.bootstrap.names import TEST_CATALOGUS_RSIN
from podiumd_tests.bootstrap.oi_notifications import oi_notifications_missing
from podiumd_tests.celery_broker import QUEUED_TIMEOUT
from podiumd_tests.celery_broker import RECOVERY_LIMIT
from podiumd_tests.celery_broker import lose_task
from podiumd_tests.celery_broker import worker_stopped
from podiumd_tests.defects import DefectSymptomError
from podiumd_tests.defects import symptom
from podiumd_tests.mock_server import cloudevent
from podiumd_tests.openinwoner import notification_outcome
from podiumd_tests.pytest_plugin import requiring
from podiumd_tests.seed.objecten import make_object
from podiumd_tests.seed.objecten import objecttype_url
from podiumd_tests.seed.openklant import make_partij
from podiumd_tests.seed.openklant import random_bsn
from podiumd_tests.seed.opennotificaties import dispatch_deliveries
from podiumd_tests.seed.opennotificaties import make_abonnement
from podiumd_tests.seed.opennotificaties import make_cloudevent_abonnement
from podiumd_tests.seed.opennotificaties import scheduled_deliveries
from podiumd_tests.seed.openvtb import BERICHT_EVENTS
from podiumd_tests.seed.openvtb import make_bericht
from podiumd_tests.seed.openzaak import make_zaak
from podiumd_tests.wait import WaitTimeoutError
from podiumd_tests.wait import wait_until

if TYPE_CHECKING:
    from collections.abc import Callable

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.mock_server import Callback
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [
    pytest.mark.integration,
    pytest.mark.flow("wachtrij"),
    pytest.mark.destructive,
    pytest.mark.slow,
    pytest.mark.requires("cluster"),
]

# notifications-api-common's tasks that send one notificatie or CloudEvent to Open Notificaties.
SEND_NOTIFICATION = "notifications_api_common.tasks.send_notification"
SEND_CLOUDEVENT = "notifications_api_common.tasks.send_cloudevent"
# Open Notificaties' delivery of one scheduled notificatie to one abonnement.
SEND_TO_SUB = "nrc.api.tasks.send_to_sub"
# The first task of the chain that processes a completed submission, with its later tasks in its message.
PROCESS_SUBMISSION = "openforms.appointments.tasks.maybe_register_appointment"
# Open Inwoner's handling of one stored zaken notificatie (a NotificationRecord).
PROCESS_ZAKEN_NOTIFICATION = "open_inwoner.openzaak.tasks.process_zaken_notification"
ZAAK_CREATE = ("zaken", "zaak", "create")


@dataclass(frozen=True)
class Work:
    """Work an app queued: what its task message is about (TaskMessage.is_about) and whether it is done."""

    about: str | int
    is_done: Callable[[], bool]


def _callback(request: pytest.FixtureRequest) -> Callback:
    return request.getfixturevalue("new_callback")()


def _notified(callback: Callback, url: str, kind: tuple[str, str, str]) -> Callable[[], bool]:
    return lambda: not callback.missing([url], 0, kind)


def _new_zaak(request: pytest.FixtureRequest) -> str:
    zaaktype = request.getfixturevalue("test_zaaktype")
    openzaak = request.getfixturevalue("openzaak")
    return str(make_zaak(openzaak, request.getfixturevalue("registry"), str(zaaktype["url"]))["url"])


def _subscribed(request: pytest.FixtureRequest, kanaal: str, filters: dict[str, str]) -> Callback:
    callback = _callback(request)
    opennotificaties = request.getfixturevalue("opennotificaties")
    make_abonnement(opennotificaties, request.getfixturevalue("registry"), callback.url, kanaal, filters)
    return callback


def zaak_notificatie(request: pytest.FixtureRequest) -> Work:
    """Create a zaak in Open Zaak with a subscriber on kanaal zaken; its notificatie is the work.

    Open Zaak 1.31 keeps the notificatie only as a FailedNotification row, which nothing resends.
    """
    callback = _subscribed(request, "zaken", {"bronorganisatie": TEST_CATALOGUS_RSIN})
    url = _new_zaak(request)
    return Work(url, _notified(callback, url, ZAAK_CREATE))


def object_notificatie(request: pytest.FixtureRequest) -> Work:
    """Create an object in Objecten with a subscriber on kanaal objecten; its notificatie is the work.

    Objecten 4.3 keeps the notificatie only as a FailedNotification row, which nothing resends; it has no beat.
    """
    callback = _subscribed(request, "objecten", {})
    registry: ResourceRegistry = request.getfixturevalue("registry")
    afdeling = objecttype_url(request.getfixturevalue("podiumd_env"), ITA_OBJECTTYPES[0])
    data = {"identificatie": registry.tagged("afdeling"), "naam": "x"}
    url = str(make_object(request.getfixturevalue("objecten"), registry, afdeling, data)["url"])
    return Work(url, _notified(callback, url, ("objecten", "object", "create")))


def partij_notificatie(request: pytest.FixtureRequest) -> Work:
    """Create a partij in Open Klant with a subscriber on kanaal partijen; its notificatie is the work.

    Open Klant 2.19 keeps the notificatie only as a FailedNotification row, which nothing resends; it has no beat.
    """
    callback = _subscribed(request, "partijen", {})
    url = str(make_partij(request.getfixturevalue("openklant"), request.getfixturevalue("registry"))["url"])
    return Work(url, _notified(callback, url, ("partijen", "partij", "create")))


def bericht_cloudevent(request: pytest.FixtureRequest) -> Work:
    """Create a bericht in Open VTB with a subscriber on its bericht events; its bericht-geregistreerd is the work.

    Open VTB 0.2 keeps the event only as a FailedNotification row; its hourly beat sends only bericht-gepubliceerd.
    """
    callback, registry = _callback(request), request.getfixturevalue("registry")
    make_cloudevent_abonnement(request.getfixturevalue("opennotificaties"), registry, callback.url, BERICHT_EVENTS)
    berichten: ApiClient = request.getfixturevalue("openvtb_berichten")
    env: Environment = request.getfixturevalue("podiumd_env")
    uuid = str(make_bericht(env, berichten, registry, f"urn:nld:brp:bsn:{random_bsn()}")["uuid"])
    match = cloudevent(f"{BERICHT_EVENTS}bericht-geregistreerd", uuid)
    return Work(uuid, lambda: any(map(match, callback.received())))


def delivery(request: pytest.FixtureRequest) -> Work:
    """Have Open Notificaties queue the delivery of a new zaak's notificatie to a subscriber; that is the work.

    Open Notificaties 1.17 keeps each delivery as a ScheduledNotification row; execute_notifications queues it again
    once it has been in progress for 10 x NOTIFICATION_REQUESTS_TIMEOUT.
    """
    env: Environment = request.getfixturevalue("podiumd_env")
    callback = _subscribed(request, "zaken", {"bronorganisatie": TEST_CATALOGUS_RSIN})
    url = _new_zaak(request)
    uuid = url.rsplit("/", 1)[-1]
    wait_until(
        lambda: scheduled_deliveries(env, uuid, callback.url),
        timeout=QUEUED_TIMEOUT,
        description=f"Open Notificaties' delivery of zaak {uuid}",
    )
    # The worker is stopped, so the beat's own run waits in the queue: run it once in the web pod.
    scheduled = dispatch_deliveries(env, uuid, callback.url)[0]
    return Work(scheduled, _notified(callback, url, ZAAK_CREATE))


def inwoner_zaaknotificatie(request: pytest.FixtureRequest) -> Work:
    """Create a zaak; Open Inwoner stores its notificatie and leaves the handling to its worker; that is the work."""
    env: Environment = request.getfixturevalue("podiumd_env")
    reason = oi_notifications_missing(env)
    if reason:
        pytest.skip(reason)
    url = _new_zaak(request)
    record = wait_until(
        lambda: notification_outcome(env, url),
        timeout=QUEUED_TIMEOUT,
        description=f"Open Inwoner's notificatie of zaak {url}",
    )
    # Kombu serializes the record's UUID as its hex form, without hyphens.
    hex_id = str(record["id"]).replace("-", "")
    return Work(hex_id, lambda: (notification_outcome(env, url) or {}).get("status") != "pending")


def submission_registration(request: pytest.FixtureRequest) -> Work:
    """Complete a submission of the test form; its processing and registration as a zaak is the work.

    Open Formulieren 4.0 retries only a submission with needs_on_completion_retry, which a lost message never sets.
    """
    env: Environment = request.getfixturevalue("podiumd_env")
    request.getfixturevalue("need_bootstrap")(*forms.KLACHT_STEPS)
    registry: ResourceRegistry = request.getfixturevalue("registry")
    _, uuid, _ = forms.send_klacht(env, registry, timeout=QUEUED_TIMEOUT)
    return Work(
        int(forms.registration_state(env, uuid)["pk"]),
        lambda: forms.registration_state(env, uuid)["status"] == "success",
    )


# The work is lost: nothing sends a FailedNotification again.
NOTIFICATION_LOST = pytest.mark.xfail(
    strict=True,
    raises=DefectSymptomError,
    reason="[notifications-api-common-1] notifications-api-common 0.13.1 never resends a notification whose Celery"
    " task message was lost; not yet reported upstream",
)
INWONER_NOTIFICATION_LOST = pytest.mark.xfail(
    strict=True,
    raises=DefectSymptomError,
    reason="[open-inwoner-8] Open Inwoner 2.5.2 leaves a zaken NotificationRecord pending when its Celery task message"
    " was lost; nothing re-dispatches it; not yet reported upstream",
)
SUBMISSION_LOST = pytest.mark.xfail(
    strict=True,
    raises=DefectSymptomError,
    reason="[open-formulieren-9] Open Formulieren 4.0.10 leaves a submission whose Celery task message was lost"
    " pending: retry_processing_submissions picks only needs_on_completion_retry; not yet reported upstream",
)

FLOWS = [
    requiring(
        "openzaak",
        "openzaak",
        SEND_NOTIFICATION,
        zaak_notificatie,
        test_id="openzaak-notificatie",
        marks=[NOTIFICATION_LOST],
    ),
    requiring(
        "objecten",
        "objecten",
        SEND_NOTIFICATION,
        object_notificatie,
        test_id="objecten-notificatie",
        marks=[NOTIFICATION_LOST],
    ),
    requiring(
        "openklant",
        "openklant",
        SEND_NOTIFICATION,
        partij_notificatie,
        test_id="openklant-notificatie",
        marks=[NOTIFICATION_LOST],
    ),
    requiring(
        "openvtb",
        "openvtb",
        SEND_CLOUDEVENT,
        bericht_cloudevent,
        test_id="openvtb-cloudevent",
        marks=[NOTIFICATION_LOST],
    ),
    requiring("openzaak", "opennotificaties", SEND_TO_SUB, delivery, test_id="opennotificaties-delivery"),
    requiring(
        "openinwoner",
        "openinwoner",
        PROCESS_ZAKEN_NOTIFICATION,
        inwoner_zaaknotificatie,
        test_id="openinwoner-notificatie",
        marks=[INWONER_NOTIFICATION_LOST],
    ),
    requiring(
        "openformulieren",
        "openformulieren",
        PROCESS_SUBMISSION,
        submission_registration,
        test_id="openformulieren-registration",
        marks=[SUBMISSION_LOST],
    ),
]


@pytest.mark.requires("opennotificaties")
@pytest.mark.parametrize(("component", "task", "start"), FLOWS)
@pytest.mark.source(
    "podiumd-tests",
    "helm-charts #754: Redis loses a Celery task message queued just before an unannounced master loss.",
)
@pytest.mark.scenario("""
    Given the app's Celery worker is stopped
    When the app is given work that it leaves to its worker
    And the task message for that work is lost
    And the worker is started again
    Then the app completes the work within 15 minutes
""")
def test_work_is_completed_although_its_task_message_was_lost(
    podiumd_env: Environment,
    request: pytest.FixtureRequest,
    report_property: Callable[[str, object], None],
    component: str,
    task: str,
    start: Callable[[pytest.FixtureRequest], Work],
) -> None:
    """The app completes work whose task message was removed from its queue."""
    with worker_stopped(podiumd_env, component) as database:
        work = start(request)
        lost = lose_task(podiumd_env, database, task, work.about)
    back = time.time()
    with suppress(WaitTimeoutError):
        wait_until(work.is_done, timeout=RECOVERY_LIMIT, interval=10, description=f"the work of task {lost.id}")
    report_property("completed_seconds_after_restart", round(time.time() - back))
    with symptom():
        assert work.is_done(), f"{component} did not complete {task} {lost.id} ({work.about}) within {RECOVERY_LIMIT} s"
