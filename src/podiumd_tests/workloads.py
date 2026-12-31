"""Health of the Kubernetes workloads, judged from `kubectl get -o json` items.

Ported from podiumd-minikube and podiumd-infra tests/test_pods.py. Instead of
a list of one-shot Job name prefixes (which differs per chart version and
estate), pods are judged by their owner: pods of a Job count through the Job,
and only the latest Job of each CronJob counts, as older runs are history.
"""

from __future__ import annotations

import base64
import gzip
import json
import re

from contextlib import ExitStack
from contextlib import contextmanager
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from datetime import timedelta
from itertools import chain
from itertools import starmap
from typing import TYPE_CHECKING
from typing import NamedTuple
from typing import cast

import pytest
import yaml

from podiumd_tests.components import COMPONENTS
from podiumd_tests.defects import DefectSymptomError
from podiumd_tests.django_snippets import run_snippet
from podiumd_tests.json_data import JsonObject
from podiumd_tests.json_data import entries
from podiumd_tests.json_data import json_object
from podiumd_tests.json_data import section
from podiumd_tests.kube import KubeError
from podiumd_tests.kube import is_condition_true
from podiumd_tests.kube import metadata_labels
from podiumd_tests.kube import metadata_name
from podiumd_tests.kube import metadata_namespace
from podiumd_tests.responses import is_root_answering
from podiumd_tests.results import new_run_id
from podiumd_tests.results import run_tag
from podiumd_tests.wait import WaitTimeoutError
from podiumd_tests.wait import wait_until

if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Collection
    from collections.abc import Generator
    from collections.abc import Mapping
    from collections.abc import Sequence

    import requests

    from podiumd_tests.environment import Environment
    from podiumd_tests.kube import Kube

type Item = JsonObject

GOOD_POD_PHASES = frozenset(("Running", "Succeeded"))
# app labels of workloads that are no part of PodiumD. deploy-warmup: podiumd-infra's node pre-scale
# placeholder during a deploy (scripts/prescale-warmup.sh), whose pause pods are meant to stay Pending.
FOREIGN_APPS = frozenset(("deploy-warmup",))
# Seconds a stopped or restarted component's root gets to answer.
ROOT_TIMEOUT = 10.0
# Longest deployed_build entry shown; podiumd-minikube's object map `charts` is longer.
BUILD_ENTRY_LIMIT = 200


def pod_spec(workload: JsonObject) -> JsonObject:
    """Return the spec of the workload's pod template; of a CronJob, that of its Job."""
    return section(_pod_template(workload), "spec")


def pod_labels(workload: JsonObject) -> JsonObject:
    """Return the labels of the workload's pod template; of a CronJob, those of its Job."""
    return section(section(_pod_template(workload), "metadata"), "labels")


def _pod_template(workload: JsonObject) -> JsonObject:
    spec = section(workload, "spec")
    job = section(section(spec, "jobTemplate"), "spec")
    return section(job or spec, "template")


def service_ports(service: JsonObject) -> list[JsonObject]:
    """Return the port entries of a Service."""
    return entries(section(service, "spec").get("ports"))


def pod_containers(workload: JsonObject, *, with_init: bool) -> list[JsonObject]:
    """Return the containers of the workload's pod template, init containers first when asked."""
    pod = pod_spec(workload)
    found = entries(pod.get("containers"))
    return [*entries(pod.get("initContainers")), *found] if with_init else found


def _main_deployment(env: Environment, deployments: Mapping[str, Item], component: str) -> Item | None:
    try:
        return deployments[env.deployment_for(component)]
    except KubeError:  # the component has no main deployment
        return None


def component_versions(env: Environment, components: Sequence[str]) -> dict[str, tuple[int, ...]]:
    """Versions of the components' main deployments, e.g. {"ita": (3, 3, 4)}; unknown ones are left out.

    The numeric image tag; for an image pinned by digest only (podiumd-infra), the version the image itself
    states (_image_release); else Helm's app.kubernetes.io/version label, which is the sub-chart's appVersion
    and can lag behind the image.
    """
    deployments = {metadata_name(deployment): deployment for deployment in env.items("deployments")}
    found: dict[str, tuple[int, ...]] = {}
    for component in components:
        workload = _main_deployment(env, deployments, component)
        if workload is None:
            continue
        version = image_version(workload)
        if version is None:
            label = str(metadata_labels(workload).get("app.kubernetes.io/version", ""))
            version = parse_version(_image_release(env, component, metadata_name(workload))) or parse_version(label)
        if version:
            found[component] = version
    return found


def image_version(workload: JsonObject) -> tuple[int, ...] | None:
    """Return the first version image tag of the workload's containers: "repo:v0.27.0@sha256:..." -> (0, 27, 0)."""
    for container in pod_containers(workload, with_init=False):
        name = str(container.get("image")).partition("@")[0]
        # "repo@sha256:..." has no tag; a ":" before the last "/" is a registry port.
        tag = name.rpartition(":")[2] if ":" in name.rpartition("/")[2] else ""
        version = parse_version(tag.removeprefix("v"))
        if version:
            return version
    return None


def parse_version(value: str) -> tuple[int, ...] | None:
    """Return "4.11.0" as (4, 11, 0); None for anything but dotted numbers."""
    if not re.fullmatch(r"\d+(\.\d+)+", value):
        return None
    return tuple(int(part) for part in value.split("."))


