"""Grafana API and its datasource proxy: metrics and logs without direct access to Prometheus or Loki."""

from __future__ import annotations

import re

from collections import Counter
from dataclasses import dataclass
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
from podiumd_tests.sessions import DEFAULT_TIMEOUT
from podiumd_tests.wait import parse_duration

if TYPE_CHECKING:
    from collections.abc import Iterable
    from collections.abc import Mapping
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


# A Loki query over an hour of a debug-logging environment scans 500 MB: 57 s on kees00 (2026-12-03, OMC Development).
SLOW_QUERY_TIMEOUT = 120.0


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

    def proxy(self, kind: str, path: str, params: dict[str, str] | None = None, *, post: bool = False) -> Json:
        """GET (or POST, as a form) through the proxy of the datasource of a type; the JSON body."""
        uid = self.uid(kind)
        if uid is None:
            msg = f"no {kind} datasource"
            raise GrafanaError(msg)
        url = f"{self.base}/api/datasources/proxy/uid/{uid}{path}"
        timeout = SLOW_QUERY_TIMEOUT if kind == "loki" else DEFAULT_TIMEOUT
        if post:
            response = self.http.post(url, data=params, auth=self.auth, timeout=timeout)
        else:
            response = self.http.get(url, params=params, auth=self.auth, timeout=timeout)
        expect_status(response, HTTPStatus.OK)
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


def _otel_job_pattern(services: Iterable[str]) -> str:
    """Regex of the jobs of OTEL services; remote write sets job to [<namespace>/]<service.name>.

    An app may name its processes <service>-<role> (Open Inwoner: openinwoner-web, openinwoner-celery-worker).
    """
    return f"(.+/)?({'|'.join(sorted(services))})(-.+)?"


def otel_jobs_query(components: Iterable[str]) -> str:
    """PromQL for the jobs of the components' OTEL services."""
    services = (service for component in components for service in COMPONENTS[component].otel_services)
    return f'group by (job) ({{job=~"{_otel_job_pattern(services)}"}})'  # noqa: B907  # PromQL


@dataclass(frozen=True)
class RedMetrics:
    """A component's series of requests (rate), their status code (errors) and duration."""

    requests: str
    status_label: str
    duration: str


# Django apps report OTEL's http.server.duration; the Grafana dashboard "PodiumD - Django Services RED" reads it.
_DJANGO_RED = (
    "http_server_duration_milliseconds_count",
    "http_status_code",
    "http_server_duration_milliseconds_bucket",
)
# ZAC reports OTEL from Java, without the Django series; its RED series are not known yet.
_NO_DJANGO_RED = {"zac"}


def _django_red(services: tuple[str, ...]) -> RedMetrics:
    jobs = f'{{job=~"{_otel_job_pattern(services)}"}}'  # noqa: B907  # PromQL
    return RedMetrics(_DJANGO_RED[0] + jobs, _DJANGO_RED[1], _DJANGO_RED[2] + jobs)


RED_METRICS = {
    "keycloak": RedMetrics(
        'http_server_requests_seconds_count{container="keycloak"}',
        "status",
        'http_server_requests_seconds_sum{container="keycloak"}',
    ),
    "frankgateway": RedMetrics(
        'apisix_http_status{container="frankgateway"}', "code", 'apisix_http_latency_bucket{container="frankgateway"}'
    ),
    **{
        name: _django_red(component.otel_services)
        for name, component in COMPONENTS.items()
        if component.otel_services and name not in _NO_DJANGO_RED
    },
}


# A series exists only after the first request since a restart (APISIX: a routed request), so a quiet component that
# reported before its restart counts as reporting.
RED_WINDOW = "24h"


def red_gaps(grafana: Grafana, components: Iterable[str]) -> list[str]:
    """Return "<component>: no <rate|errors|duration>" for each RED_METRICS series Prometheus lacks in RED_WINDOW."""
    gaps: list[str] = []
    for component in components:
        metrics = RED_METRICS[component]
        requests = f"last_over_time({metrics.requests}[{RED_WINDOW}])"
        statuses = grafana.proxy(
            "prometheus", "/api/v1/query", {"query": f"count by ({metrics.status_label}) ({requests})"}
        )
        duration = grafana.proxy(
            "prometheus", "/api/v1/query", {"query": f"count(last_over_time({metrics.duration}[{RED_WINDOW}]))"}
        )
        gaps += [f"{component}: no {letter}" for letter in _red_missing(metrics, statuses, duration)]
    return gaps


