"""Are the workloads up and deployed with care? Ported from MK/PI test_pods.py (see workloads, hygiene)."""

from __future__ import annotations

import re

from typing import TYPE_CHECKING

import pytest

from podiumd_tests.components import deployed_components
from podiumd_tests.defects import DefectSymptomError
from podiumd_tests.defects import expect_environment_issue
from podiumd_tests.defects import symptom
from podiumd_tests.hygiene import OTHER_POD_KINDS
from podiumd_tests.hygiene import baseline_violations
from podiumd_tests.hygiene import disks_in_one_zone
from podiumd_tests.hygiene import hosting_scope
from podiumd_tests.hygiene import is_hosted_component
from podiumd_tests.hygiene import literal_secrets
from podiumd_tests.hygiene import missing_other_requests
from podiumd_tests.hygiene import missing_probes
from podiumd_tests.hygiene import missing_requests
from podiumd_tests.hygiene import node_zones
from podiumd_tests.hygiene import on_one_node
from podiumd_tests.hygiene import selecting_nothing
from podiumd_tests.hygiene import unpinned_images
from podiumd_tests.hygiene import without_disruption_budget
from podiumd_tests.json_data import section
from podiumd_tests.kube import metadata_name
from podiumd_tests.redis import REDIS_HA
from podiumd_tests.workloads import KEYCLOAKS
from podiumd_tests.workloads import failed_jobs
from podiumd_tests.workloads import is_chart_older_than
from podiumd_tests.workloads import replica_drift
from podiumd_tests.workloads import unhealthy_pods
from podiumd_tests.workloads import unready_workloads

if TYPE_CHECKING:
    from collections.abc import Callable

    from podiumd_tests.environment import Environment

pytestmark = [pytest.mark.smoke, pytest.mark.cluster, pytest.mark.requires("cluster")]


@pytest.mark.source(
    "MK test_pods.py",
    "Pod health after every deploy: every pod Running with all containers Ready, or Succeeded for one-shot Jobs.",
)
@pytest.mark.source(
    "PI test_pods.py",
    "Pod health checks adapted from podiumd-minikube for a real podiumd-infra estate's pod set.",
)
@pytest.mark.source(
    "TA smoke/00-environment-preflight.spec.ts",
    "Preflight that detects dead infrastructure before the suite runs; 00f checks the ZAC pod is 2/2 Ready.",
)
@pytest.mark.source(
    "EX tests/smoke/00-environment-preflight.spec.ts",
    "Preflight that detects dead infrastructure before the suite runs; 00f checks the ZAC pod is 2/2 Ready.",
)
@pytest.mark.scenario("""
    When the environment's Deployments and StatefulSets are read
    Then each has all its wanted replicas ready
""")
@pytest.mark.check_env(
    "platform", "read the events of the workload's pods (kubectl describe) and fix the cause", blocks=True
)
def test_workloads_ready(podiumd_env: Environment) -> None:
    """Every Deployment and StatefulSet has all wanted replicas ready."""
    not_ready = unready_workloads(podiumd_env.workloads())
    assert not not_ready, f"not ready: {not_ready}"


@pytest.mark.source(
    "podiumd-tests",
    "A chaos test that scales a component to 0 and is stopped before it restores it leaves the component down.",
)
@pytest.mark.scenario("""
    When the Deployments and StatefulSets of the Helm releases are read
    Then each runs the number of replicas its release sets
""")
@pytest.mark.check_env("platform", "scale the workload back to its release's replicas, or redeploy the release")
def test_workloads_have_their_helm_replicas(podiumd_env: Environment) -> None:
    """Every Deployment and StatefulSet of a Helm release runs the replicas its release sets."""
    drift = replica_drift(podiumd_env)
    assert not drift, f"replicas differ from Helm: {drift}"


@pytest.mark.source(
    "MK test_pods.py",
    "Pod health after every deploy: every pod Running with all containers Ready, or Succeeded for one-shot Jobs.",
)
@pytest.mark.source(
    "PI test_pods.py",
    "Pod health checks adapted from podiumd-minikube for a real podiumd-infra estate's pod set.",
)
@pytest.mark.scenario("""
    When the environment's long-running pods are read
    Then each pod is Running with all its containers ready
""")
@pytest.mark.check_env(
    "platform", "read the pod's events and logs (kubectl describe, kubectl logs) and fix the cause", blocks=True
)
def test_pods_healthy(podiumd_env: Environment) -> None:
    """Every long-running pod is Running with all containers ready (catches a stuck 1/2 sidecar)."""
    unhealthy = unhealthy_pods(podiumd_env.items("pods"))
    assert not unhealthy, f"unhealthy pods: {unhealthy}"