# Images without a version variable: the Python package whose __version__ ("v2.4.9") states it.
VERSION_PACKAGES = {"openinwoner": ("/app/src", "open_inwoner")}


def _image_release(env: Environment, component: str, deployment: str) -> str:
    """Return the version a deployment's image states, or "" when the pod cannot tell.

    Maykin images set RELEASE, ZAC sets VERSION_NUMBER; Open Inwoner sets RELEASE empty.
    """
    variables = 'echo "${RELEASE:-$VERSION_NUMBER}"'
    try:
        found = env.kube.exec(deployment, "sh", "-c", variables, timeout=30).strip()
    except KubeError:
        found = ""
    if found:
        return found
    if component not in VERSION_PACKAGES:
        return ""
    path, package = VERSION_PACKAGES[component]
    code = f"import sys; sys.path.insert(0, {path!r}); import {package}; print({package}.__version__)"
    try:
        printed = env.kube.exec(deployment, "python", "-c", code, timeout=60)
    except KubeError:
        return ""
    lines = printed.strip().splitlines()
    return lines[-1].removeprefix("v") if lines else ""


def chart_version(env: Environment) -> str | None:
    """Return the podiumd chart's version: Helm's app.kubernetes.io/version label on podiumd's own ConfigMaps.

    None when no ConfigMap has it or the cluster is unreachable.
    """
    try:
        config_maps = env.items("configmaps")
    except KubeError:
        return None
    for config_map in config_maps:
        labels = metadata_labels(config_map)
        if labels.get("app.kubernetes.io/name") == "podiumd" and labels.get("app.kubernetes.io/version"):
            return str(labels["app.kubernetes.io/version"])
    return None


def deployed_build(env: Environment) -> dict[str, str]:
    """Return the one-line entries of the ConfigMap setting deployed_build names ("namespace/name"); {} when unreadable.

    The deployer records there what the chart version hides, such as a local chart checkout. Entries over
    BUILD_ENTRY_LIMIT characters are left out.
    """
    namespace, _, name = env.profile.settings.get("deployed_build", "").partition("/")
    if not name:
        return {}
    try:
        data = section(env.kube.get_json("configmap", name, namespace=namespace), "data")
    except KubeError:
        return {}
    texts = {key: str(value) for key, value in data.items()}
    short = {key: text for key, text in texts.items() if len(text) <= BUILD_ENTRY_LIMIT}
    return {key: text for key, text in short.items() if "\n" not in text}


def expect_defect(  # noqa: PLR0913  # one marker
    request: pytest.FixtureRequest,
    env: Environment,
    component: str,
    affected: Callable[[tuple[int, ...]], bool],
    *,
    raises: type[BaseException] = DefectSymptomError,
    reason: str,
    strict: bool = True,
) -> None:
    """Mark the test an xfail when the deployed component's version is affected; an unknown version is not."""
    version = component_versions(env, [component]).get(component)
    if version is not None and affected(version):
        request.applymarker(pytest.mark.xfail(strict=strict, raises=raises, reason=reason))


def deployed_release(env: Environment, component: str) -> str:
    """Return the version of the component's deployed image, e.g. "2.5.1"; skips when its deployment states none."""
    version = component_versions(env, [component]).get(component)
    if version is None:
        pytest.skip(f"the {component} Deployment states no version: no version tag or label")
    return ".".join(map(str, version))


def is_older_than(env: Environment, component: str, version: tuple[int, ...]) -> bool:
    """Return whether the deployed component is older than `version`; False when its version is unknown."""
    found = component_versions(env, [component]).get(component)
    return found is not None and found < version


def skip_older_than(env: Environment, component: str, version: tuple[int, ...], behaviour: str) -> None:
    """Skip the test when the deployed component is older than `version`; an unknown version runs it."""
    found = component_versions(env, [component]).get(component)
    if found is not None and found < version:
        shown = ".".join(map(str, found))
        wanted = ".".join(map(str, version))
        pytest.skip(f"{component} {shown} is older than {wanted}: {behaviour}")


def is_chart_older_than(env: Environment, version: tuple[int, ...]) -> bool:
    """Whether the deployed podiumd chart is older than `version`; True when its version is unknown."""
    found = parse_version(chart_version(env) or "")
    return found is None or found < version


def owner_kinds(item: Item) -> set[str]:
    """Return the kinds of the objects that own the item."""
    return {str(owner.get("kind")) for owner in entries(section(item, "metadata").get("ownerReferences"))}


def _owner_name(item: Item, kind: str) -> str | None:
    owners = entries(section(item, "metadata").get("ownerReferences"))
    names = (str(owner.get("name")) for owner in owners if owner.get("kind") == kind)
    return next(names, None)


def _int(value: object) -> int:
    return value if isinstance(value, int) else 0


# Set on a workload while a test has it scaled: "<tag> <replicas before>"; sweep restores it once the tag is stale.
SCALED_FROM = "podiumd-tests/scaled-from"


def is_scaled_to(workload: Item, count: int, *, ready: bool = True) -> bool:
    """Whether the workload's controller has seen its spec and runs `count` pods, all ready unless `ready` is False."""
    metadata, status = section(workload, "metadata"), section(workload, "status")
    seen = _int(status.get("observedGeneration")) >= _int(metadata.get("generation"))
    pods = _int(status.get("replicas"))
    counted = _int(status.get("readyReplicas" if ready else "replicas"))
    return seen and {pods, counted} == {count}