def _red_missing(metrics: RedMetrics, statuses: JsonObject, duration: JsonObject) -> list[str]:
    status_series = entries(section(statuses, "data").get("result"))
    found = {
        "rate": bool(status_series),
        "errors": any(section(result, "metric").get(metrics.status_label) for result in status_series),
        "duration": bool(entries(section(duration, "data").get("result"))),
    }
    return [letter for letter, present in found.items() if not present]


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


# Log lines at level error or worse in the formats of PodiumD's components: structlog JSON, logfmt, nginx, Java
# (JBoss, Keycloak, Frank!Framework), .NET console and Python logging.
ERROR_LINE = (
    r'"level": ?"(error|critical|fatal)"|level=(?i:error|fatal|crit)|\[(?i:error|crit|alert|emerg)\]'
    r"|^(fail|crit): |\b(ERROR|FATAL|CRITICAL|SEVERE)\b"
)
# Words each ERROR_LINE alternative contains: Loki matches this literal alternation as substrings, so the slow regexes
# run only on the lines it passes (10x faster on minikube).
ERROR_WORDS = r"(?i)(err|fatal|crit|alert|emerg|fail|severe)"
# A line at a lower level that only mentions an error, such as Loki logging the query of this check.
LOWER_LEVEL = r'(?i)\blevel"?[=:] ?"?(trace|debug|info|warn|warning)\b'
# Loki answers at most this many lines a query.
_ERROR_LINES_LIMIT = 1000
_QUERY_RANGE = "/loki/api/v1/query_range"
LOKI_SLICE = timedelta(minutes=15)
# The start of a line that names its message; nginx and Java put the request or the stack trace after it.
_MESSAGE_WIDTH = 120
_VARIABLE = re.compile(r"[0-9a-f]{8}-[0-9a-f-]{27}|[0-9a-f]{32,}|\d+")
# (?=, (?!, (?<= and (?<!: Loki matches with RE2, which has no lookarounds.
LOOKAROUND = re.compile(r"\(\?<?[=!]")


@dataclass(frozen=True)
class KnownError:
    """Error lines that are no finding: a known issue (its id leads the reason), or noise of tests or requests."""

    pattern: str
    reason: str
    # Explains only lines logged in the disruptions given: disruptive bookings of the env ledger, deploys.
    while_disrupted: bool = False
    # Explains only lines logged while a test marked provokes_errors(<this component>) ran (provoked.windows).
    while_provoked: str = ""
    # Explains lines only on environments whose profile lists this id in environment_issues.
    environment_issue: str = ""
    # Explains lines only while the component is older than the version that fixes them: (component, version).
    fixed_in: tuple[str, tuple[int, ...]] | None = None

    def __post_init__(self) -> None:
        """Refuse a backtick (the LogQL query quotes each pattern in backticks) and lookarounds (RE2 has none)."""
        if "`" in self.pattern:
            msg = f"known error pattern contains a backtick, use . instead: {self.pattern}"
            raise ValueError(msg)
        if LOOKAROUND.search(self.pattern):
            msg = f"known error pattern has a lookaround, which Loki's RE2 refuses: {self.pattern}"
            raise ValueError(msg)

    @property
    def timing(self) -> str:
        """Return the windows that limit this error: "disrupted", "provoked:<component>", both joined by "+", or ""."""
        parts = ["disrupted"] if self.while_disrupted else []
        parts += [f"provoked:{self.while_provoked}"] if self.while_provoked else []
        return "+".join(parts)

    def is_known_on(self, environment_issues: Iterable[str], versions: Mapping[str, tuple[int, ...]]) -> bool:
        """Return False for an environment issue not in environment_issues or a component at its fixed_in version.

        A component whose version is not in versions counts as older.
        """
        if self.environment_issue and self.environment_issue not in environment_issues:
            return False
        if self.fixed_in is None:
            return True
        component, version = self.fixed_in
        found = versions.get(component)
        return found is None or found < version


def error_lines_query(namespaces: Iterable[str], known: Iterable[KnownError]) -> str:
    """LogQL for the error lines of the namespaces that no known error matches; patterns are RE2."""
    ignored = "".join(f" !~ `{error.pattern}`" for error in known)
    selector = f'{{namespace=~"{"|".join(namespaces)}"}}'  # noqa: B907  # LogQL
    return f"{selector} |~ `{ERROR_WORDS}` |~ `{ERROR_LINE}` !~ `{LOWER_LEVEL}`{ignored}"


