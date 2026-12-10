"""Cilium network policy (phase 1): a non-allowlisted pod cannot reach a protected backend.

The chart's ingress allow-lists let only named clients reach redis-ha, Elasticsearch, Solr, ZooKeeper,
OpenBao, frankgateway-etcd, ClamAV, the ZAC office converter and Frank!Gateway's admin API. This asserts the policy blocks a pod that
is not on the list, and records the policy drop. Without a drop recorder covering it (recorded_drops here,
not the whole run) the deny would not be visible. Skips where Cilium is absent.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from podiumd_tests.cilium import describe_drops
from podiumd_tests.cilium import recorded_drops
from podiumd_tests.kube import KubeError
from podiumd_tests.pytest_plugin import requiring

if TYPE_CHECKING:
    from pathlib import Path

    from podiumd_tests.environment import Environment

pytestmark = [
    pytest.mark.component,
    pytest.mark.requires("cilium", "cluster"),
    pytest.mark.source(
        "podiumd-tests",
        "Checks that the ingress allow-lists of the network policy block a pod that is not on the list.",
    ),
]

# A pod not on any backend allow-list (it has nc); protected backends and their ports.
ATTACKER = "ptest-bootstrap-mock-server"
# APISIX's Admin API; only Frank!Gateway's seed and sync jobs may reach it.
GATEWAY_ADMIN_PORT = "9180"
TARGETS = [
    pytest.param("redis-ha-master", "6379", id="redis"),
    requiring("frankgateway", "frankgateway-outway", GATEWAY_ADMIN_PORT, test_id="frankgateway-outway-admin"),
    requiring("inway", "frankgateway-inway", GATEWAY_ADMIN_PORT, test_id="frankgateway-inway-admin"),
]


@pytest.mark.parametrize(("host", "port"), TARGETS)
@pytest.mark.scenario("""
    Given a pod that is not on the network policy's allow-list of Redis or of Frank!Gateway's admin API
    When the pod opens a TCP connection to redis-ha or to the admin API of the outway or the inway
    Then the connection fails
    And Cilium records a policy drop of that connection
""")
def test_network_policy_blocks_a_non_allowlisted_pod(
    podiumd_env: Environment, tmp_path: Path, host: str, port: str
) -> None:
    """From a pod off the allow-list a TCP connect to the backend is denied, and the drop is recorded."""
    kube = podiumd_env.kube
    drops = tmp_path / "cilium-drops.jsonl"
    with recorded_drops(kube, drops), pytest.raises(KubeError):  # nc exits non-zero: the SYN is dropped
        kube.run("exec", f"deployment/{ATTACKER}", "--", "nc", "-w", "4", "-z", host, port)
    denied = [line for line in describe_drops(kube, drops) if f":{port}" in line and ATTACKER in line]
    assert denied, (
        f"the blocked connection to {host}:{port} left no policy drop; recorded: {describe_drops(kube, drops)}"
    )