@pytest.mark.source(
    "MK test_pods.py",
    "Pod health after every deploy: every pod Running with all containers Ready, or Succeeded for one-shot Jobs.",
)
@pytest.mark.source(
    "PI test_pods.py",
    "Pod health checks adapted from podiumd-minikube for a real podiumd-infra estate's pod set.",
)
@pytest.mark.scenario("""
    When the environment's Jobs are read
    Then no setup Job failed
    And the latest run of each CronJob did not fail
""")
@pytest.mark.check_env(
    "platform", "read the Job's logs, fix the cause and rerun the Job with helm upgrade", blocks=True
)
def test_jobs_succeeded(podiumd_env: Environment) -> None:
    """No setup Job failed, and the latest run of each CronJob did not fail."""
    keycloaks = podiumd_env.items(KEYCLOAKS) if "keycloak-operator" in podiumd_env.deployment_names else []
    failed = failed_jobs(podiumd_env.items("jobs"), keycloaks, podiumd_env.items("cronjobs"))
    assert not failed, f"failed jobs: {failed}"


@pytest.mark.source(
    "podiumd-tests",
    "Pod templates meet the Kubernetes Pod Security Standard baseline: no host access, privileged or capabilities.",
)
@pytest.mark.scenario("""
    When the pod templates of the environment's workloads are read
    Then none uses host namespaces, host paths or host ports
    And none runs privileged or adds capabilities
""")
def test_pods_meet_the_baseline_security_standard(podiumd_env: Environment) -> None:
    """No pod template uses host namespaces, host paths or ports, privileged mode or extra capabilities."""
    found = [v for w in podiumd_env.workloads() for v in baseline_violations(w)]
    assert not found, found


@pytest.mark.source(
    "podiumd-tests",
    "Flags images without a tag or tagged latest, so a restart cannot change what runs.",
)
@pytest.mark.scenario("""
    When the images of the environment's workloads are read
    Then each has a tag other than latest, or a digest
""")
def test_images_are_pinned(podiumd_env: Environment) -> None:
    """Every image has a tag other than latest, or a digest, so a restart cannot change what runs."""
    found = [i for w in podiumd_env.workloads() for i in unpinned_images(w)]
    assert not found, found


@pytest.mark.source(
    "podiumd-tests",
    "Flags containers without a CPU or memory request, so the scheduler places them by size.",
)
@pytest.mark.scenario("""
    When the containers of the environment's workloads are read
    Then each requests CPU and memory
""")
@pytest.mark.check_env("platform", "set resources.requests of the container in the release's values")
def test_containers_request_cpu_and_memory(request: pytest.FixtureRequest, podiumd_env: Environment) -> None:
    """Every container requests CPU and memory, so the scheduler places it by size."""
    found = [m for w in podiumd_env.workloads() for m in missing_requests(w)]
    expect_environment_issue(request, podiumd_env, "externalspodiumd-7", "OpenTelemetry collector without requests")
    with symptom():
        assert not found, sorted(set(found))


@pytest.mark.source(
    "podiumd-tests",
    "Lists init containers and containers of DaemonSets, CronJobs and Jobs without a CPU or memory request.",
)
# Not strict: an environment whose values set these requests passes. The run's summary lists what was found.
@pytest.mark.xfail(
    strict=False,
    raises=DefectSymptomError,
    reason="[open-inwoner-12] sub-charts of podiumd 4.11.0 have no values key for the requests of init containers and"
    " Jobs (also pabc-3, kiss-8; podiumd-chart-68 below monitoring-logging 1.0.19, helm-charts #829);"
    " not yet reported upstream",
)
@pytest.mark.scenario("""
    When the init containers and the containers of the environment's DaemonSets, CronJobs and Jobs are read
    Then each requests CPU and memory
""")
def test_init_and_job_containers_request_cpu_and_memory(
    podiumd_env: Environment, report_property: Callable[[str, object], None]
) -> None:
    """Every init container and every container of a DaemonSet, CronJob or Job requests CPU and memory."""
    found = missing_other_requests(podiumd_env)
    if found:
        report_property("report", f"Without a CPU or memory request: {', '.join(found)}.")
    with symptom():
        assert not found, found


