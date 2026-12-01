"""Unit tests for the Celery queue helpers."""

import base64
import json

from contextlib import ExitStack
from contextlib import contextmanager
from types import SimpleNamespace
from typing import TYPE_CHECKING
from typing import cast

import pytest

from podiumd_tests import celery_broker

if TYPE_CHECKING:
    from podiumd_tests.environment import Environment

ENV = cast("Environment", SimpleNamespace(kube=None))
PROFILE = SimpleNamespace(name="test-env")


def message(task_id, task, args):
    body = base64.b64encode(json.dumps([args, {}, {}]).encode()).decode()
    return json.dumps({"body": body, "headers": {"id": task_id, "task": task}, "properties": {}})


def test_task_message_decodes_the_arguments():
    found = celery_broker.task_message(json.loads(message("t1", "app.send", ["https://oz/zaken/1"])))
    assert found == celery_broker.TaskMessage("t1", "app.send", '[["https://oz/zaken/1"], {}, {}]')
    assert celery_broker.task_message({"body": "not base64!"}).arguments == "not base64!"


def test_a_message_is_about_a_text_in_its_arguments_or_its_first_argument():
    found = celery_broker.task_message(json.loads(message("t1", "app.send", [12, {"attempt": 1}])))
    assert found.is_about(12)
    assert found.is_about('"attempt"')
    assert not found.is_about(1)
    assert not found.is_about("https://")
    assert not celery_broker.TaskMessage("t2", "app.send", "not json").is_about(12)
    assert not celery_broker.TaskMessage("t3", "app.send", "[[], {}, {}]").is_about(12)


def test_broker_database_is_the_number_of_a_redis_ha_url(monkeypatch):
    variables = {
        "openzaak": {"redis://redis-ha-master.podiumd.svc.cluster.local:6379/5"},
        "other": {"redis://elsewhere:6379/1"},
        "top": {"redis://redis-ha-master:6379"},
    }
    monkeypatch.setattr(
        celery_broker, "component_variables", lambda _env, component: {"CELERY_BROKER_URL": variables[component]}
    )
    assert celery_broker.broker_database(ENV, "openzaak") == 5
    assert celery_broker.broker_database(ENV, "other") is None
    assert celery_broker.broker_database(ENV, "top") == 0


@pytest.fixture
def queue():
    return [message("t1", "app.other", ["x"]), message("t2", "app.send", ["https://oz/zaken/1"])]


@pytest.fixture
def redis_calls(monkeypatch, queue):
    """Answer LRANGE with the queue and EVAL by removing that task id; return the arguments of each redis-cli call."""
    calls = []

    def cli(_env, _pod, *args):
        calls.append(args)
        if "LRANGE" in args:
            return "\n".join(queue)
        removed = [entry for entry in queue if json.loads(entry)["headers"]["id"] == args[-1]]
        for entry in removed:
            queue.remove(entry)
        return f"{len(removed)}\n"

    monkeypatch.setattr(celery_broker, "master_pod", lambda _env: {"metadata": {"name": "redis-ha-0"}})
    monkeypatch.setattr(celery_broker, "redis_cli", cli)
    return calls


def test_lose_task_removes_the_matching_message_by_id(redis_calls):
    lost = celery_broker.lose_task(ENV, 5, "app.send", "zaken/1")
    assert lost.id == "t2"
    assert redis_calls[0] == ("-n", "5", "LRANGE", "celery", "0", "-1")
    assert redis_calls[1][:3] == ("-n", "5", "EVAL")
    assert redis_calls[1][-3:] == ("1", "celery", "t2")


@pytest.mark.usefixtures("redis_calls")
def test_lose_task_fails_when_a_copy_stays_queued(queue):
    queue.append(message("t3", "app.send", ["https://oz/zaken/1"]))
    with pytest.raises(AssertionError, match="still queued"):
        celery_broker.lose_task(ENV, 5, "app.send", "zaken/1")


def test_remove_task_without_a_master_fails(monkeypatch):
    monkeypatch.setattr(celery_broker, "master_pod", lambda _env: None)
    with pytest.raises(AssertionError, match="no Redis master"):
        celery_broker.remove_task(ENV, 5, "t1")


def test_worker_stopped_scales_the_worker_to_zero(monkeypatch):
    scaled = []

    @contextmanager
    def fake_scaled(_kube, workload, replicas):
        scaled.append((workload, replicas))
        yield

    monkeypatch.setattr(celery_broker, "required_worker", lambda _env, component: f"{component}-worker")
    monkeypatch.setattr(celery_broker, "broker_database", lambda _env, _component: 5)
    monkeypatch.setattr(celery_broker, "scaled", fake_scaled)
    with celery_broker.worker_stopped(ENV, "openzaak") as database:
        assert database == 5
    assert scaled == [("deployment/openzaak-worker", 0)]
    monkeypatch.setattr(celery_broker, "broker_database", lambda _env, _component: None)
    with pytest.raises(pytest.skip.Exception, match="broker of openzaak"), ExitStack() as stack:
        stack.enter_context(
            celery_broker.worker_stopped(cast("Environment", SimpleNamespace(profile=PROFILE)), "openzaak")
        )
