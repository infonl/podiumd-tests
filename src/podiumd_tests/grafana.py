"""Grafana API and its datasource proxy: metrics and logs without direct access to Prometheus or Loki."""

from __future__ import annotations

from datetime import UTC
from datetime import datetime
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import cast

from podiumd_tests.components import COMPONENTS
from podiumd_tests.components import deployed_components
from podiumd_tests.json_data import JsonObject
from podiumd_tests.json_data import entries
from podiumd_tests.json_data import section
from podiumd_tests.kube import metadata_name
from podiumd_tests.kube import metadata_namespace
from podiumd_tests.responses import REFUSED
from podiumd_tests.responses import expect_status
from podiumd_tests.wait import parse_duration

if TYPE_CHECKING:
    from collections.abc import Iterable
    from collections.abc import Sequence

    import requests

    from podiumd_tests.credentials import SecretResolver

type Json = dict[str, object]

# kubectl kind of a Prometheus Operator monitor and the scrape pool prefix Prometheus gives its targets.
MONITOR_POOLS = {"servicemonitors": "serviceMonitor", "podmonitors": "podMonitor"}
# Index of the monitor name in a scrape pool "<prefix>/<namespace>/<name>/<n>".
_POOL_MONITOR_NAME = 2
# A younger pod may not have been collected by Alloy yet.
MIN_POD_AGE = timedelta(minutes=10)
# Lines this recent may not be in Loki yet: a pod that logs in bursts would show as missing.
LOKI_LAG = timedelta(minutes=2)


class GrafanaError(AssertionError):
    """Grafana or a datasource behind it did not answer as expected. An AssertionError for pytest."""


class Grafana:
    """Calls to Grafana; datasources are found by type, as their names differ per estate."""

    def __init__(self, http: requests.Session, base: str, auth: tuple[str, str] | None = None) -> None:
        self.http: requests.Session = http
        self.base: str = base
        self.auth: tuple[str, str] | None = auth
        self.datasources: list[Json] = []

    def get(self, path: str, params: dict[str, str] | None = None) -> requests.Response:
        """GET a Grafana path."""
        return self.http.get(self.base + path, params=params, auth=self.auth)

    def load_datasources(self) -> requests.Response:
        """Fetch the datasource list; returns the response so callers can tell a login problem apart."""
        response = self.get("/api/datasources")
        if response.ok:
            self.datasources = cast("list[Json]", response.json())
        return response

    def uid(self, kind: str) -> str | None:
        """uid of the first datasource of a type (prometheus, loki, tempo), or None."""
        uids = (str(datasource["uid"]) for datasource in self.datasources if datasource.get("type") == kind)
        return next(uids, None)

    def proxy(self, kind: str, path: str, params: dict[str, str] | None = None) -> Json:
        """GET through the proxy of the datasource of a type; the JSON body."""
        uid = self.uid(kind)
        if uid is None:
            msg = f"no {kind} datasource"
            raise GrafanaError(msg)
        response = expect_status(self.get(f"/api/datasources/proxy/uid/{uid}{path}", params), HTTPStatus.OK)
        return cast("Json", response.json())


def grafana_auth(credentials: SecretResolver) -> tuple[str, str] | None:
    """Return basic auth from the secrets grafana_username and grafana_password; None for anonymous access."""
    username = credentials.optional("grafana_username")
    password = credentials.optional("grafana_password")
    return (username, password) if username and password else None


def connected_grafana(http: requests.Session, url: str, credentials: SecretResolver) -> Grafana | None:
    """Return Grafana with its datasources loaded; None when it needs a login the profile does not provide."""
    auth = grafana_auth(credentials)
    grafana = Grafana(http, url, auth)
    response = grafana.load_datasources()
    if response.status_code in REFUSED and auth is None:
        return None
    expect_status(response, HTTPStatus.OK)
    return grafana


def available_replicas(grafana: Grafana, namespace: str, deployment: str) -> int | None:
    """Return the Deployment's available replicas in Prometheus; None where Prometheus scrapes no kube-state-metrics."""
    if grafana.uid("prometheus") is None:
        return None
    query = f"kube_deployment_status_replicas_available{{namespace={namespace!r},deployment={deployment!r}}}"
    body = grafana.proxy("prometheus", "/api/v1/query", {"query": query})
    results = entries(section(body, "data").get("result"))
    if not results:
        return None
    _, value = cast("list[object]", results[0]["value"])
    return int(float(str(value)))


def _active_targets(targets_response: JsonObject) -> list[JsonObject]:
    return entries(section(targets_response, "data").get("activeTargets"))


