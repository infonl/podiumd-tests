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

from podiumd_tests.bootstrap.names import TEST_CATALOGUS_RSIN
from podiumd_tests.celery_broker import QUEUED_TIMEOUT
from podiumd_tests.celery_broker import lose_task
from podiumd_tests.celery_broker import worker_stopped
from podiumd_tests.pytest_plugin import requiring
from podiumd_tests.seed.opennotificaties import dispatch_deliveries
from podiumd_tests.seed.opennotificaties import make_abonnement
from podiumd_tests.seed.opennotificaties import scheduled_deliveries
from podiumd_tests.seed.openzaak import make_zaak
from podiumd_tests.wait import WaitTimeoutError
from podiumd_tests.wait import wait_until

if TYPE_CHECKING:
    from collections.abc import Callable

    from podiumd_tests.environment import Environment
    from podiumd_tests.mock_server import Callback

pytestmark = [
    pytest.mark.integration,
    pytest.mark.flow("wachtrij"),
    pytest.mark.destructive,
    pytest.mark.slow,
    pytest.mark.requires("cluster"),
]

# Seconds the app gets to complete the work once its worker is back. Open Notificaties retries a delivery that is
# in progress for 10 x NOTIFICATION_REQUESTS_TIMEOUT (60 s on minikube).
RECOVERY_LIMIT = 15 * 60
# Open Notificaties' delivery of one scheduled notificatie to one abonnement.
SEND_TO_SUB = "nrc.api.tasks.send_to_sub"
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


FLOWS = [
    requiring("openzaak", "opennotificaties", SEND_TO_SUB, delivery, test_id="opennotificaties-delivery"),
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
    record_property: Callable[[str, object], None],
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
    record_property("completed_seconds_after_restart", round(time.time() - back))
    assert work.is_done(), f"{component} did not complete {task} {lost.id} ({work.about}) within {RECOVERY_LIMIT} s"