def wait_scaled(kube: Kube, workload: str, count: int, timeout: int, *, ready: bool = True) -> None:
    """Wait until the workload ("deployment/openzaak") runs `count` pods, all ready unless `ready` is False."""
    wait_until(
        lambda: is_scaled_to(kube.get_json(workload), count, ready=ready),
        timeout=timeout,
        interval=5,
        description=f"{workload} at {count} {'ready ' if ready else ''}pods",
    )


def restore(kube: Kube, workload: str, replicas: int, timeout: int, *, ready: bool = True) -> None:
    """Scale the workload back to `replicas` and wait for its pods, then remove SCALED_FROM."""
    kube.run("scale", workload, f"--replicas={replicas}")
    wait_scaled(kube, workload, replicas, timeout, ready=ready)
    kube.run("annotate", workload, f"{SCALED_FROM}-")


@contextmanager
def scaled(kube: Kube, workload: str, replicas: int, timeout: int = 300, *, ready: bool = True) -> Generator[None]:
    """Run the block with the workload ("deployment/openzaak") at `replicas`; afterwards restore its replicas.

    Both wait for the pods, ready unless `ready` is False. SCALED_FROM records the replicas until they are restored.
    """
    before = _int(section(kube.get_json(workload), "spec").get("replicas"))
    kube.run("annotate", "--overwrite", workload, f"{SCALED_FROM}={run_tag(new_run_id())} {before}")
    with ExitStack() as stack:
        stack.callback(restore, kube, workload, before, timeout, ready=ready)
        kube.run("scale", workload, f"--replicas={replicas}")
        wait_scaled(kube, workload, replicas, timeout, ready=ready)
        yield


def workload_ref(env: Environment, name: str) -> str | None:
    """Return "kind/name" of the Deployment or StatefulSet called `name` ("statefulset/clamav"), None if absent."""
    found = [item for item in env.workloads() if metadata_name(item) == name]
    return f"{str(found[0].get('kind')).lower()}/{name}" if found else None


def component_workload(env: Environment, component: str) -> str | None:
    """Return "kind/name" of the component's first Deployment or StatefulSet by its names; None if absent."""
    found = (workload_ref(env, name) for name in COMPONENTS[component].deployment_prefixes)
    return next((ref for ref in found if ref), None)


def scaled_leftovers(env: Environment) -> list[tuple[str, str, int]]:
    """Return each workload that carries SCALED_FROM: ("statefulset/redis-ha", its tag, the replicas to restore).

    StatefulSets come first, so an operator is restored after the StatefulSet it manages.
    """
    workloads = env.workloads([env.profile.kube.namespace])
    items = sorted(workloads, key=lambda item: item.get("kind") != "StatefulSet")
    found: list[tuple[str, str, int]] = []
    for item in items:
        annotations = section(section(item, "metadata"), "annotations")
        tag, _, replicas = str(annotations.get(SCALED_FROM, "")).rpartition(" ")
        workload = f"{str(item.get('kind')).lower()}/{metadata_name(item)}"
        if replicas.isdigit():
            found.append((workload, tag, int(replicas)))
    return found


# Set on a Django Deployment while a test has changed fields of a django-solo model, one key per model:
# "<tag> <JSON {model, record of snippet solo_config}>"; sweep sets the fields back once the tag is stale.
SOLO_CHANGED = "podiumd-tests/solo-"


def _solo_key(model: str) -> str:
    return f"{SOLO_CHANGED}{model.rsplit('.', 1)[-1].lower()}"


@contextmanager
def solo_changed(kube: Kube, deployment: str, model: str, fields: dict[str, object]) -> Generator[None]:
    """Run the block with fields of a django-solo model set in the Deployment; afterwards set back what it changed.

    Not for secret fields: anyone who may read the Deployment reads the record.
    """
    params: dict[str, object] = {"action": "apply", "configs": {model: fields}}
    record = section(cast("JsonObject", run_snippet(kube, deployment, "solo_config", params)), "record")
    with ExitStack() as stack:
        stack.callback(restore_solo, kube, deployment, model, record)
        change = json.dumps({"model": model, "record": record})
        kube.run(
            "annotate",
            "--overwrite",
            f"deployment/{deployment}",
            f"{_solo_key(model)}={run_tag(new_run_id())} {change}",
        )
        yield


def restore_solo(kube: Kube, deployment: str, model: str, record: JsonObject) -> None:
    """Set back the recorded fields that still hold the value set, then remove the Deployment's SOLO_CHANGED key."""
    params: dict[str, object] = {"action": "remove", "configs": {model: section(record, "applied")}, "record": record}
    run_snippet(kube, deployment, "solo_config", params)
    kube.run("annotate", f"deployment/{deployment}", f"{_solo_key(model)}-")


class SoloChange(NamedTuple):
    """A change of a django-solo model that a SOLO_CHANGED key records."""

    deployment: str
    tag: str
    model: str
    record: JsonObject


def solo_leftovers(env: Environment) -> list[SoloChange]:
    """Return each change a SOLO_CHANGED key records."""
    found: list[SoloChange] = []
    for item in env.workloads([env.profile.kube.namespace]):
        annotations = section(section(item, "metadata"), "annotations")
        for key, value in annotations.items():
            if item.get("kind") == "Deployment" and key.startswith(SOLO_CHANGED):
                tag, _, recorded = str(value).partition(" ")
                change = cast("JsonObject", json.loads(recorded))
                model, record = str(change["model"]), section(change, "record")
                found.append(SoloChange(metadata_name(item), tag, model, record))
    return found


