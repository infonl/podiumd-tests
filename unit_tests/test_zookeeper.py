"""ZooKeeper members, quorum and their one-by-one replacement."""

from __future__ import annotations

import json

import pytest

from podiumd_tests.kube import Kube
from podiumd_tests.zookeeper import SRVR
from podiumd_tests.zookeeper import has_quorum
from podiumd_tests.zookeeper import members
from podiumd_tests.zookeeper import quorum
from podiumd_tests.zookeeper import quorum_problems
from podiumd_tests.zookeeper import replace_members
from podiumd_tests.zookeeper import run_in
from podiumd_tests.zookeeper import server_mode

CLUSTER = {"metadata": {"name": "zk", "namespace": "podiumd"}, "spec": {"replicas": 3}}
ANSWER = "Zookeeper version: 3.9.4\nLatency min/avg/max: 0/0.5/3\nMode: follower\nNode count: 42\n"


def test_server_mode_reads_the_mode_line():
    assert server_mode(ANSWER) == "follower"


def test_server_mode_without_a_mode_line():
    assert server_mode("srvr is not executed because it is not in the whitelist.") is None


def test_one_leader_and_followers_is_a_quorum():
    assert quorum_problems({"zk-0": "follower", "zk-1": "leader", "zk-2": "follower"}, CLUSTER) == []


@pytest.mark.parametrize(
    ("modes", "expected"),
    [
        ({"zk-0": "leader", "zk-1": "follower"}, ["2 members, spec.replicas 3"]),
        ({"zk-0": "follower", "zk-1": "follower", "zk-2": "follower"}, ["0 leaders"]),
        (
            {"zk-0": "leader", "zk-1": "standalone", "zk-2": None},
            ["zk-1: mode standalone", "zk-2: mode None"],
        ),
    ],
)
def test_quorum_problems(modes, expected):
    assert quorum_problems(modes, CLUSTER) == expected


def test_members_are_the_pods_labelled_with_the_cluster(fake_runner):
    pods = {"items": [{"metadata": {"name": "zk-1"}}, {"metadata": {"name": "zk-0"}}]}
    fake_runner.answers["get pods -l app=zk"] = (0, json.dumps(pods))
    assert members(Kube("ctx", "other", fake_runner), CLUSTER) == ["zk-0", "zk-1"]
    assert "--namespace podiumd" in " ".join(fake_runner.calls[0])


def test_run_in_execs_bash_in_the_zookeeper_container(fake_runner):
    fake_runner.answers["exec zk-0 -c zookeeper -- bash -c"] = (0, ANSWER)
    assert server_mode(run_in(Kube("ctx", "podiumd", fake_runner), CLUSTER, "zk-0", SRVR)) == "follower"


def test_quorum_asks_each_member_with_srvr(fake_runner):
    pods = {"items": [{"metadata": {"name": f"zk-{n}", "uid": str(n)}} for n in range(3)]}
    fake_runner.answers["get pods -l app=zk"] = (0, json.dumps(pods))
    fake_runner.answers["exec zk-0 "] = (0, "Mode: leader\n")
    fake_runner.answers["exec zk-"] = (0, ANSWER)
    assert quorum(Kube("ctx", "podiumd", fake_runner), CLUSTER) == []


def test_has_quorum_is_false_while_a_member_cannot_be_asked(fake_runner):
    pods = {"items": [{"metadata": {"name": "zk-0"}}]}
    fake_runner.answers["get pods -l app=zk"] = (0, json.dumps(pods))
    fake_runner.answers["exec zk-0 "] = (1, "container not found")
    assert has_quorum(Kube("ctx", "podiumd", fake_runner), CLUSTER) is False


def test_replace_members_goes_from_the_highest_ordinal_down(fake_runner, env_factory, monkeypatch):
    pods = {"items": [{"metadata": {"name": f"zk-{n}"}} for n in range(3)]}
    fake_runner.answers["get pods -l app=zk"] = (0, json.dumps(pods))
    fake_runner.answers["exec zk-0 "] = (0, "Mode: leader\n")
    fake_runner.answers["exec zk-"] = (0, ANSWER)
    replaced = []
    monkeypatch.setattr("podiumd_tests.zookeeper.replace_pod", lambda _env, pod, _timeout: replaced.append(pod))
    replace_members(env_factory(), CLUSTER, 1)
    assert [pod["metadata"]["name"] for pod in replaced] == ["zk-2", "zk-1", "zk-0"]
