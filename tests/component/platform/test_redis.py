"""Redis HA: redis-ha-master points at exactly the pod that is Redis' master, also when the master pod or node goes."""

from __future__ import annotations

from datetime import UTC
from datetime import datetime
from typing import TYPE_CHECKING

import pytest

from podiumd_tests.defects import DefectSymptomError
from podiumd_tests.defects import symptom
from podiumd_tests.json_data import section
from podiumd_tests.kube import metadata_name
from podiumd_tests.process import start_process
from podiumd_tests.redis import LOSS_WINDOW_SECONDS
from podiumd_tests.redis import MASTER_LABEL
from podiumd_tests.redis import MASTER_SERVICE
from podiumd_tests.redis import TAKEOVER_SECONDS
from podiumd_tests.redis import acknowledged_writes
from podiumd_tests.redis import delete_writes
from podiumd_tests.redis import is_master_role_checked
from podiumd_tests.redis import labeller_logs
from podiumd_tests.redis import loss_window
from podiumd_tests.redis import master_changes
from podiumd_tests.redis import master_pod
from podiumd_tests.redis import missing_writes
from podiumd_tests.redis import placement
from podiumd_tests.redis import redis_cli
from podiumd_tests.redis import redis_pods
from podiumd_tests.redis import replication_state
from podiumd_tests.redis import reported_role
from podiumd_tests.redis import sentinel_pods
from podiumd_tests.redis import start_writer
from podiumd_tests.redis import uptime
from podiumd_tests.redis import wait_for_takeover
from podiumd_tests.redis import writer_writes
from podiumd_tests.wait import wait_until
from podiumd_tests.workloads import ready_endpoints
from podiumd_tests.workloads import unhealthy_pods

if TYPE_CHECKING:
    import subprocess  # nosec B404  # type only

    from collections.abc import Callable

    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.redis import Takeover
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [pytest.mark.component, pytest.mark.requires("cluster")]
STALE_LABEL = pytest.mark.source(
    "podiumd-tests",
    "helm-charts #634 (IN-2961): a stale master label on a replica must not make redis-ha-master point at a slave.",
)
# The StatefulSet recreates the pod and the operator reattaches the replicas (about 30 s on minikube); on another
# node the pod's zonal disk must attach first.
RECOVERY_SECONDS = 300
FAILOVER_SOURCE = pytest.mark.source(
    "podiumd-tests",
    "podiumd-chart-24 (Jira IN-2869, IN-3210): a replica takes over when the master pod or its node goes.",
)
NO_FAILOVER = pytest.mark.xfail(
    strict=True,
    raises=DefectSymptomError,
    reason="[podiumd-chart-24] podiumd 4.10.1 and 4.11.0 run redis-ha (redis-operator 0.27.0) without Sentinel: no"
    " replica takes over, redis-ha-master waits for the recreated master pod; scheduled for PodiumD 4.11",
)


@STALE_LABEL
@pytest.mark.scenario("""
    Given Redis HA with the master readiness check
    When the roles the redis-ha pods report are read
    Then the service redis-ha-master has exactly one ready pod
    And that pod reports the role master
    And no pod labelled master reports another role
""")
def test_redis_ha_master_service_points_at_the_master(podiumd_env: Environment) -> None:
    """redis-ha-master has one ready endpoint, that pod reports role:master, and no master-labelled pod is a slave.

    The redis-operator skips NotReady pods when it fixes role labels, so a stale master label can stay on a replica;
    the readiness check of helm-charts #634 (masterReadinessCheck) keeps such a pod out of redis-ha-master.
    """
    pods = redis_pods(podiumd_env)
    if not pods:
        pytest.skip("no redis-ha pods")
    if not all(is_master_role_checked(p) for p in pods):
        pytest.skip("redis-ha has no masterReadinessCheck (helm-charts #634)")
    roles = {metadata_name(p): reported_role(podiumd_env, p) for p in pods}
    behind = ready_endpoints(podiumd_env, MASTER_SERVICE)
    assert len(behind) == 1, f"{MASTER_SERVICE} ready endpoints: {behind}"
    assert roles[behind[0]] == "master", roles
    labelled = [
        metadata_name(p) for p in pods if section(section(p, "metadata"), "labels").get(MASTER_LABEL) == "master"
    ]
    assert [p for p in labelled if roles[p] != "master"] == [], roles


def current_master(env: Environment) -> JsonObject:
    """Wait for the master; after a drain the old master's pod starts only once its node is uncordoned."""
    return wait_until(
        lambda: master_pod(env), timeout=RECOVERY_SECONDS, description=f"a master behind {MASTER_SERVICE}"
    )