@dataclass(frozen=True)
class Operated:
    """A StatefulSet that an operator's custom resource owns, and the operator's Deployment."""

    statefulset: str
    operator: str


def operated(env: Environment, owner_kind: str, operator: str) -> Operated | None:
    """Return the StatefulSet a custom resource of `owner_kind` owns, with the operator; None without either."""
    owned = (item for item in env.kube.items("statefulsets") if owner_kind in owner_kinds(item))
    statefulset = next(map(metadata_name, owned), None)
    deployments = set(map(metadata_name, env.kube.items("deployments")))
    return Operated(statefulset, operator) if statefulset and operator in deployments else None


@contextmanager
def operated_down(kube: Kube, target: Operated, timeout: int) -> Generator[None]:
    """Run the block with the operator, then its StatefulSet, at 0; afterwards wait until all its pods are ready.

    The operator stops first: it would scale its StatefulSet back. It starts after the StatefulSet's pods are back,
    before they are ready: a readiness gate of the operator (Solr's isNotStopped) keeps them unready until then.
    """
    statefulset = f"statefulset/{target.statefulset}"
    with scaled(kube, f"deployment/{target.operator}", 0), scaled(kube, statefulset, 0, timeout, ready=False):
        yield
    replicas = _int(section(kube.get_json(statefulset), "spec").get("replicas"))
    wait_scaled(kube, statefulset, replicas, timeout)


def replace_pod(env: Environment, pod: Item, timeout: float) -> None:
    """Delete the pod, then wait until its workload runs as many pods as before, all ready."""
    workload, uid = pod_workload(pod), section(pod, "metadata").get("uid")

    def pods() -> list[Item]:
        return [found for found in entries(env.items("pods")) if pod_workload(found) == workload]

    count = len(pods())
    # Without waiting: the pod's graceful shutdown can outlast kubectl's timeout.
    env.kube.run("delete", "pod", metadata_name(pod), "--wait=false", namespace=metadata_namespace(pod))

    def is_replaced() -> bool:
        current = pods()
        gone = uid not in {section(found, "metadata").get("uid") for found in current}
        return gone and len(current) == count and not unhealthy_pods(current)

    wait_until(is_replaced, timeout=timeout, description=f"a ready replacement of pod {metadata_name(pod)}")


def wait_for_workloads(env: Environment, timeout: float) -> list[str]:
    """Wait until every Deployment and StatefulSet is ready; return those still not ready after timeout."""
    try:
        wait_until(lambda: not unready_workloads(env.workloads()), timeout=timeout, description="every workload ready")
    except WaitTimeoutError:
        return unready_workloads(env.workloads())
    return []


def ready_endpoints(env: Environment, service: str) -> list[str]:
    """Return the names of the pods behind the Service's ready endpoint addresses."""
    found = [endpoint for endpoint in env.items("endpoints") if metadata_name(endpoint) == service]
    subsets = [subset for endpoint in found for subset in entries(endpoint.get("subsets"))]
    return [
        str(section(address, "targetRef").get("name"))
        for subset in subsets
        for address in entries(subset.get("addresses"))
    ]


def variable_config_maps(deployment: JsonObject) -> set[str]:
    """Return the ConfigMaps the deployment's containers read variables from."""
    found: set[str] = set()
    for container in pod_containers(deployment, with_init=True):
        whole = [section(ref, "configMapRef") for ref in entries(container.get("envFrom"))]
        values = [section(variable, "valueFrom") for variable in entries(container.get("env"))]
        keys = [section(value, "configMapKeyRef") for value in values]
        found |= {str(ref.get("name")) for ref in (*whole, *keys) if ref}
    return found


def component_variables(env: Environment, component: str) -> dict[str, set[str]]:
    """Return the variables the component's main deployment sets, inline or from its ConfigMaps: name -> values."""
    deployment = env.deployment_for(component)
    found = [item for item in env.items("deployments") if metadata_name(item) == deployment]
    data = {metadata_name(item): section(item, "data") for item in env.items("configmaps")}
    containers = [container for item in found for container in pod_containers(item, with_init=False)]
    inline = [variable for container in containers for variable in entries(container.get("env"))]
    pairs = [(str(variable["name"]), variable["value"]) for variable in inline if "value" in variable]
    maps = [data.get(config_map, {}) for item in found for config_map in variable_config_maps(item)]
    pairs += [pair for config_map in maps for pair in config_map.items()]
    variables: dict[str, set[str]] = {}
    for name, value in pairs:
        variables.setdefault(name, set()).add(str(value))
    return variables


# A Java app switches its OpenTelemetry SDK on with this system property, which the JVM reads from these variables.
OTEL_JVM_ON = "-Dotel.sdk.disabled=false"
JAVA_OPTION_VARIABLES = ("_JAVA_OPTIONS", "JAVA_TOOL_OPTIONS", "JAVA_OPTS")


def is_otel_on(variables: Mapping[str, set[str]]) -> bool:
    """Whether the variables switch OpenTelemetry on: OTEL_SDK_DISABLED false, or the JVM option OTEL_JVM_ON."""
    if {value.lower() for value in variables.get("OTEL_SDK_DISABLED", set())} == {"false"}:
        return True
    options = [value for name in JAVA_OPTION_VARIABLES for value in variables.get(name, set())]
    return any(OTEL_JVM_ON in value.split() for value in options)


