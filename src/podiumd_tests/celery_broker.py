"""A component's Celery queue on redis-ha: the task messages waiting for its worker, and removing one of them."""

from __future__ import annotations

import base64
import binascii
import re

from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import pytest

from podiumd_tests.json_data import json_lines
from podiumd_tests.json_data import section
from podiumd_tests.redis import MASTER_SERVICE
from podiumd_tests.redis import master_pod
from podiumd_tests.redis import redis_cli
from podiumd_tests.wait import wait_until
from podiumd_tests.workloads import component_variables
from podiumd_tests.workloads import required_worker
from podiumd_tests.workloads import scaled

if TYPE_CHECKING:
    from collections.abc import Generator

    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject

# Celery's default queue: a Redis list in the broker database that the worker pops from.
QUEUE = "celery"
# Seconds from the API call until the app has queued its work (a task message, a scheduled delivery).
QUEUED_TIMEOUT = 60
# Seconds an app gets to complete queued work once its worker is back; Open Notificaties retries a delivery that is
# in progress for 10 x NOTIFICATION_REQUESTS_TIMEOUT (60 s on minikube).
RECOVERY_LIMIT = 15 * 60
# Removes every message of the queue KEYS[1] whose task id is ARGV[1]; returns how many.
_REMOVE = """
local removed = 0
for _, message in ipairs(redis.call('LRANGE', KEYS[1], 0, -1)) do
  if cjson.decode(message)['headers']['id'] == ARGV[1] then
    removed = removed + redis.call('LREM', KEYS[1], 0, message)
  end
end
return removed
"""


@dataclass(frozen=True)
class TaskMessage:
    """A queued Celery task: its id, its name and its arguments as JSON text ([args, kwargs, embed])."""

    id: str
    task: str
    arguments: str

    def is_about(self, about: str | int) -> bool:
        """Whether the arguments contain the text `about`, or the number `about` is the first positional argument."""
        if isinstance(about, str):
            return about in self.arguments
        return re.match(rf"\[\[{about}[,\]]", self.arguments) is not None


def task_message(raw: JsonObject) -> TaskMessage:
    """Return the task of a Kombu message; its body holds the arguments, base64-encoded."""
    headers = section(raw, "headers")
    try:
        arguments = base64.b64decode(str(raw.get("body", ""))).decode(errors="replace")
    except binascii.Error:
        arguments = str(raw.get("body", ""))
    return TaskMessage(str(headers.get("id", "")), str(headers.get("task", "")), arguments)


def broker_database(env: Environment, component: str) -> int | None:
    """Return the redis-ha database of the component's CELERY_BROKER_URL; None when its broker is elsewhere."""
    for url in sorted(component_variables(env, component).get("CELERY_BROKER_URL", set())):
        if MASTER_SERVICE in url:  # as redis_deployments decides
            return int(urlsplit(url).path.strip("/") or "0")
    return None


def _master(env: Environment) -> JsonObject:
    master = master_pod(env)
    if master is None:
        msg = f"no Redis master behind {MASTER_SERVICE}"
        raise AssertionError(msg)
    return master


def queued_tasks(env: Environment, database: int, queue: str = QUEUE) -> list[TaskMessage]:
    """Return the task messages waiting in the queue of the redis-ha database, the next one last."""
    out = redis_cli(env, _master(env), "-n", str(database), "LRANGE", queue, "0", "-1")
    return [task_message(message) for message in json_lines(out)]


def remove_task(env: Environment, database: int, task_id: str, queue: str = QUEUE) -> int:
    """Remove the messages of the task from the queue; return how many there were."""
    out = redis_cli(env, _master(env), "-n", str(database), "EVAL", _REMOVE, "1", queue, task_id)
    return int(out.strip())


def lose_task(env: Environment, database: int, task: str, about: str | int, queue: str = QUEUE) -> TaskMessage:
    """Wait for the queued message of the task about `about` (TaskMessage.is_about), and remove it from the queue."""

    def queued() -> TaskMessage | None:
        found = (message for message in queued_tasks(env, database, queue) if message.task == task)
        return next((message for message in found if message.is_about(about)), None)

    message = wait_until(queued, timeout=QUEUED_TIMEOUT, description=f"task {task} about {about} in queue {queue}")
    removed = remove_task(env, database, message.id, queue)
    left = queued()
    if removed != 1 or left:
        msg = f"removed {removed} messages of task {message.id} from queue {queue}; still queued: {left}"
        raise AssertionError(msg)
    return message


@contextmanager
def worker_stopped(env: Environment, component: str) -> Generator[int]:
    """Run the block with the component's Celery worker at 0 pods; yield its broker database on redis-ha.

    Skips the test without a worker or with a broker elsewhere.
    """
    worker, database = required_worker(env, component), broker_database(env, component)
    if database is None:
        pytest.skip(f"the Celery broker of {component} is not {MASTER_SERVICE} on {env.profile.name}")
    with scaled(env.kube, f"deployment/{worker}", 0):
        yield database