def fail_over(
    env: Environment,
    registry: ResourceRegistry,
    record_property: Callable[[str, object], None],
    stop: Callable[[JsonObject], object],
    settle: Callable[[], object] | None = None,
) -> tuple[str, Takeover]:
    """Store a key on the master, stop it, and wait until a master that kept the key and all redis-ha pods are back.

    Returns the stopped master's name and the takeover. redis-ha-master never points at two pods or a replica, and
    every write it acknowledged is on the new master, apart from those of the old master's last LOSS_WINDOW_SECONDS,
    which are reported. settle runs after the takeover, before the wait for the pods.
    """
    pods = redis_pods(env)
    if len(pods) < 2:
        pytest.skip("redis-ha runs one replica")
    master = master_pod(env)
    assert master is not None, f"{MASTER_SERVICE} does not point at one master before the failover"
    key = registry.tagged("redis-failover")
    assert redis_cli(env, master, "SET", key, "kept").strip() == "OK"
    registry.add(f"redis key {key}", lambda: redis_cli(env, current_master(env), "DEL", key))
    prefix = registry.tagged("redis-write-")
    # The writer runs in a replica, preferably on another node than the master, so a drain does not evict it.
    node = section(master, "spec").get("nodeName")
    replicas = [pod for pod in pods if metadata_name(pod) != metadata_name(master)]
    replicas.sort(key=lambda pod: section(pod, "spec").get("nodeName") == node)
    writer = start_writer(env, replicas[0], prefix)
    registry.add(f"redis keys {prefix}*", lambda: delete_writes(env, current_master(env), prefix))
    before = replication_state(env)
    stopped_at = uptime(env, replicas[0])
    stop(master)
    with symptom():
        takeover = wait_for_takeover(env, str(section(master, "metadata").get("uid")), RECOVERY_SECONDS)
    assert redis_cli(env, takeover.master, "GET", key).strip() == "kept"
    assert takeover.problems == []
    if settle:
        settle()
    wait_until(
        lambda: len(redis_pods(env)) == len(pods) and not unhealthy_pods(redis_pods(env)),
        timeout=RECOVERY_SECONDS,
        description=f"{len(pods)} ready redis-ha pods",
    )
    writes = writer_writes(writer)
    acknowledged = acknowledged_writes(writes)
    assert acknowledged, "redis-ha-master acknowledged no write during the failover"
    lost = missing_writes(env, master_pod(env) or takeover.master, prefix, acknowledged)
    window = loss_window(writes, stopped_at)
    lost_text = (
        f"{len(lost)} of {len(acknowledged)} writes acknowledged through {MASTER_SERVICE} lost: {lost}; the old"
        f" master's last {LOSS_WINDOW_SECONDS:g} s: {window}; replication before the failover: {before}"
    )
    assert [number for number in lost if number not in window] == [], lost_text
    if lost:
        record_property("report", f"Asynchronous replication: {lost_text}.")
    return metadata_name(master), takeover


def expect_takeover(env: Environment, stopped: str, takeover: Takeover) -> None:
    """A replica, not the recreated pod, became master within TAKEOVER_SECONDS, and the stopped pod rejoins as a replica."""
    with symptom():
        new = metadata_name(takeover.master)
        assert new != stopped, f"{stopped} is master again after {takeover.seconds} s: no replica took over"
        assert takeover.seconds <= TAKEOVER_SECONDS, f"{new} took over after {takeover.seconds} s"
        # A recreated pod starts as a standalone master until Sentinel attaches it; the master label stays elsewhere.
        returned = next(pod for pod in redis_pods(env) if metadata_name(pod) == stopped)
        wait_until(
            lambda: reported_role(env, returned) == "slave",
            timeout=TAKEOVER_SECONDS,
            description=f"{stopped} back as a replica",
        )


@pytest.mark.destructive
@pytest.mark.usefixtures("several_replicas")
@pytest.mark.source(
    "podiumd-tests",
    "helm-charts #634 (IN-2961, IN-3225): after the master pod goes, redis-ha-master points at one master again.",
)
@FAILOVER_SOURCE
@NO_FAILOVER
@pytest.mark.scenario("""
    Given Redis HA runs several replicas and a key is stored on the master
    When the master pod is deleted
    Then a replica becomes master within 30 seconds and still holds the key
    And it holds every confirmed write, except ones the old master confirmed in its last second
    And redis-ha-master never points at two pods or at a replica
    And the deleted pod comes back as a replica
""")
def test_a_replica_takes_over_when_the_master_pod_is_deleted(
    podiumd_env: Environment, registry: ResourceRegistry, record_property: Callable[[str, object], None]
) -> None:
    """After the master pod is deleted, a replica that kept the data is master, and all pods are ready again."""
    stopped, takeover = fail_over(
        podiumd_env, registry, record_property, lambda master: podiumd_env.kube.delete("pod", metadata_name(master))
    )
    expect_takeover(podiumd_env, stopped, takeover)