def database_pod(env: Environment) -> Item | None:
    """Return the one pod behind the in-cluster Service named by Open Zaak's DB_HOST; None for an outside database."""
    hosts = component_variables(env, "openzaak").get("DB_HOST", set())
    if len(hosts) != 1 or "." in next(iter(hosts)):
        return None
    behind = ready_endpoints(env, hosts.pop())
    pods = [pod for pod in env.items("pods") if metadata_name(pod) in behind]
    return pods[0] if len(pods) == 1 else None


# Environment variables of a container: name -> value.
type Variables = Mapping[str, str]


def one_off_job(cronjob: JsonObject, job: str, env: Variables) -> dict[str, object]:
    """Return a Job manifest named `job` from the CronJob's template, with env set in each of its containers."""
    spec: dict[str, object] = json.loads(json.dumps(section(cronjob, "spec").get("jobTemplate", {})))["spec"]
    pod = section(section(spec, "template"), "spec")
    for container in entries(pod.get("containers")):
        _set_env(cast("dict[str, object]", container), env)
    metadata = {"name": job, "namespace": metadata_namespace(cronjob)}
    return {"apiVersion": "batch/v1", "kind": "Job", "metadata": metadata, "spec": spec}


def _set_env(container: dict[str, object], env: Variables) -> None:
    """Set the variables in a container's env, replacing any of the same name."""
    kept = [variable for variable in entries(container.get("env")) if variable.get("name") not in env]
    container["env"] = kept + [{"name": name, "value": value} for name, value in env.items()]


def run_cronjob(kube: Kube, cronjob: str, job: str, timeout: int = 300, env: Variables | None = None) -> None:
    """Run the CronJob once now, as Job `job` (env: variables set in its containers); waits, then deletes the Job.

    The Job is not owned by the CronJob (as `kubectl create job --from` would make it): an owned Job counts for
    the CronJob's history limit and pushes out its last successful Job.
    """
    kube.apply(one_off_job(kube.get_json("cronjob", cronjob), job, env or {}))
    _wait_then_delete(kube, job, timeout)


# Labels Kubernetes adds to a Job's pod template; a copy must not carry the original's.
_JOB_LABELS = ("controller-uid", "job-name", "batch.kubernetes.io/controller-uid", "batch.kubernetes.io/job-name")


def rerun_job(kube: Kube, source: Item, job: str, timeout: int) -> None:
    """Run a copy of the Job manifest `source` as Job `job`; waits for it to complete, then deletes the copy."""
    spec = cast("dict[str, object]", json.loads(json.dumps(source["spec"])))
    spec.pop("selector", None)
    template = cast("dict[str, object]", spec["template"])
    labels = cast("dict[str, str]", section(template, "metadata").get("labels", {}))
    template["metadata"] = {"labels": {key: value for key, value in labels.items() if key not in _JOB_LABELS}}
    kube.apply({"apiVersion": "batch/v1", "kind": "Job", "metadata": {"name": job}, "spec": spec})
    _wait_then_delete(kube, job, timeout)


def _wait_then_delete(kube: Kube, job: str, timeout: int) -> None:
    """Wait for Job `job` to complete, its log in the error when it does not; delete it either way."""
    try:
        kube.run("wait", "--for=condition=complete", f"job/{job}", f"--timeout={timeout}s", timeout=timeout + 10)
    except KubeError as error:
        error.add_note(_job_log(kube, job))
        raise
    finally:
        kube.delete("job", job)


def cronjob_ending(env: Environment, suffix: str) -> str | None:
    """Return the name of the environment's first CronJob whose name ends with suffix (charts prefix the release)."""
    return next((name for name in map(metadata_name, env.items("cronjobs")) if name.endswith(suffix)), None)


def _job_log(kube: Kube, job: str) -> str:
    """Return the last lines a Job's container wrote; its previous run when it restarts."""
    for previous in ([], ["--previous"]):
        with suppress(KubeError):
            log = kube.run("logs", f"job/{job}", "--tail=60", *previous)
            if log:
                return f"log of job/{job}:\n{log}"
    return f"no log of job/{job}"


def _is_foreign(item: Item) -> bool:
    return metadata_labels(item).get("app") in FOREIGN_APPS


def unready_workloads(items: Sequence[Item]) -> list[str]:
    """Deployments and StatefulSets with fewer ready replicas than wanted, as "name ready/wanted"."""
    found: list[str] = []
    for item in items:
        if _is_foreign(item):
            continue
        replicas = section(item, "spec").get("replicas", 1)
        wanted = replicas if isinstance(replicas, int) else 1
        ready = _int(section(item, "status").get("readyReplicas"))
        if ready < wanted:
            kind = item.get("kind", "?")
            found.append(f"{kind}/{metadata_name(item)} {ready}/{wanted}")
    return found


def unready_statefulset(kube: Kube, name: str) -> list[str]:
    """Return ["StatefulSet/<name> ready/wanted"] when not all its pods are ready; empty when they are."""
    return unready_workloads([kube.get_json("statefulset", name)])