@pytest.mark.source(
    "podiumd-tests",
    "Keycloak with more than one replica needs a PodDisruptionBudget, so a node drain keeps one instance running.",
)
@pytest.mark.requires("keycloak")
# Not strict: an estate that sets keycloak.podDisruptionBudget.enabled passes.
@pytest.mark.xfail(
    strict=False,
    reason="[podiumd-chart-7] podiumd 4.10.0's Keycloak PodDisruptionBudget is off by default"
    " (keycloak.podDisruptionBudget.enabled), so a node drain can stop both instances",
)
@pytest.mark.usefixtures("several_replicas")
@pytest.mark.scenario("""
    Given Keycloak runs more than one instance
    When the PodDisruptionBudgets are read
    Then one covers Keycloak's instances
""")
def test_keycloak_instances_have_a_disruption_budget(podiumd_env: Environment) -> None:
    """Keycloak's instances have a PodDisruptionBudget, so a node drain keeps one running."""
    keycloak = [w for w in podiumd_env.workloads() if metadata_name(w) == "keycloak"]
    if not keycloak or all(section(w, "spec").get("replicas", 1) == 1 for w in keycloak):
        pytest.skip("Keycloak runs one instance")
    assert not without_disruption_budget(keycloak, podiumd_env.items("poddisruptionbudgets"))


@pytest.mark.source(
    "podiumd-tests",
    "helm-charts #634 (IN-2961, IN-3225): redis-ha's replicas need a PodDisruptionBudget, so a node drain keeps a master.",
)
@pytest.mark.usefixtures("several_replicas")
@pytest.mark.scenario("""
    Given Redis HA runs more than one replica
    When the PodDisruptionBudgets are read
    Then one covers the redis-ha replicas
""")
def test_redis_ha_replicas_have_a_disruption_budget(request: pytest.FixtureRequest, podiumd_env: Environment) -> None:
    """redis-ha's replicas have a PodDisruptionBudget (redis-ha-replication), so a node drain keeps one running."""
    if is_chart_older_than(podiumd_env, (4, 10, 0)):
        request.applymarker(
            pytest.mark.xfail(
                strict=True,
                reason="podiumd before 4.10.0 has no PodDisruptionBudget for redis-ha (redis-operator.redis-ha.pdb,"
                " helm-charts #634)",
            )
        )
    redis = [w for w in podiumd_env.workloads() if metadata_name(w) == REDIS_HA]
    if not redis or all(section(w, "spec").get("replicas", 1) == 1 for w in redis):
        pytest.skip("redis-ha runs one replica")
    assert not without_disruption_budget(redis, podiumd_env.items("poddisruptionbudgets"))


@pytest.mark.source(
    "podiumd-tests",
    "redis-operator 0.28.1 labels the sentinel pods app=redis-ha-s while the chart's NetworkPolicy, PDB and spread"
    " still select app=redis-ha: a selector that matches no pod protects nothing.",
)
@pytest.mark.scenario("""
    When the PodDisruptionBudgets, NetworkPolicies and topology spreads are read
    Then each selects the pods of a workload in its namespace
""")
def test_disruption_budgets_network_policies_and_spreads_select_pods(podiumd_env: Environment) -> None:
    """Every PodDisruptionBudget, NetworkPolicy and topology spread selects the pods of a workload."""
    workloads = [*podiumd_env.workloads(), *(item for kind in OTHER_POD_KINDS for item in podiumd_env.items(kind))]
    selectors = [*podiumd_env.items("poddisruptionbudgets"), *podiumd_env.items("networkpolicies")]
    assert not selecting_nothing(selectors, workloads)


@pytest.mark.source(
    "podiumd-tests",
    "helm-charts #895 (IN-1425): web pods and Celery workers prefer different nodes, so one node failure or drain no"
    " longer takes out every pod of an app.",
)
# Placement differs per rollout: seen after 2 of 2 upgrades on kees00 (4 nodes); a pod scheduled alone does spread.
@pytest.mark.xfail(
    strict=False,
    raises=DefectSymptomError,
    reason="[podiumd-chart-76] helm-charts #895: after a rolling update an app's web pods and worker can all run on one"
    " node, because the old ReplicaSet's pods still match the preferred anti-affinity; [podiumd-chart-79] redis-ha's"
    " zonal disks can all be in one zone, so its pods share the zone's only node; not reported upstream",
)
@pytest.mark.scenario("""
    Given the cluster has more than one node
    When the workloads with several replicas and a spread rule are read
    Then the pods of each run on more than one node
""")
def test_spread_workloads_run_on_more_than_one_node(podiumd_env: Environment) -> None:
    """Every workload with several replicas and a spread rule has its running pods on more than one node."""
    nodes = podiumd_env.kube.items("nodes")
    if len(nodes) < 2:  # a spread needs two nodes
        pytest.skip(f"{podiumd_env.profile.name} has {len(nodes)} node")
    crowded = on_one_node(podiumd_env.workloads(), podiumd_env.items("pods"))
    with symptom():
        assert crowded == []


