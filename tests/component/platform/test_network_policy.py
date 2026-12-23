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
from podiumd_tests.wait import wait_until
from podiumd_tests.workloads import service_ports

if TYPE_CHECKING:
    from collections.abc import Callable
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
# APISIX's Admin API; only Frank!Gateway's seed and sync jobs may reach it. Gone without etcd (helm-charts #884).
GATEWAY_ADMIN_PORT = "9180"
# A few connection attempts, each up to nc's 4 s.
DROP_TIMEOUT = 40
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
    podiumd_env: Environment, tmp_path: Path, need_bootstrap: Callable[..., None], host: str, port: str
) -> None:
    """From a pod off the allow-list a TCP connect to the backend is denied, and the drop is recorded."""
    need_bootstrap("infra-mock-server")
    kube = podiumd_env.kube
    service = kube.get_optional("service", host)
    if port == GATEWAY_ADMIN_PORT and not any(str(found.get("port")) == port for found in service_ports(service or {})):
        pytest.skip(f"{host} has no Admin API port {port}: Frank!Gateway runs without etcd")
    drops = tmp_path / "cilium-drops.jsonl"

    def connect_and_find_drop() -> list[str]:
        # The monitors print nothing when they attach, so the first attempts may come before they listen.
        with pytest.raises(KubeError):  # nc exits non-zero: the SYN is dropped
            kube.run("exec", f"deployment/{ATTACKER}", "--", "nc", "-w", "4", "-z", host, port)
        return [line for line in describe_drops(kube, drops) if f":{port}" in line and ATTACKER in line]

    with recorded_drops(kube, drops):
        wait_until(
            connect_and_find_drop,
            timeout=DROP_TIMEOUT,
            description=f"a recorded policy drop of {ATTACKER} to {host}:{port}",
        )