def helm_replicas(env: Environment, namespaces: Sequence[str] | None = None) -> dict[str, int]:
    """Replicas of each Deployment and StatefulSet in the deployed Helm releases, by "namespace/Kind/name".

    Helm keeps a release as base64 of gzipped JSON inside the Secret's base64 data. A manifest without
    replicas is left out: Helm then keeps whatever the cluster has, so the release sets no number.
    """
    found: dict[str, int] = {}
    for namespace in env.namespaces if namespaces is None else namespaces:
        releases = env.kube.get_json("secrets", "-l", "owner=helm,status=deployed", namespace=namespace)
        for secret in entries(releases.get("items")):
            found.update(_release_replicas(secret, namespace))
    return found


def _release_replicas(secret: Item, namespace: str) -> dict[str, int]:
    """Replicas of the Deployments and StatefulSets of the Helm release in this Secret."""
    found: dict[str, int] = {}
    for where, doc in _release_docs(secret, namespace):
        if doc.get("kind") in {"Deployment", "StatefulSet"}:
            replicas = section(doc, "spec").get("replicas")
            if replicas is not None:
                found[f"{where}/{doc['kind']}/{metadata_name(doc)}"] = _int(replicas)
    return found


def _release(secret: Item) -> Item:
    """Return the Helm release in this Secret."""
    data = base64.b64decode(base64.b64decode(str(section(secret, "data").get("release", ""))))
    return json_object(json.loads(gzip.decompress(data)))


# How long pod restarts log start-up errors after a Helm revision ended: measured 2 minutes.
ROLLOUT = timedelta(minutes=10)


def deploy_windows(env: Environment) -> list[tuple[datetime, datetime]]:
    """Return (start, end + ROLLOUT) of each Helm revision in the environment's namespaces; [] when unreadable.

    A revision starts with the creation of its Helm Secret and ends at its label modifiedAt (deployed or failed);
    a fresh install on minikube runs 21 minutes. Without the label the end is the start.
    """
    try:
        secrets = [
            secret
            for namespace in env.namespaces
            for secret in entries(env.kube.get_json("secrets", "-l", "owner=helm", namespace=namespace).get("items"))
        ]
    except KubeError:
        return []
    windows: list[tuple[datetime, datetime]] = []
    for secret in secrets:
        metadata = section(secret, "metadata")
        created = str(metadata.get("creationTimestamp", ""))
        if not created:
            continue
        start = datetime.fromisoformat(created)
        modified = str(section(metadata, "labels").get("modifiedAt", ""))
        end = datetime.fromtimestamp(int(modified), tz=start.tzinfo) if modified.isdigit() else start
        windows.append((start, max(start, end) + ROLLOUT))
    return sorted(windows)


def scale_down_windows(env: Environment) -> list[tuple[datetime, datetime]]:
    """Return (first, last + ROLLOUT) of each cluster autoscaler ScaleDown event in the cluster; [] when unreadable.

    The autoscaler logs ScaleDown on a node it drains and on each pod it evicts; Kubernetes keeps events 1 hour.
    """
    try:
        found = env.kube.get_json("events", "--field-selector", "reason=ScaleDown", all_namespaces=True)
    except KubeError:
        return []
    windows: list[tuple[datetime, datetime]] = []
    for event in entries(found.get("items")):
        first = str(event.get("firstTimestamp") or event.get("eventTime") or "")
        if not first:
            continue
        start = datetime.fromisoformat(first)
        last = str(event.get("lastTimestamp") or section(event, "series").get("lastObservedTime") or first)
        windows.append((start, max(start, datetime.fromisoformat(last)) + ROLLOUT))
    return sorted(windows)


def helm_releases(env: Environment) -> list[dict[str, object]]:
    """Return namespace, name, revision, chart and status of each Helm release in the environment's namespaces.

    Its newest revision, as `helm list` shows it, sorted by namespace and name; [] when unreadable.
    """
    rows: list[dict[str, object]] = []
    try:
        for namespace in env.namespaces:
            kept = env.kube.get_json("secrets", "-l", "owner=helm,status!=superseded", namespace=namespace)
            rows += [_release_row(namespace, _release(secret)) for secret in entries(kept.get("items"))]
    except KubeError:
        return []
    # A failed revision keeps its status after a later one: the highest revision of a release is its row.
    newest = {_release_key(row)[:2]: row for row in sorted(rows, key=_release_key)}
    return list(newest.values())


def _release_key(row: dict[str, object]) -> tuple[str, str, int]:
    return str(row["namespace"]), str(row["name"]), _int(row["revision"])


def _release_row(namespace: str, release: Item) -> dict[str, object]:
    chart = section(section(release, "chart"), "metadata")
    return {
        "namespace": namespace,
        "name": release.get("name"),
        "revision": _int(release.get("version")),
        "chart": f"{chart.get('name')}-{chart.get('version')}",
        "status": section(release, "info").get("status"),
    }


def _release_docs(secret: Item, namespace: str) -> list[tuple[str, Item]]:
    """(namespace, object) of each object in the manifest of the Helm release in this Secret."""
    release = _release(secret)
    docs = entries(list(yaml.safe_load_all(str(release.get("manifest", "")))))
    default = str(release.get("namespace") or namespace)
    return [(str(section(doc, "metadata").get("namespace") or default), doc) for doc in docs]


def release_objects(env: Environment, kind: str) -> list[Item]:
    """Return the objects of this kind that the deployed Helm releases in the environment's namespace render.

    For objects the cluster no longer has, e.g. a Job its ttlSecondsAfterFinished removed.
    """
    releases = env.kube.get_json("secrets", "-l", "owner=helm,status=deployed")
    return [
        doc
        for secret in entries(releases.get("items"))
        for _, doc in _release_docs(secret, env.kube.namespace)
        if doc.get("kind") == kind
    ]