def unexpected_errors(  # noqa: PLR0913  # the query and its two kinds of windows
    grafana: Grafana,
    namespaces: Sequence[str],
    known: Sequence[KnownError],
    window: str,
    disruptions: Sequence[tuple[datetime, datetime]] | None = None,
    *,
    provoked: Mapping[str, Sequence[tuple[datetime, datetime]]] | None = None,
) -> list[str]:
    """Return the error lines Loki has of the last window that no known error matches, summarised by error_summary.

    A known error with a timing explains only lines inside its windows: while_disrupted those of disruptions (None:
    all lines), while_provoked those of provoked for its component (none: no line); with both, either.
    """
    now = datetime.now(UTC)
    since = now - parse_duration(window)
    results = loki_lines(grafana, error_lines_query(namespaces, known), since, now)
    spans: dict[str, Sequence[tuple[datetime, datetime]] | None] = {"disrupted": disruptions}
    spans.update({f"provoked:{component}": found for component, found in (provoked or {}).items()})
    for timing in sorted({error.timing for error in known if error.timing}):
        allowed = _union(spans, timing)
        if allowed is None:
            continue
        # The lines of these errors, from the stretches of the window outside their windows.
        either = "|".join(f"(?:{error.pattern})" for error in known if error.timing == timing)
        others = [error for error in known if error.timing != timing]
        query = f"{error_lines_query(namespaces, others)} |~ `{either}`"
        for start, end in outside(allowed, since, now):
            results.extend(loki_lines(grafana, query, start, end))
    return error_summary({"data": {"result": results}})


def _union(
    spans: Mapping[str, Sequence[tuple[datetime, datetime]] | None], timing: str
) -> list[tuple[datetime, datetime]] | None:
    """Return the windows of each part of the timing together; None when one part allows every line."""
    found: list[tuple[datetime, datetime]] = []
    for part in timing.split("+"):
        allowed = spans.get(part, ())
        if allowed is None:
            return None
        found += allowed
    return found


def loki_lines(grafana: Grafana, query: str, start: datetime, end: datetime) -> list[JsonObject]:
    """Return Loki's streams of the query from start to end, in slices of LOKI_SLICE, newest slice first.

    An hour of a debug-logging environment takes Loki about a minute, the edge's gateway timeout.
    """
    streams: list[JsonObject] = []
    while end > start:
        low = max(start, end - LOKI_SLICE)
        params = {"query": query, "start": loki_time(low), "end": loki_time(end), "limit": str(_ERROR_LINES_LIMIT)}
        # POST: the query with every known error outgrows the edge's URL limit (414).
        streams += entries(section(grafana.proxy("loki", _QUERY_RANGE, params, post=True), "data").get("result"))
        end = low
    return streams


def logged_lines(grafana: Grafana, namespace: str, workload: str, text: str, start: datetime) -> list[str]:
    """Return the log lines of the workload's pods since start that contain text."""
    query = f'{{namespace="{namespace}", pod=~"{workload}-.*"}} |= `{text}`'  # noqa: B907  # LogQL
    streams = loki_lines(grafana, query, start, datetime.now(tz=UTC))
    return [line for stream in streams for _, line in cast("list[list[str]]", stream.get("values") or [])]


def outside(
    disruptions: Iterable[tuple[datetime, datetime]], start: datetime, end: datetime
) -> list[tuple[datetime, datetime]]:
    """Return the stretches of start to end that no disruption covers, in order."""
    stretches: list[tuple[datetime, datetime]] = []
    for low, high in sorted(disruptions):
        if high <= low:
            continue
        if low > start:
            stretches.append((start, min(low, end)))
        start = max(start, high)
        if start >= end:
            return stretches
    return [*stretches, (start, end)] if start < end else stretches


def loki_time(moment: datetime) -> str:
    """Return the moment in Loki's nanoseconds since the epoch."""
    return str(int(moment.timestamp()) * 10**9 + moment.microsecond * 1000)


def error_summary(query_response: JsonObject, width: int = 300) -> list[str]:
    """One line per container and message, most frequent first: "<namespace>/<container> <n>x: <newest line>".

    Lines whose first _MESSAGE_WIDTH characters differ only in numbers and ids count as one message.
    """
    counts: Counter[tuple[str, str]] = Counter()
    # Loki answers each stream newest first.
    newest: dict[tuple[str, str], str] = {}
    for stream in entries(section(query_response, "data").get("result")):
        labels = section(stream, "stream")
        source = f"{labels.get('namespace')}/{labels.get('container')}"
        for _, line in cast("list[list[str]]", stream.get("values") or []):
            key = (source, _VARIABLE.sub("#", line)[:_MESSAGE_WIDTH])
            counts[key] += 1
            newest.setdefault(key, line)
    return [_summary_line(key[0], count, newest[key], width) for key, count in counts.most_common()]


def _summary_line(source: str, count: int, line: str, width: int) -> str:
    return f"{source} {count}x: {line[:width]}"