@pytest.mark.source(
    "podiumd-tests",
    "A zonal disk keeps its pod in its zone: replicas whose disks share one zone go down together with that zone or its"
    " last node (podiumd-chart-79).",
)
# Not strict: a cluster whose scheduler put the first pods in several zones has its disks there.
@pytest.mark.xfail(
    strict=False,
    raises=DefectSymptomError,
    reason="[podiumd-chart-79] podiumd 4.11.0 spreads redis-ha only over nodes, so its zonal disks can all be created in"
    " one zone; not reported upstream",
)
@pytest.mark.scenario("""
    Given the cluster has nodes in more than one zone
    When the disks of the workloads with several replicas and a spread rule are read
    Then the disks of each are in more than one zone, so losing one zone leaves a replica running
""")
def test_spread_workloads_have_disks_in_more_than_one_zone(podiumd_env: Environment) -> None:
    """No replicated, spread workload has all its zonal volumes in one zone."""
    zones = node_zones(podiumd_env.kube.items("nodes"))
    if len(zones) < 2:  # a zone spread needs two zones
        pytest.skip(f"{podiumd_env.profile.name} has nodes in {len(zones)} zone")
    found = disks_in_one_zone(
        podiumd_env.workloads(),
        podiumd_env.items("pods"),
        podiumd_env.items("persistentvolumeclaims"),
        podiumd_env.kube.items("persistentvolumes"),
    )
    with symptom():
        assert found == []


# Containers the podiumd chart ships without probes (podiumd-chart-48): the Maykin apps' and ZAC's nginx and
# ZAC's office converter.
UNPROBED = re.compile(
    r"^(\w+-)?(openarchiefbeheer|openbeheer|openformulieren|openinwoner|openklant|openzaak|zac)-nginx/|^zac-office-converter/"
)


@pytest.mark.source(
    "hosting COMP014.2-probe-config", "Applications MUST implement liveness, readiness and startup probes."
)
@pytest.mark.xfail(
    strict=True,
    raises=DefectSymptomError,
    reason="[podiumd-chart-48] podiumd 4.11.0: the nginx of Open Archiefbeheer, Open Beheer, Open Formulieren, Open"
    " Inwoner, Open Klant, Open Zaak and ZAC has no readiness probe, and ZAC's office converter no probe at all;"
    " not reported upstream",
)
@pytest.mark.scenario("""
    When the PodiumD workloads that a Service sends traffic to are read
    Then each serving container has a liveness and a readiness probe
""")
def test_serving_containers_have_liveness_and_readiness_probes(podiumd_env: Environment) -> None:
    """Every serving container of a PodiumD component has both probes; operators and test doubles are left out."""
    workloads, objects = hosting_scope(podiumd_env, [podiumd_env.profile.kube.namespace])
    found = [m for w in workloads if is_hosted_component(w) for m in missing_probes(w, objects["services"])]
    assert [m for m in found if not UNPROBED.search(m)] == []
    with symptom():
        assert found == []


@pytest.mark.source("hosting COMP012-secrets", "Secret/sensitive information MUST be written to the K8s secrets store.")
@pytest.mark.scenario("""
    When the environment variables of the PodiumD workloads are read
    Then none sets a password, secret, token or key by value
""")
def test_credentials_come_from_secrets(request: pytest.FixtureRequest, podiumd_env: Environment) -> None:
    """No env var of a PodiumD component that holds a credential has a literal value instead of a secretKeyRef."""
    workloads, _ = hosting_scope(podiumd_env, [podiumd_env.profile.kube.namespace])
    if "zgw-office-addin" in deployed_components([metadata_name(workload) for workload in workloads]):
        request.applymarker(
            pytest.mark.xfail(
                strict=True,
                raises=DefectSymptomError,
                reason="[zgw-office-addin-2] the zgw-office-addin chart (podiumd 4.11.0) puts JWT_SECRET and"
                " MSAL_SECRET in the backend Deployment by value, readable by anyone who may get Deployments; not"
                " reported upstream",
            )
        )
    found = [s for w in workloads if is_hosted_component(w) for s in literal_secrets(w)]
    assert [s for s in found if not s.startswith("zgw-office-addin-backend/")] == []
    with symptom():
        assert found == []