def replica_drift(env: Environment, namespaces: Sequence[str] | None = None) -> list[str]:
    """Workloads whose replicas differ from their Helm release, as "Kind/name live (Helm n)".

    Catches a component a test scaled to 0 and never restored, which unready_workloads counts as 0/0 ready.
    Workloads an autoscaler drives are left out, and so are those whose release sets no replicas.
    """
    wanted = helm_replicas(env, namespaces)
    autoscaled: set[str] = set()
    for autoscaler in env.items("horizontalpodautoscalers", namespaces):
        ref = section(section(autoscaler, "spec"), "scaleTargetRef")
        target = f"{metadata_namespace(autoscaler)}/{ref.get('kind')}/{ref.get('name')}"
        autoscaled.add(target)
    found: list[str] = []
    for item in env.workloads(namespaces):
        key = f"{metadata_namespace(item)}/{item.get('kind')}/{metadata_name(item)}"
        if key in wanted and key not in autoscaled:
            live = _int(section(item, "spec").get("replicas", 1))
            if live != wanted[key]:
                name = f"{item.get('kind')}/{metadata_name(item)}"
                found.append(f"{name} {live} (Helm {wanted[key]})")
    return found


def unhealthy_pods(items: Sequence[Item]) -> list[str]:
    """Long-running pods that are not Running with all containers ready, as "name: reason".

    Pods of Jobs are left to failed_jobs; pods being deleted and FOREIGN_APPS are ignored.
    """
    found: list[str] = []
    for pod in items:
        if not _is_left_out(pod):
            found += _pod_problems(pod)
    return found


def _is_left_out(pod: Item) -> bool:
    deleted = bool(section(pod, "metadata").get("deletionTimestamp"))
    return "Job" in owner_kinds(pod) or deleted or _is_foreign(pod)


def _pod_problems(pod: Item) -> list[str]:
    status = section(pod, "status")
    phase = str(status.get("phase", "Unknown"))
    name = metadata_name(pod)
    if phase not in GOOD_POD_PHASES:
        return [f"{name}: phase {phase}"]
    if phase == "Succeeded":
        return []
    containers = entries(status.get("containerStatuses"))
    unready = [container.get("name", "?") for container in containers if not container.get("ready")]
    return [f"{name}/{container}: not ready" for container in unready]


@dataclass(frozen=True)
class ClusterState:
    """The long-running pods of the environment by uid, and the cluster's nodes."""

    pods: dict[str, Item]
    nodes: frozenset[str]


def cluster_state(env: Environment) -> ClusterState:
    """Return the pods (not of Jobs) and nodes now, to compare with a later state."""
    long_running = [pod for pod in entries(env.items("pods")) if "Job" not in owner_kinds(pod)]
    pods = {str(section(pod, "metadata").get("uid")): pod for pod in long_running}
    return ClusterState(pods, frozenset(metadata_name(node) for node in env.kube.items("nodes")))


class Disruption(NamedTuple):
    """A pod or node change between two states and when it happened ("" when the cluster does not tell)."""

    at: str
    text: str


def pod_workload(pod: Item) -> str | None:
    """Return the name of the Deployment, StatefulSet or DaemonSet that runs the pod."""
    replicaset = _owner_name(pod, "ReplicaSet")
    if replicaset is not None:
        return replicaset.rsplit("-", 1)[0]
    return _owner_name(pod, "StatefulSet") or _owner_name(pod, "DaemonSet")


def workload_pods(env: Environment, workload: str) -> list[Item]:
    """Return the pods of a Deployment, StatefulSet or DaemonSet by its name."""
    return [pod for pod in env.items("pods") if pod_workload(pod) == workload]


def disruptions(before: ClusterState, after: ClusterState, besides: Collection[str] = ()) -> list[Disruption]:
    """Nodes and pods that came or went between two states, and containers that restarted.

    Pods of the workloads in `besides` (stopped on purpose) are left out.
    """
    before, after = (_without(state, besides) for state in (before, after))
    found = [Disruption("", f"node {node} removed") for node in sorted(before.nodes - after.nodes)]
    found += [Disruption("", f"node {node} added") for node in sorted(after.nodes - before.nodes)]
    gone = [pod for uid, pod in before.pods.items() if uid not in after.pods]
    found += [Disruption("", f"pod {_where(pod)} gone") for pod in gone]
    started = [pod for uid, pod in after.pods.items() if uid not in before.pods]
    found += [_started(pod) for pod in started]
    pairs = ((before.pods.get(uid, {}), pod) for uid, pod in after.pods.items())
    return [*found, *chain.from_iterable(starmap(_restarts, pairs))]


def _started(pod: Item) -> Disruption:
    created = _created(pod)
    return Disruption(created, f"pod {_where(pod)} started {created}")


def _restarts(before: Item, after: Item) -> list[Disruption]:
    """Containers of the pod that restarted between its two states."""
    statuses = entries(section(before, "status").get("containerStatuses"))
    earlier = {str(status.get("name")): _int(status.get("restartCount")) for status in statuses}
    found: list[Disruption] = []
    for container in entries(section(after, "status").get("containerStatuses")):
        name = str(container.get("name"))
        count = _int(container.get("restartCount"))
        restarts = count - earlier.get(name, count)
        if restarts > 0:
            last = section(section(container, "lastState"), "terminated")
            finished = str(last.get("finishedAt", ""))
            reason = f"last: {last.get('reason', '?')} at {finished or '?'}"
            found.append(
                Disruption(finished, f"container {metadata_name(after)}/{name} restarted {restarts}x ({reason})")
            )
    return found


