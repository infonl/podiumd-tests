"""ZAC's ZooKeeper ensemble and its operator: quorum, AdminServer off, operator probes."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from podiumd_tests import zookeeper
from podiumd_tests.hygiene import absent_probes
from podiumd_tests.kube import metadata_name
from podiumd_tests.workloads import pod_containers

if TYPE_CHECKING:
    from podiumd_tests.environment import Environment

pytestmark = [
    pytest.mark.component,
    pytest.mark.requires("zac", "cluster"),
    pytest.mark.source(
        "podiumd-tests",
        "The operator's own e2e tests run a test ensemble from kustomize; these check the ensemble ZAC's Solr uses.",
    ),
]

OPERATOR = "zookeeper-operator"


@pytest.fixture(name="ensembles")
def fixture_ensembles(podiumd_env: Environment) -> list[dict[str, object]]:
    """The environment's ZookeeperClusters; skips without one."""
    found = podiumd_env.items(zookeeper.KIND)
    if not found:
        pytest.skip(f"no ZookeeperCluster on {podiumd_env.profile.name}")
    return found


@pytest.mark.scenario("""
    Given ZAC's ZooKeeper ensemble
    When each member is asked for its state
    Then the ensemble has as many members as it should
    And exactly one member leads while the others follow
""")
def test_zookeeper_ensemble_has_a_quorum(podiumd_env: Environment, ensembles: list[dict[str, object]]) -> None:
    """Every ZookeeperCluster runs spec.replicas members: one leader, the others followers."""
    kube = podiumd_env.kube
    problems = {
        metadata_name(cluster): found
        for cluster in ensembles
        if (
            found := zookeeper.quorum_problems(
                {
                    pod: zookeeper.server_mode(zookeeper.run_in(kube, cluster, pod, zookeeper.SRVR))
                    for pod in zookeeper.members(kube, cluster)
                },
                cluster,
            )
        )
    }
    assert problems == {}


@pytest.mark.scenario("""
    Given ZAC's ZooKeeper ensemble
    When each member's AdminServer port is opened from inside the member
    Then the connection is refused
""")
def test_zookeeper_admin_server_is_off(podiumd_env: Environment, ensembles: list[dict[str, object]]) -> None:
    """No ZooKeeper member answers on the AdminServer port: its Jetty is off."""
    kube = podiumd_env.kube
    answered = [
        f"{pod}: curl exit {code}"
        for cluster in ensembles
        for pod in zookeeper.members(kube, cluster)
        if (code := zookeeper.run_in(kube, cluster, pod, zookeeper.ADMIN_PROBE).strip()) != zookeeper.CURL_REFUSED
    ]
    assert answered == [], f"AdminServer port {zookeeper.ADMIN_PORT} not refused"


@pytest.mark.scenario("""
    Given the ZooKeeper operator
    When its container is read
    Then it has a startup, a liveness and a readiness probe
""")
def test_zookeeper_operator_has_probes(podiumd_env: Environment) -> None:
    """The operator's container has startup, liveness and readiness probes; it has no Service the hosting check reads."""
    if OPERATOR not in podiumd_env.deployment_names:
        pytest.skip(f"{OPERATOR} is not deployed in this environment")
    deployment = podiumd_env.kube.get_json("deployment", OPERATOR)
    containers = pod_containers(deployment, with_init=False)
    assert absent_probes(deployment, containers, ("startupProbe", "livenessProbe", "readinessProbe")) == []