def down_targets(targets_response: JsonObject, prometheus_age: timedelta) -> list[str]:
    """Prometheus scrape targets that are down, as "job url: error", from a /api/v1/targets body.

    A target not scraped yet (health "unknown") counts as down only once Prometheus has run longer than its scrape
    interval plus timeout: after a restart, a PodMonitor with a 5m interval stays unknown for up to 5 minutes.
    """
    return [
        _target_error(target)
        for target in _active_targets(targets_response)
        if target.get("health") == "down"
        or (target.get("health") != "up" and prometheus_age > _first_scrape_due(target))
    ]


def _target_error(target: JsonObject) -> str:
    error = target.get("lastError") or target.get("health")
    return f"{section(target, 'labels').get('job')} {target.get('scrapeUrl')}: {error}"


def _first_scrape_due(target: JsonObject) -> timedelta:
    return parse_duration(str(target.get("scrapeInterval"))) + parse_duration(str(target.get("scrapeTimeout")))


def target_count(targets_response: JsonObject) -> int:
    """Return the number of active scrape targets in a /api/v1/targets body."""
    return len(_active_targets(targets_response))


def monitors_without_targets(monitors: Sequence[str], targets_response: JsonObject) -> list[str]:
    """Return the monitors ("<scrape pool prefix>/<namespace>/<name>") without an active target in the targets body."""
    pools = {str(target.get("scrapePool")) for target in _active_targets(targets_response)}
    return [monitor for monitor in monitors if not any(pool.startswith(f"{monitor}/") for pool in pools)]


def otel_jobs_query(components: Iterable[str]) -> str:
    """PromQL for the jobs of the components' OTEL services; remote write sets job to [<namespace>/]<service.name>.

    An app may name its processes <service>-<role> (Open Inwoner: openinwoner-web, openinwoner-celery-worker).
    """
    services = sorted(service for component in components for service in COMPONENTS[component].otel_services)
    return f'group by (job) ({{job=~"(.+/)?({"|".join(services)})(-.+)?"}})'


def _has_otel_job(services: tuple[str, ...], jobs: set[str]) -> bool:
    return any(job == service or job.startswith(f"{service}-") for service in services for job in jobs)


def without_metrics(
    components: Iterable[str], targets_response: JsonObject, otel_response: JsonObject
) -> tuple[list[str], list[str]]:
    """Return monitored and OTEL components without series, from a /api/v1/targets body and an otel_jobs_query result.

    A monitored component needs a ServiceMonitor or PodMonitor named like one of its workloads with a target up.
    """
    up_targets = (target for target in _active_targets(targets_response) if target.get("health") == "up")
    pools = [str(target.get("scrapePool")).split("/") for target in up_targets]
    monitors = set(MONITOR_POOLS.values())
    monitor_pools = [pool for pool in pools if len(pool) > _POOL_MONITOR_NAME and pool[0] in monitors]
    up = deployed_components([pool[_POOL_MONITOR_NAME] for pool in monitor_pools])
    results = entries(section(otel_response, "data").get("result"))
    paths = (str(section(result, "metric").get("job")) for result in results)
    jobs = {path.rpartition("/")[2] for path in paths}
    ordered = sorted(components)
    return (
        [name for name in ordered if COMPONENTS[name].monitored and name not in up],
        [
            name
            for name in ordered
            if COMPONENTS[name].otel_services and not _has_otel_job(COMPONENTS[name].otel_services, jobs)
        ],
    )


def pods_in_loki(query_response: JsonObject) -> set[tuple[str, str]]:
    """(namespace, pod) of each series in a Loki `sum by (namespace, pod)` query result."""
    metrics = (section(result, "metric") for result in entries(section(query_response, "data").get("result")))
    return {(str(metric.get("namespace")), str(metric.get("pod"))) for metric in metrics}


def is_logged_before(timestamped_logs: str, cutoff: datetime) -> bool:
    """Whether the first line of `kubectl logs --timestamps` output was written before cutoff."""
    first = timestamped_logs.lstrip().partition(" ")[0]
    if not first:
        return False
    # kubectl writes nanoseconds; fromisoformat takes at most microseconds.
    return datetime.fromisoformat(first[:26]).replace(tzinfo=UTC) < cutoff


def running_pods_not_in_loki(
    pods: Sequence[JsonObject], in_loki: set[tuple[str, str]], now: datetime
) -> list[JsonObject]:
    """Return running pods older than MIN_POD_AGE that have no log lines in Loki."""
    return [
        pod
        for pod in pods
        if section(pod, "status").get("phase") == "Running"
        and now - datetime.fromisoformat(str(section(pod, "metadata").get("creationTimestamp"))) >= MIN_POD_AGE
        and (metadata_namespace(pod), metadata_name(pod)) not in in_loki
    ]