def _without(state: ClusterState, workloads: Collection[str]) -> ClusterState:
    kept = {uid: pod for uid, pod in state.pods.items() if pod_workload(pod) not in workloads}
    return ClusterState(kept, state.nodes)


def _where(pod: Item) -> str:
    return f"{metadata_name(pod)} on {section(pod, 'spec').get('nodeName', '?')}"


def _has_failed(job: Item) -> bool:
    return is_condition_true(job, "Failed")


KEYCLOAKS = "keycloaks.k8s.keycloak.org"


def recreate_update_jobs(keycloaks: Sequence[Item]) -> set[str]:
    """Update Jobs of Keycloak CRs that fail by design: exit 3 makes the operator recreate Keycloak.

    Any other exit code gives a different RecreateUpdateUsed message, so a broken update Job still counts, except
    the exit 1 of the Keycloak 26.7 -> 26.8 hop once Keycloak is Ready again.
    """
    return {
        f"{metadata_name(keycloak)}-update-job"
        for keycloak in keycloaks
        for condition in entries(section(keycloak, "status").get("conditions"))
        if condition.get("type") == "RecreateUpdateUsed"
        and condition.get("status") == "True"
        and _is_expected_recreate(keycloak, str(condition.get("message", "")))
    }


# Keycloak 26.7 -> 26.8: the update Job cannot run against the old image (no quarkus-application.dat) and exits 1;
# the operator then recreates Keycloak. Interim until podiumd 4.10.2 (helm-charts #763) skips that update Job.
_MINOR_HOP_FAILURE = "Unexpected update-compatibility command exit code (1)"


def _is_expected_recreate(keycloak: Item, message: str) -> bool:
    """Whether the update Job's failure only made the operator recreate a Keycloak that is Ready again."""
    if message.startswith("Incompatible changes detected"):
        return True
    return message.startswith(_MINOR_HOP_FAILURE) and is_condition_true(keycloak, "Ready")


def failed_jobs(items: Sequence[Item], keycloaks: Sequence[Item] = (), cronjobs: Sequence[Item] = ()) -> list[str]:
    """Jobs that failed: every standalone Job, and the latest Job of each CronJob; not a `recreate_update_jobs` one.

    A CronJob's failed Job from before its lastSuccessfulTime does not count: the successful Jobs after it are
    cleaned up (history limit, TTL), so an old failed Job can be the latest one left.
    """
    succeeded = {metadata_name(cron): str(section(cron, "status").get("lastSuccessfulTime", "")) for cron in cronjobs}
    latest: dict[str, Item] = {}
    for job in items:
        cronjob = _owner_name(job, "CronJob") or ""
        newest = _created(latest[cronjob]) if cronjob in latest else succeeded.get(cronjob, "")
        if cronjob and _created(job) >= newest:
            latest[cronjob] = job
    standalone = [job for job in items if _owner_name(job, "CronJob") is None]
    expected = recreate_update_jobs(keycloaks)
    counted = (*standalone, *latest.values())
    return sorted(metadata_name(job) for job in counted if _has_failed(job) and metadata_name(job) not in expected)


def _created(item: Item) -> str:
    return str(section(item, "metadata").get("creationTimestamp", ""))


def is_keycloak_setup(job: Item) -> bool:
    """Whether a Job sets up Keycloak: by its name, or as the operator's realm import."""
    return "keycloak" in metadata_name(job) or "KeycloakRealmImport" in owner_kinds(job)


def hanging_jobs(items: Sequence[Item], started_before: datetime) -> list[str]:
    """Jobs that started before started_before and have neither completed nor failed."""
    return sorted(
        metadata_name(job)
        for job in items
        if section(job, "status").get("startTime")
        and datetime.fromisoformat(str(section(job, "status")["startTime"])) < started_before
        and not is_condition_true(job, "Complete")
        and not _has_failed(job)
    )


def worker_deployment(env: Environment, component: str) -> str | None:
    """Return the Celery worker Deployment of a component (<main>-worker), or None when it has none."""
    worker = f"{env.deployment_for(component)}-worker"
    return worker if worker in env.deployment_names else None


def required_worker(env: Environment, component: str) -> str:
    """Return the component's Celery worker Deployment; skip the test when it has none."""
    worker = worker_deployment(env, component)
    if worker is None:
        pytest.skip(f"no worker Deployment of {component} on {env.profile.name}")
    return worker


@contextmanager
def component_down(env: Environment, http: requests.Session, component: str) -> Generator[None]:
    """Run the block with the component's main deployment stopped and its root failing.

    Afterwards the deployment is restored and the block returns once the root answers again.
    """
    url = env.profile.urls[component]
    with scaled(env.kube, f"deployment/{env.deployment_for(component)}", 0):
        wait_until(
            lambda: not is_root_answering(http, url, ROOT_TIMEOUT), timeout=120, description=f"{component} stopped"
        )
        yield
    wait_until(
        lambda: is_root_answering(http, url, ROOT_TIMEOUT), timeout=300, description=f"{component} answers again"
    )