@pytest.mark.destructive
@FAILOVER_SOURCE
@NO_FAILOVER
@pytest.mark.scenario("""
    Given Redis HA runs on several nodes and a key is stored on the master
    When the master's node is drained
    Then a replica becomes master within 30 seconds and still holds the key
    And it holds every confirmed write, except ones the old master confirmed in its last second
    And redis-ha-master never points at two pods or at a replica
    And once the node is back the old master returns as a replica
    And the labellers name only the new master, without relabelling in a loop
""")
def test_a_replica_takes_over_when_the_master_node_is_drained(
    podiumd_env: Environment, registry: ResourceRegistry, record_property: Callable[[str, object], None]
) -> None:
    """After `kubectl drain` of the master's node a replica takes over; the labellers relabel once, without a loop.

    The drain also evicts the Sentinel and labeller pods on that node, within their PodDisruptionBudgets.
    """
    if len(podiumd_env.kube.items("nodes")) < 2:
        pytest.skip(f"{podiumd_env.profile.name} has one node")
    before = placement(podiumd_env)
    since = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    drains: dict[str, subprocess.Popen[str]] = {}

    def drain(master: JsonObject) -> None:
        node = str(section(master, "spec").get("nodeName"))
        registry.add(f"uncordon {node}", lambda: podiumd_env.kube.run("uncordon", node))
        command = ("drain", node, "--ignore-daemonsets", "--delete-emptydir-data", f"--timeout={RECOVERY_SECONDS}s")
        drains[node] = start_process(podiumd_env.kube.command(*command))

    def uncordon() -> None:
        for node, process in drains.items():
            out, _ = process.communicate(timeout=RECOVERY_SECONDS + 60)
            assert process.returncode == 0, f"kubectl drain {node} failed: {out[-2000:]}"
            podiumd_env.kube.run("uncordon", node)

    stopped, takeover = fail_over(podiumd_env, registry, record_property, drain, uncordon)
    new = metadata_name(takeover.master)
    on_node = [name for name, node in before.items() if node in drains]
    record_property(
        "report", f"Drained {', '.join(drains)} with {', '.join(on_node)}; {new} took over after {takeover.seconds} s."
    )
    expect_takeover(podiumd_env, stopped, takeover)
    # Each Sentinel event of one failover logs the same change; a loop names another master in between.
    changes = {pod: master_changes(log) for pod, log in labeller_logs(podiumd_env, since).items()}
    assert any(changes.values()), f"no labeller logged {new} as master: {changes}"
    switches = {
        pod: [name for i, name in enumerate(names) if i == 0 or names[i - 1] != name] for pod, names in changes.items()
    }
    assert all(names in ([], [new]) for names in switches.values()), f"labeller master changes: {changes}"


@pytest.mark.destructive
@pytest.mark.usefixtures("several_replicas")
@FAILOVER_SOURCE
@pytest.mark.scenario("""
    Given Redis HA runs several replicas with Sentinel
    And a key is stored on the master
    When the master pod and one Sentinel are deleted together
    Then a replica becomes master within 30 seconds and still holds the key
    And it holds every confirmed write, except ones the old master confirmed in its last second
    And redis-ha-master never points at two pods or at a replica
""")
def test_a_replica_takes_over_when_the_master_and_a_sentinel_go(
    podiumd_env: Environment, registry: ResourceRegistry, record_property: Callable[[str, object], None]
) -> None:
    """With the master pod and one Sentinel deleted, the remaining Sentinels let a replica take over."""
    sentinels = sentinel_pods(podiumd_env)
    if len(sentinels) < 2:
        pytest.skip(f"redis-ha has {len(sentinels)} Sentinel pods (podiumd-chart-24)")

    def stop(master: JsonObject) -> None:
        podiumd_env.kube.delete("pod", metadata_name(sentinels[0]))
        podiumd_env.kube.delete("pod", metadata_name(master))

    stopped, takeover = fail_over(podiumd_env, registry, record_property, stop)
    expect_takeover(podiumd_env, stopped, takeover)
