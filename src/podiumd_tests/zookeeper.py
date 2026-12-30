"""ZooKeeper ensembles of the ZookeeperCluster operator: members, quorum and AdminServer."""

from __future__ import annotations

import re

from collections import Counter
from functools import partial
from typing import TYPE_CHECKING

from podiumd_tests.json_data import entries
from podiumd_tests.json_data import section
from podiumd_tests.kube import KubeError
from podiumd_tests.kube import metadata_name
from podiumd_tests.kube import metadata_namespace
from podiumd_tests.wait import wait_until
from podiumd_tests.workloads import replace_pod

if TYPE_CHECKING:
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.kube import Kube

KIND = "zookeeperclusters"
# The custom resource that owns the ensemble's StatefulSet, and the operator's Deployment.
OWNER_KIND = "ZookeeperCluster"
OPERATOR = "zookeeper-operator"
CONTAINER = "zookeeper"
CLIENT_PORT = 2181
ADMIN_PORT = 8080
# The four-letter word srvr over bash's /dev/tcp: the image has no nc.
SRVR = f"exec 3<>/dev/tcp/127.0.0.1/{CLIENT_PORT}; echo srvr >&3; cat <&3"
# curl's exit code: 7 is a refused connection, 0 an answer.
ADMIN_PROBE = f"curl -sS --max-time 2 -o /dev/null http://127.0.0.1:{ADMIN_PORT}/commands/stat 2>/dev/null; echo $?"
CURL_REFUSED = "7"
QUORUM_MODES = frozenset(("leader", "follower"))
_MODE = re.compile(r"^Mode: (\w+)$", re.MULTILINE)


def run_in(kube: Kube, cluster: JsonObject, pod: str, script: str) -> str:
    """Run a bash script in a member's zookeeper container; return its stdout."""
    namespace = metadata_namespace(cluster)
    return kube.run("exec", pod, "-c", CONTAINER, "--", "bash", "-c", script, namespace=namespace)


def member_pods(kube: Kube, cluster: JsonObject) -> list[JsonObject]:
    """Return the ensemble's pods by name; the operator labels them app=<cluster>."""
    pods = kube.get_json("pods", "-l", f"app={metadata_name(cluster)}", namespace=metadata_namespace(cluster))
    return sorted(entries(pods.get("items")), key=metadata_name)


def members(kube: Kube, cluster: JsonObject) -> list[str]:
    """Return the names of the ensemble's pods."""
    return [metadata_name(pod) for pod in member_pods(kube, cluster)]


def quorum(kube: Kube, cluster: JsonObject) -> list[str]:
    """Return why the ensemble has no quorum now; empty when it has one."""
    modes = {pod: server_mode(run_in(kube, cluster, pod, SRVR)) for pod in members(kube, cluster)}
    return quorum_problems(modes, cluster)


def has_quorum(kube: Kube, cluster: JsonObject) -> bool:
    """Whether the ensemble has a quorum; False while a member cannot be asked."""
    try:
        return not quorum(kube, cluster)
    except KubeError:
        return False


def replace_members(env: Environment, cluster: JsonObject, timeout: float) -> None:
    """Replace the members one by one, highest ordinal first as a StatefulSet rollout does, each after a quorum.

    The operator's spec.triggerRollingRestart does not stick on an ensemble the solr-operator owns: it reverts
    the pod annotation the restart writes, after the first member.
    """
    for pod in reversed(member_pods(env.kube, cluster)):
        replace_pod(env, pod, timeout)
        wait_until(partial(has_quorum, env.kube, cluster), timeout=timeout, description="a ZooKeeper quorum")


def server_mode(srvr: str) -> str | None:
    """Return the Mode line of srvr's answer (leader, follower, standalone); None without one."""
    found = _MODE.search(srvr)
    return found.group(1) if found else None


def quorum_problems(modes: dict[str, str | None], cluster: JsonObject) -> list[str]:
    """Return why the members' modes are no quorum of spec.replicas: one leader and the rest followers."""
    replicas = section(cluster, "spec").get("replicas")
    leaders = Counter(modes.values())["leader"]
    odd = {pod: mode for pod, mode in modes.items() if mode not in QUORUM_MODES}
    problems = [f"{pod}: mode {mode}" for pod, mode in odd.items()]
    if leaders != 1:
        problems.insert(0, f"{leaders} leaders")
    if len(modes) == replicas:
        return problems
    return [f"{len(modes)} members, spec.replicas {replicas}", *problems]
