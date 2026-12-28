"""Unit tests for the Redis HA helpers."""

import json

from typing import TYPE_CHECKING
from typing import cast

import pytest

from podiumd_tests import redis
from podiumd_tests import workloads
from podiumd_tests.capabilities import Capabilities

if TYPE_CHECKING:
    import subprocess

    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject


type _Call = tuple[tuple[object, ...], dict[str, object]]


class FakeKube:
    def __init__(self, out):
        self.out: str = out
        self.calls: list[_Call] = []

    def run(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return self.out


class FakeEnv:
    def __init__(self, objects, out=""):
        self.objects: dict[str, list[JsonObject]] = objects
        self.kube: FakeKube = FakeKube(out)

    def items(self, kind):
        return self.objects.get(kind, [])


def pod(name, labels, probe_command, uid="", node=""):
    container = {"name": "redis-ha", "readinessProbe": {"exec": {"command": probe_command}}}
    metadata = {"name": name, "namespace": "ns", "labels": labels, "uid": uid}
    return {"metadata": metadata, "spec": {"containers": [container], "nodeName": node}}


def test_role_endpoints_and_master_check():
    master = pod("redis-ha-0", {"app": "redis-ha", "redis-role": "master"}, ["sh", "-c", "grep -q role:master"])
    other = pod("x", {"app": "other"}, ["true"])
    endpoints = {
        "metadata": {"name": "redis-ha-master"},
        "subsets": [{"addresses": [{"targetRef": {"name": "redis-ha-0"}}]}],
    }
    fake = FakeEnv({"pods": [master, other], "endpoints": [endpoints]}, out="# Replication\r\nrole:slave\r\n")
    env = cast("Environment", fake)
    assert redis.redis_pods(env) == [master]
    assert redis.is_master_role_checked(master)
    assert not redis.is_master_role_checked(other)
    assert workloads.ready_endpoints(env, "redis-ha-master") == ["redis-ha-0"]
    assert redis.reported_role(env, master) == "slave"
    args, kwargs = fake.kube.calls[0]
    assert args[:4] == ("exec", "pod/redis-ha-0", "-c", "redis-ha")
    assert kwargs == {"namespace": "ns"}


def test_master_pod_is_the_reporting_master_behind_the_service():
    master = pod("redis-ha-1", {"app": "redis-ha", "redis-role": "master"}, ["true"], uid="u1")
    endpoints = {
        "metadata": {"name": "redis-ha-master"},
        "subsets": [{"addresses": [{"targetRef": {"name": "redis-ha-1"}}]}],
    }
    env = cast("Environment", FakeEnv({"pods": [master], "endpoints": [endpoints]}, out="role:master\r\n"))
    assert redis.master_pod(env) == master
    assert redis.master_pod(env, replaced_uid="u1") is None
    assert redis.master_pod(env, replaced_uid="u0") == master
    slave = cast("Environment", FakeEnv({"pods": [master], "endpoints": [endpoints]}, out="role:slave\r\n"))
    assert redis.master_pod(slave) is None
    assert redis.master_pod(cast("Environment", FakeEnv({"pods": [master]}))) is None


def deployment(name, *containers):
    return {"metadata": {"name": name}, "spec": {"template": {"spec": {"containers": list(containers)}}}}


def test_redis_deployments_and_components_read_the_master_service_from_a_config_map(env_factory, fake_runner):
    from_map = {"envFrom": [{"configMapRef": {"name": "openzaak"}}]}
    from_key = {"env": [{"name": "BROKER", "valueFrom": {"configMapKeyRef": {"name": "celery", "key": "url"}}}]}
    deployments = [
        deployment("openzaak", from_map),
        deployment("openzaak-worker", from_key),
        deployment("zac", {"envFrom": [{"configMapRef": {"name": "zac"}}]}),
        deployment("kiss", {"env": [{"name": "X", "value": "redis-ha-master"}]}),
    ]
    config_maps = [
        {"metadata": {"name": "openzaak"}, "data": {"CACHE_DEFAULT": "redis-ha-master:6379/4"}},
        {"metadata": {"name": "celery"}, "data": {"url": "redis://redis-ha-master:6379/5"}},
        {"metadata": {"name": "zac"}, "data": {"SOLR_URL": "http://solr"}},
    ]
    fake_runner.answers = {
        "get deployments": (0, json.dumps({"items": deployments})),
        "get configmaps": (0, json.dumps({"items": config_maps})),
    }
    env = env_factory()
    env.__dict__["capabilities"] = Capabilities(frozenset(("openzaak", "zac")), {})
    users = redis.redis_deployments(env)
    assert users == ["openzaak", "openzaak-worker"]
    assert redis.redis_components(env, users) == ["openzaak"]


def endpoints_for(*names):
    addresses = [{"targetRef": {"name": name}} for name in names]
    return {"metadata": {"name": "redis-ha-master"}, "subsets": [{"addresses": addresses}]}


def test_master_problem_names_two_endpoints_or_a_replica_behind_the_service():
    one = pod("redis-ha-0", {"app": "redis-ha"}, ["true"])
    two = pod("redis-ha-1", {"app": "redis-ha"}, ["true"])

    def problem(names, out):
        return redis.master_problem(
            cast("Environment", FakeEnv({"pods": [one, two], "endpoints": [endpoints_for(*names)]}, out))
        )

    assert (
        problem(["redis-ha-0", "redis-ha-1"], "role:master")
        == "redis-ha-master has 2 ready endpoints: redis-ha-0, redis-ha-1"
    )
    assert problem(["redis-ha-0"], "role:slave") == "redis-ha-master points at redis-ha-0, which reports role:slave"
    assert problem(["redis-ha-0"], "role:master") is None
    assert problem([], "") is None


def test_wait_for_takeover_returns_the_new_master_and_the_problems_seen():
    master = pod("redis-ha-1", {"app": "redis-ha"}, ["true"], uid="new")
    env = cast("Environment", FakeEnv({"pods": [master], "endpoints": [endpoints_for("redis-ha-1")]}, "role:master"))
    takeover = redis.wait_for_takeover(env, "old", 5)
    assert takeover.master == master
    assert takeover.problems == []


def test_app_connections_skip_the_replication_link_and_the_pod_itself():
    replica = pod("redis-ha-1", {"app": "redis-ha"}, ["true"])
    replica["status"] = {"podIP": "10.0.0.5"}
    clients = (
        "id=1 addr=10.0.0.4:6379 laddr=10.0.0.5:51000 flags=M db=0 cmd=ping\n"
        "id=2 addr=10.0.0.5:40000 flags=N db=0 cmd=client|list\n"
        "id=3 addr=127.0.0.1:41000 flags=N db=0 cmd=info\n"
        "id=5 addr=10.0.2.7:43000 name=sentinel-98e9ebe5-pubsub flags=P db=0 cmd=subscribe\n"
        "id=4 addr=10.0.1.9:52000 flags=N db=9 cmd=get\n"
    )
    env = cast("Environment", FakeEnv({}, clients))
    assert redis.app_connections(env, replica) == ["10.0.1.9:52000"]
    env = cast("Environment", FakeEnv({"pods": [replica]}, f"role:slave\n{clients}"))
    assert redis.replica_app_connections(env) == {"redis-ha-1": ["10.0.1.9:52000"]}
    app = {"metadata": {"name": "openzaak-worker-1"}, "status": {"podIP": "10.0.1.9"}}
    env = cast("Environment", FakeEnv({"pods": [replica, app]}, f"role:slave\n{clients}"))
    assert redis.replica_app_connections(env) == {"redis-ha-1": ["10.0.1.9:52000 (openzaak-worker-1)"]}


def test_sentinel_and_redis_pods_are_told_apart_by_role():
    sentinel = pod("redis-ha-s-0", {"app": "redis-ha", "role": "sentinel"}, ["true"])
    sentinel_028 = pod("redis-ha-s-1", {"app": "redis-ha-s", "role": "sentinel"}, ["true"])
    replica = pod("redis-ha-0", {"app": "redis-ha", "role": "replication"}, ["true"])
    other = pod("other-s-0", {"app": "other-s", "role": "sentinel"}, ["true"])
    env = cast("Environment", FakeEnv({"pods": [sentinel, sentinel_028, replica, other]}))
    assert redis.sentinel_pods(env) == [sentinel, sentinel_028]
    assert redis.redis_pods(env) == [replica]


class FakeWriter:
    def __init__(self, out):
        self.out: str = out

    def communicate(self, timeout):
        assert timeout > redis.WRITE_SECONDS
        return self.out, None


def test_acknowledged_writes_are_the_numbers_answered_ok():
    out = (
        "1 10.00 OK\n2 10.20 Could not connect to Redis at redis-ha-master:6379\nTerminated\n3 12.40 \n"
        "4 12.60 READONLY You can't write\n5 12.80 OK\n"
    )
    writes = redis.writer_writes(cast("subprocess.Popen[str]", FakeWriter(out)))
    assert [(write.number, write.uptime) for write in writes] == [(1, 10.0), (2, 10.2), (3, 12.4), (4, 12.6), (5, 12.8)]
    assert redis.acknowledged_writes(writes) == [1, 5]


def writes(*lines):
    return [redis.Write(number, uptime, acknowledged=ok) for number, (uptime, ok) in enumerate(lines, 1)]


def test_loss_window_is_the_old_masters_last_second_before_the_first_failure_after_the_stop():
    # A failure before the stop, OKs until 13.0 (also after the stop at 12.5), the failover gap, the new master.
    found = writes(
        (10.0, True), (10.2, False), (11.8, True), (12.0, True), (12.6, True), (13.0, True), (15.0, False), (17.0, True)
    )
    assert redis.loss_window(found, stopped_at=12.5) == [4, 5, 6]
    assert redis.loss_window(found, stopped_at=20.0) == []
    assert redis.loss_window(writes((12.0, True), (13.0, False)), stopped_at=11.0) == [1]
    assert redis.loss_window(writes((12.0, False), (13.0, False)), stopped_at=11.0) == []


def test_uptime_reads_the_pods_clock():
    fake = FakeEnv({}, "107149.26\n")
    replica = pod("redis-ha-2", {"app": "redis-ha"}, ["true"])
    assert redis.uptime(cast("Environment", fake), replica) == pytest.approx(107149.26)
    args, kwargs = fake.kube.calls[0]
    assert args[:4] == ("exec", "pod/redis-ha-2", "-c", "redis-ha")
    assert "/proc/uptime" in str(args[-1])
    assert kwargs == {"namespace": "ns"}


def test_missing_writes_are_the_keys_the_master_lacks():
    master = pod("redis-ha-1", {"app": "redis-ha"}, ["true"])
    fake = FakeEnv({}, "1\n\n3\n")
    assert redis.missing_writes(cast("Environment", fake), master, "p-", [1, 2, 3, 4]) == [2, 4]
    args, _ = fake.kube.calls[0]
    assert "MGET p-1 p-2 p-3 p-4" in str(args[-1])
    assert redis.missing_writes(cast("Environment", fake), master, "p-", []) == []


def test_start_writer_runs_the_loop_in_the_pod(monkeypatch, env_factory):
    started = []
    monkeypatch.setattr(redis, "start_process", lambda command: started.append(command) or "process")
    writer = redis.start_writer(env_factory(), pod("redis-ha-2", {"app": "redis-ha"}, ["true"]), "p-")
    assert writer == "process"
    command = started[0]
    start = command.index("exec")
    assert command[start : start + 4] == ["exec", "pod/redis-ha-2", "-c", "redis-ha"]
    assert command[-2:] == [str(redis.WRITE_SECONDS), "p-"]


def test_delete_writes_deletes_every_possible_key():
    fake = FakeEnv({}, "3")
    redis.delete_writes(cast("Environment", fake), pod("redis-ha-1", {"app": "redis-ha"}, ["true"]), "p-")
    args, _ = fake.kube.calls[0]
    assert f"p-{redis.WRITE_SECONDS * 5 + 1}" in str(args[-1])


def test_replication_state_summarises_info_replication():
    replica = pod("redis-ha-1", {"app": "redis-ha", "role": "replication"}, ["true"])
    out = "# Replication\nrole:slave\nmaster_host:redis-ha-0\nmaster_link_status:up\nmaster_repl_offset:42\n"
    env = cast("Environment", FakeEnv({"pods": [replica]}, out))
    assert redis.replication_state(env) == {
        "redis-ha-1": "role=slave master_host=redis-ha-0 master_link_status=up master_repl_offset=42"
    }


def test_placement_names_the_node_of_each_redis_sentinel_and_labeller_pod():
    replica = pod("redis-ha-0", {"app": "redis-ha", "role": "replication"}, ["true"], node="n1")
    sentinel = pod("redis-ha-s-0", {"app": "redis-ha", "role": "sentinel"}, ["true"], node="n2")
    labeller = pod("redis-ha-labeller-x", {"app.kubernetes.io/name": redis.LABELLER}, ["true"], node="n1")
    other = pod("openzaak-x", {"app.kubernetes.io/name": "openzaak"}, ["true"], node="n3")
    env = cast("Environment", FakeEnv({"pods": [replica, sentinel, labeller, other]}))
    assert redis.placement(env) == {"redis-ha-0": "n1", "redis-ha-s-0": "n2", "redis-ha-labeller-x": "n1"}


def test_labeller_logs_and_master_changes():
    labeller = pod("redis-ha-labeller-x", {"app.kubernetes.io/name": redis.LABELLER}, ["true"])
    out = (
        "2026-11-24T10:00:01Z fence: redis-ha-0 (10.0.0.1) paused for writes, sentinel s0 promotes redis-ha-1\n"
        "2026-11-24T10:00:02Z master change: redis-ha-1 is master behind redis-ha-master (labelled master before:"
        " redis-ha-0)\n"
    )
    fake = FakeEnv({"pods": [labeller]}, out)
    logs = redis.labeller_logs(cast("Environment", fake), "2026-11-24T10:00:00Z")
    assert logs == {"redis-ha-labeller-x": out}
    args, kwargs = fake.kube.calls[0]
    assert args == ("logs", "pod/redis-ha-labeller-x", "--since-time=2026-11-24T10:00:00Z")
    assert kwargs == {"namespace": "ns"}
    assert redis.master_changes(out) == ["redis-ha-1"]
