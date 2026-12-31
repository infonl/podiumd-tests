"""Are metrics and logs flowing? Checked through Grafana's datasource proxy.

Ported from MK/PI test_metrics.py and test_monitoring_logging.py. Datasource
names differ per estate ("loki" vs "Loki"), so they are found by type; the Loki
tests skip where no Loki datasource exists. Grafana outside minikube needs the
secrets grafana_username and grafana_password.
"""

from __future__ import annotations

from datetime import UTC
from datetime import datetime
from typing import TYPE_CHECKING
from typing import cast

import pytest

from podiumd_tests import provoked
from podiumd_tests.components import COMPONENTS
from podiumd_tests.components import deployed_components
from podiumd_tests.defects import ENVIRONMENT_ISSUES
from podiumd_tests.grafana import LOKI_LAG
from podiumd_tests.grafana import MONITOR_POOLS
from podiumd_tests.grafana import RED_METRICS
from podiumd_tests.grafana import Grafana
from podiumd_tests.grafana import KnownError
from podiumd_tests.grafana import connected_grafana
from podiumd_tests.grafana import down_targets
from podiumd_tests.grafana import is_logged_before
from podiumd_tests.grafana import monitors_without_targets
from podiumd_tests.grafana import otel_jobs_query
from podiumd_tests.grafana import pods_in_loki
from podiumd_tests.grafana import red_gaps
from podiumd_tests.grafana import running_pods_not_in_loki
from podiumd_tests.grafana import target_count
from podiumd_tests.grafana import unexpected_errors
from podiumd_tests.grafana import without_metrics
from podiumd_tests.json_data import section
from podiumd_tests.kube import metadata_name
from podiumd_tests.lock import disruptive_windows
from podiumd_tests.seed.openzaak import DELETE_WITH_RESULTAAT_FIXED
from podiumd_tests.seed.openzaak import DELETED_OBJECT_FILTER_FIXED
from podiumd_tests.sources import regressietestscript
from podiumd_tests.workloads import component_variables
from podiumd_tests.workloads import component_versions
from podiumd_tests.workloads import deploy_windows
from podiumd_tests.workloads import is_chart_older_than
from podiumd_tests.workloads import is_otel_on
from podiumd_tests.workloads import scale_down_windows

if TYPE_CHECKING:
    import requests

    from podiumd_tests.credentials import SecretResolver
    from podiumd_tests.environment import Environment

pytestmark = [
    pytest.mark.smoke,
    pytest.mark.requires("grafana"),
    pytest.mark.check_env(
        "platform", "make the named targets, monitors or pods reach Prometheus and Loki (ServiceMonitor, Alloy)"
    ),
]

# Known monitors without targets, by name suffix: they xfail instead of fail.
EMPTY_MONITORS = {
    "-traefik": "[podiumd-chart-14] monitoring-logging 1.0.18 renders a Traefik PodMonitor by default, but the edge"
    " is NGINX Gateway Fabric; fixed in monitoring-logging 1.0.19 (helm-charts #622)",
    **dict.fromkeys(
        ("-kube-controller-manager", "-kube-etcd", "-kube-scheduler", "-kube-proxy"),
        "[podiumd-chart-18] kube-prometheus-stack's control-plane and kube-proxy monitors have no targets on AKS"
        " (managed control plane; Cilium without kube-proxy); off by default in monitoring-logging 1.0.19"
        " (helm-charts #481)",
    ),
}
# Known components without metrics before podiumd 4.10.0: they xfail instead of fail (helm-charts #625 and the
# 4.10.0 values-enable-observability.yaml).
METRICS_GAPS_BEFORE_4_10 = {
    "eck-operator": "[podiumd-chart-15] podiumd before 4.10.0: values-enable-observability.yaml sets"
    " config.metricsPort, which eck-operator 3.x ignores; set config.metrics.port",
    **dict.fromkeys(
        ("openarchiefbeheer", "referentielijsten", "openvtb", "frankgateway", "openbao"),
        "[podiumd-chart-19] podiumd before 4.10.0: values-enable-observability.yaml enables no metrics for Open"
        " Archiefbeheer, Referentielijsten, Open VTB, Frank!Gateway and OpenBao (helm-charts #625)",
    ),
    "zac": "[podiumd-chart-20] podiumd before 4.10.0: ZAC exports no OTEL metrics without"
    " -Dotel.metrics.exporter=otlp in its javaOptions (helm-charts #625)",
}
INTEGRATIETEAM = regressietestscript("tests", "Integratieteam")


# Components that do not start OpenTelemetry below a version, whatever their OTEL_* settings: they xfail.
OTEL_FROM = {
    "openarchiefbeheer": (
        (2, 2, 0),
        "[open-archiefbeheer-19] Open Archiefbeheer before 2.2.0 does not start OpenTelemetry; OTEL_* has no effect",
    ),
}


def _otel_gaps(env: Environment, components: list[str]) -> dict[str, str]:
    """The reason of each component in OTEL_FROM whose version is below the one that starts OpenTelemetry."""
    versions = component_versions(env, [c for c in components if c in OTEL_FROM])
    return {c: OTEL_FROM[c][1] for c, version in versions.items() if version < OTEL_FROM[c][0]}


def _otel_off(env: Environment, components: list[str]) -> list[str]:
    """The components of OTEL services whose deployment does not switch OpenTelemetry on (is_otel_on)."""
    return sorted(c for c in components if COMPONENTS[c].otel_services and not is_otel_on(component_variables(env, c)))


@pytest.fixture(scope="module", name="grafana")
def fixture_grafana(http: requests.Session, urls: dict[str, str], credentials: SecretResolver) -> Grafana:
    """Grafana with its datasources loaded; skip when Grafana needs a login the profile does not provide."""
    grafana = connected_grafana(http, urls["grafana"], credentials)
    if grafana is None:
        pytest.skip("Grafana needs a login: add secrets grafana_username and grafana_password to the profile")
    return grafana


@pytest.mark.source(
    "MK test_metrics.py",
    "Metrics profile: Grafana's provisioned datasources and Prometheus' scrape targets are healthy, not just Running.",
)
@pytest.mark.source(
    "MK test_monitoring_logging.py",
    "monitoring-logging stack: Grafana datasources, healthy Prometheus scrape targets and Loki pod logs.",
)
@pytest.mark.source(
    "PI test_metrics.py",
    "Metrics checks adapted from podiumd-minikube: Grafana datasources provisioned, Prometheus scrape targets healthy.",
)
@pytest.mark.source(
    "PI test_monitoring_logging.py",
    "monitoring-logging checks adapted from podiumd-minikube: Grafana datasources, scrape targets and Loki pod logs.",
)
@pytest.mark.scenario("""
    When Grafana's datasources are read
    Then there is a Prometheus datasource
    When Prometheus' scrape targets are read through Grafana
    Then there are scrape targets
    And all of them are up
""")
def test_prometheus_scrape_targets_up(grafana: Grafana) -> None:
    """Grafana has a Prometheus datasource; Prometheus has scrape targets, and all of them are up."""
    kinds = sorted({str(d.get("type")) for d in grafana.datasources})
    assert grafana.uid("prometheus"), f"no prometheus datasource; types: {kinds}"
    body = grafana.proxy("prometheus", "/api/v1/targets")
    assert target_count(body), "no active scrape targets"
    started = section(grafana.proxy("prometheus", "/api/v1/status/runtimeinfo"), "data").get("startTime")
    down = down_targets(body, datetime.now(UTC) - datetime.fromisoformat(str(started)))
    assert not down, f"scrape targets down: {down}"


@pytest.mark.source(
    "MK test_monitoring_logging.py",
    "monitoring-logging stack: Alloy discovers and forwards the namespace's pod logs to Loki.",
)
@pytest.mark.source(
    "PI test_monitoring_logging.py",
    "monitoring-logging checks adapted from podiumd-minikube: Loki has the namespace's pod logs.",
)
@pytest.mark.scenario("""
    When Loki is asked through Grafana for logs of the application namespace
    Then it has recent log streams of that namespace
""")
def test_loki_has_pod_logs(grafana: Grafana, podiumd_env: Environment) -> None:
    """Loki has recent log streams of the application namespace (Alloy forwards them)."""
    if not grafana.uid("loki"):
        pytest.skip("no loki datasource (metrics without logging)")
    query = f'{{namespace="{podiumd_env.profile.kube.namespace}"}}'  # noqa: B907  # LogQL label matcher
    body = grafana.proxy("loki", "/loki/api/v1/query_range", {"query": query, "limit": "5"})
    assert body["status"] == "success"
    assert cast("dict[str, object]", body["data"])["result"], f"no log streams for {query}: is Alloy forwarding logs?"


@pytest.mark.source(
    "podiumd-tests",
    "Scrape-target checks missed a ServiceMonitor or PodMonitor that Prometheus never selects or that matches no pod.",
)
@pytest.mark.cluster
@pytest.mark.requires("cluster")
@pytest.mark.scenario("""
    Given the ServiceMonitors and PodMonitors of the environment
    When Prometheus' scrape targets are read
    Then every monitor has scrape targets
""")
def test_every_monitor_has_scrape_targets(grafana: Grafana, podiumd_env: Environment) -> None:
    """Every ServiceMonitor and PodMonitor has scrape targets: Prometheus selects it and it matches running pods."""
    if not grafana.uid("prometheus"):
        pytest.skip("no prometheus datasource")
    monitors = [
        f"{pool}/{section(m, 'metadata').get('namespace')}/{metadata_name(m)}"
        for kind, pool in MONITOR_POOLS.items()
        for m in podiumd_env.items(kind)
    ]
    if not monitors:
        pytest.skip("no ServiceMonitor or PodMonitor in the environment's namespaces")
    missing = monitors_without_targets(monitors, grafana.proxy("prometheus", "/api/v1/targets"))
    empty = dict(EMPTY_MONITORS)
    if "externalspodiumd-10" in podiumd_env.profile.setting_list(ENVIRONMENT_ISSUES):
        empty["/podiumd-openbao"] = "[externalspodiumd-10] the environment's OpenBao is sealed and not initialized"
    known = {reason for m in missing for suffix, reason in empty.items() if m.endswith(suffix)}
    unknown = [m for m in missing if not any(m.endswith(suffix) for suffix in empty)]
    assert not unknown, f"monitors without scrape targets: {unknown}"
    if known:
        pytest.xfail("; ".join(sorted(known)))
    # Under --runxfail pytest.xfail returns, so the known gaps fail with their symptom.
    assert not missing, f"monitors without scrape targets: {missing}"


@pytest.mark.source(
    "podiumd-tests",
    "Every deployed component must report series in Prometheus, through a monitor target or OTEL remote write.",
)
@pytest.mark.cluster
@pytest.mark.requires("cluster")
@pytest.mark.scenario("""
    Given every deployed component
    When Prometheus is read through Grafana
    Then each component has a scrape target that is up, or sends OpenTelemetry metrics
""")
def test_every_component_reports_metrics(grafana: Grafana, podiumd_env: Environment) -> None:
    """Every deployed component has series in Prometheus: a monitor target that is up, or OTEL remote write."""
    if not grafana.uid("prometheus"):
        pytest.skip("no prometheus datasource")
    if not any(podiumd_env.items(kind) for kind in MONITOR_POOLS):
        pytest.skip("no ServiceMonitor or PodMonitor in the environment's namespaces")
    deployed = deployed_components(podiumd_env.workload_names)
    otel_apps = [c for c in deployed if COMPONENTS[c].otel_services]
    otel = grafana.proxy("prometheus", "/api/v1/query", {"query": otel_jobs_query(otel_apps)}) if otel_apps else {}
    no_monitor, no_otel = without_metrics(deployed, grafana.proxy("prometheus", "/api/v1/targets"), otel)
    otel_off = _otel_off(podiumd_env, otel_apps)
    missing = no_monitor + [c for c in no_otel if c not in otel_off]
    gaps = METRICS_GAPS_BEFORE_4_10 if is_chart_older_than(podiumd_env, (4, 10, 0)) else {}
    gaps = {**gaps, **_otel_gaps(podiumd_env, otel_apps)}
    unknown = [c for c in missing if c not in gaps]
    assert not unknown, f"components without metrics in Prometheus: {unknown}"
    if missing:
        pytest.xfail("; ".join(sorted({gaps[c] for c in missing})))
    assert not missing, f"components without metrics in Prometheus: {missing}"
    if otel_off:
        pytest.skip(f"OpenTelemetry is off (not switched on in its deployment) for {', '.join(otel_off)}: not checked")


# Long enough for a quiet pod to log once, short enough to show that shipping stopped.
LOG_WINDOW = "15m"


@pytest.mark.source(
    "podiumd-tests",
    "A namespace-wide Loki check missed single pods whose logs are not shipped; each logging pod needs a Loki stream.",
)
@pytest.mark.cluster
@pytest.mark.requires("cluster")
@pytest.mark.scenario("""
    Given every running pod that wrote log lines in the last 15 minutes
    When Loki is asked through Grafana for the log lines of that window
    Then Loki has log lines of each such pod
""")
def test_every_pod_logs_to_loki(grafana: Grafana, podiumd_env: Environment) -> None:
    """Every running pod that wrote log lines in the last LOG_WINDOW has log lines of that window in Loki.

    A short window catches log shipping that stopped; with 24 h, earlier lines hid it.
    """
    if not grafana.uid("loki"):
        pytest.skip("no loki datasource (metrics without logging)")
    namespaces = "|".join(podiumd_env.namespaces)
    query = f'sum by (namespace, pod) (count_over_time({{namespace=~"{namespaces}"}}[{LOG_WINDOW}]))'  # noqa: B907  # LogQL
    in_loki = pods_in_loki(grafana.proxy("loki", "/loki/api/v1/query", {"query": query}))
    now = datetime.now(UTC)
    candidates = running_pods_not_in_loki(podiumd_env.items("pods"), in_loki, now)
    missing = [
        f"{section(p, 'metadata').get('namespace')}/{metadata_name(p)}"
        for p in candidates
        if is_logged_before(
            podiumd_env.kube.run(
                "logs",
                f"pod/{metadata_name(p)}",
                "--all-containers",
                f"--since={LOG_WINDOW}",
                "--timestamps",
                "--limit-bytes=1024",
                namespace=str(section(p, "metadata").get("namespace")),
            ),
            now - LOKI_LAG,
        )
    ]
    assert not missing, f"pods whose logs are not in Loki: {missing}"


@pytest.mark.source(INTEGRATIETEAM, "Monitoring op Request rate (R)")
@pytest.mark.source(INTEGRATIETEAM, "Monitoring op Error rate (E)")
@pytest.mark.source(INTEGRATIETEAM, "Monitoring op Duration (D)")
@pytest.mark.cluster
@pytest.mark.requires("cluster")
@pytest.mark.scenario("""
    Given every deployed component that reports its requests: Keycloak, Frank!Gateway and the Django apps
    When Prometheus is read through Grafana
    Then each such component has series of its requests, with their status code, and of their duration
""")
def test_every_component_reports_rate_errors_and_duration(grafana: Grafana, podiumd_env: Environment) -> None:
    """Prometheus has request, status code and duration series (RED) of each deployed component in RED_METRICS."""
    if not grafana.uid("prometheus"):
        pytest.skip("no prometheus datasource")
    deployed = [c for c in deployed_components(podiumd_env.workload_names) if c in RED_METRICS]
    otel_off = _otel_off(podiumd_env, deployed)
    checked = [c for c in deployed if c not in otel_off]
    if not checked:
        pytest.skip(f"no component of RED_METRICS reports metrics; OpenTelemetry is off for {', '.join(otel_off)}")
    gaps = red_gaps(grafana, checked)
    known = _otel_gaps(podiumd_env, checked)
    unknown = [gap for gap in gaps if gap.partition(":")[0] not in known]
    assert not unknown, f"RED series missing in Prometheus: {unknown}"
    if gaps:
        pytest.xfail("; ".join(sorted({known[gap.partition(":")[0]] for gap in gaps})))
    if otel_off:
        pytest.skip(f"OpenTelemetry is off (not switched on in its deployment) for {', '.join(otel_off)}: not checked")


# Error lines that are no finding. The tests cause most of them: refused requests, data a test deleted before a
# component handled its notification, and components the continuity tests stop (while_disrupted).
# A 500's django.request line shares no id with the api.uncaught_exception line that names its cause, so each known
# issue names the paths of its own 500s; a 500 raised outside DRF's handler logs only the django.request line.
KNOWN_ERRORS = (
    # Loki stores the detail ("Status code: TooManyRequests") as the next line; on ontw-dimp all 493 in 6 h had it.
    KnownError(
        r"^fail: Sentry\.ISentryClient\[0\]$",
        "[omc-13] OMC logs each event its Sentry project refuses over quota (TooManyRequests) as a fail line",
    ),
    # The refused event's JSON, which OMC logs at debug after "Failed envelope '<id>' has payload:".
    KnownError(
        r'^\s+\{"modules":\{"System\.Private\.CoreLib"',
        "[omc-13] OMC logs the payload of each event its Sentry project refuses over quota",
    ),
    KnownError(
        r"\[plugins\.taskManager\] Failed to poll for work: Connection closed while reading the body",
        "[kiss-9] KISS's Kibana 8.19.26 task manager loses its Elasticsearch connection now and then and retries",
    ),
    KnownError(r'"status": 4\d\d, "invalid_params"', "vng-api-common logs each refused request (4xx) at level error"),
    KnownError(
        r'"event": "(invalid_jwt_signature|Invalid signature - possible payload tampering\?)"',
        "the authorisation tests send forged ZGW tokens",
    ),
    KnownError(
        r"\[ERROR\] Response 40[134]: ",
        "the Office Add-in backend logs the refusals and the unknown zaaknummers the tests cause",
    ),
    KnownError(
        r'"/etc/nginx/html/index\.html" is not found', "the api-proxy has no root page; the root check asks for one"
    ),
    # ZAC 5.9 logs the same failure as "asynchronous guard", with the 404 in its exception object.
    KnownError(
        r"Failed to handle signalering event.*HTTP 404 Not Found"
        r'|"loggerName":"net\.atos\.zac\.signalering\.event\.SignaleringEventObserver","level":"SEVERE",'
        r'"message":"asynchronous guard".*"exceptionType":"jakarta\.ws\.rs\.NotFoundException","message":"HTTP 404 Not Found"',
        "ZAC gets the notification of a zaak a test deleted",
    ),
    KnownError(
        r'"message":"asynchronous guard".*"exceptionType":"(net\.atos\.zac\.flowable\.task\.exception\.TaskNotFoundException'
        r'","message":"No open task with id|nl\.info\.client\.zgw\.ztc\.exception\.RoltypeNotFoundException","message":"Roltype'
        r" with aard 'behandelaar')",
        "ZAC's signalering of a taak a test closed, or of a zaak of a test zaaktype without roltype Behandelaar",
    ),
    KnownError(
        r'Zaak\.getStartdatum\(\)\\?" is null',
        "[zac-2] ZAC before 5.11.0: a zaak without startdatum",
    ),
    KnownError(
        r"Case statuses could not be retrieved from OpenZaak", "OMC gets the notification of a status a test deleted"
    ),
    KnownError(
        r'"event": "ignored notification: cannot retrieve zaak"',
        "Open Inwoner gets the notification of a zaak a test deleted",
    ),
    KnownError(r"Submission matching query does not exist", "a test deleted its submission before the mail task ran"),
    KnownError(
        r'open\(\) "[^"]+" failed \(2: No such file or directory\)',
        "nginx logs each request for a file that does not exist (a 404), such as a scanner's GET /media/.env",
    ),
    KnownError(
        r'directory index of "[^"]+" is forbidden',
        "nginx logs each refused directory index (a 403), such as the directory-listing test's GET /media/",
    ),
    KnownError(
        r"connect\(\) (to \S+ )?failed \(11[13]: |recv\(\) failed \(104: ",
        "an nginx proxy whose app restarts or a continuity test stopped",
        while_disrupted=True,
    ),
    KnownError(
        r"Cannot connect to redis://", "a Celery worker while a continuity test restarts Redis", while_disrupted=True
    ),
    KnownError(
        r"in _connparams\\n +conninfo = self\.connection\.client"
        r"|Couldn't apply scheduled task \S+: 'NoneType' object has no attribute 'client'"
        r"|Error \d+ connecting to redis[\w.-]*:\d+|OSError: \[Errno 113\] No route to host",
        "[open-zaak-26] a Celery publish while a continuity test restarts Redis",
        while_disrupted=True,
    ),
    KnownError(
        r"Internal Server Error: /_healthz/readyz/|fail: Microsoft\.Extensions\.Diagnostics\.HealthChecks",
        "a readiness check while a continuity test stops a dependency",
        while_disrupted=True,
    ),
    KnownError(
        r"parse_domain\(\): failed to parse domain: frankgateway-etcd-\d\.frankgateway-etcd-headless",
        "Frank!Gateway while a node drain evicts one of its etcd members",
        while_disrupted=True,
    ),
    KnownError(
        r'"trigger": "on_completion", .*"event": "(pre_)?registration(s\.error|_failure)"',
        "Open Formulieren's first registration attempt while a continuity test stops Open Zaak or Objecten",
        while_disrupted=True,
    ),
    KnownError(
        r"delete_destruction_list_item_failed.*50[234] Server Error",
        "Open Archiefbeheer while a continuity test stops Open Zaak",
        while_disrupted=True,
    ),
    # Start-up and shutdown of components during a deploy, restart or drain.
    KnownError(
        r'relation \\?"[\w.]+\\?" does not exist|column [\w.]+ does not exist|"azure_extension_allow_list"'
        r"|UTC \[\d+\] FATAL:  the database system is shutting down"
        r"|UTC \[\d+\] ERROR:  current transaction is aborted, commands ignored until end of transaction block",
        "a fresh install or a restored dump before the migrations ran, and PostgreSQL's stop",
        while_disrupted=True,
    ),
    # Seen on minikube (fresh install, 2026-12-28): PABC's migrations Job timed out on its first connection while
    # PostgreSQL started the install's databases; Entity Framework retries it.
    KnownError(
        r"fail: Microsoft\.EntityFrameworkCore\.Database\.Connection\[20004\]",
        "a .NET migrations Job's first connection while PostgreSQL is busy with a fresh install",
        while_disrupted=True,
    ),
    # Seen on minikube: Open Notificaties' config Job read notifications_api_common_notificationsconfig while the
    # migrations altered it (fresh install, 2026-12-23); PostgreSQL then aborts the reader, which the Job retries.
    KnownError(
        r"UTC \[\d+\] ERROR:  deadlock detected",
        "a config Job reads a table while a fresh install's migrations alter it",
        while_disrupted=True,
    ),
    KnownError(
        r'(relation|column) \\?"[\w.]+\\?" (of relation \\?"[\w.]+\\?" )?already exists'
        r'|duplicate key value violates unique constraint \\?"pg_type_typname_nsp_index',
        "[podiumd-chart-66] two web pods run the migrations of a fresh install at once",
        while_disrupted=True,
    ),
    KnownError(
        r"^psql:/work/setup\.sql:\d+: ERROR:  query returned no rows|UTC \[\d+\] ERROR:  query returned no rows",
        "ensure-podiumd-admin-user before Keycloak created its realm",
        while_disrupted=True,
    ),
    KnownError(
        # Not an HTTP 401: outside a deploy it means the admin API refuses the operator's token (Jira IN-4044: client
        # scope kc-admin-api missing); during a deploy podiumd-chart-78 below explains it.
        r"d\.a\.k\.config\.KeycloakConfigRunner +: Error "
        r"(during Keycloak import: ([^H]|HTTP ([^4]|4[^0]|40[^1]))|Response)",
        "keycloak-config-cli before Keycloak's admin user exists",
        while_disrupted=True,
    ),
    KnownError(
        r"d\.a\.k\.config\.KeycloakConfigRunner +: Error during Keycloak import: HTTP 401",
        "[podiumd-chart-78] a fresh install's master realm import fails once with HTTP 401, then succeeds on its retry",
        while_disrupted=True,
    ),
    KnownError(
        r"\]\[ERROR\]\[plugins\.(taskManager|security\.session\.index|apm)\] .*"
        r"(search_phase_execution_exception|no_shard_available_action_exception)"
        r"|\]\[ERROR\]\[plugins\.taskManager\] Skipping resolving task document version conflict"
        r"|\]\[ERROR\]\[[^]]+\] .*connect ECONNREFUSED [\d.]+:9200"
        r"|\]\[ERROR\]\[plugins\.(security\.authentication\] License information could not be obtained from Elasticsearch"
        r"|reporting\] Error in Reporting start|apm\] Failed to schedule APM source map migration)",
        "Kibana before Elasticsearch answers or has assigned its shards, or while its two task managers start",
        while_disrupted=True,
    ),
    KnownError(
        r"\(ReconcilerExecutor-keycloakcontroller-\d+\) (ErrorStatusUpdateControl\.patchStatus failed for"
        r"|Uncaught error during event processing) .*Message: Unauthorized"
        r"|\(ReconcilerExecutor-keycloakcontroller-\d+\) Exhausted retries for scope",
        "the old Keycloak operator pod after an upgrade has removed its ServiceAccount (helm-charts #903)",
        while_disrupted=True,
    ),
    KnownError(
        r"org\.jgroups\.protocols\.TCP\] .*: failed sending graceful close to ",
        "Keycloak's cluster link to a pod that stops",
        while_disrupted=True,
    ),
    KnownError(
        r'"event": "(Connection to Redis lost: Retry \(\d+/20\)|\\nRetry limit exceeded while trying to reconnect to the'
        r" Celery redis result store backend|beat: Connection error: (Error -?\d+ connecting to redis-ha-master|Timeout connecting to"
        r" server)"
        r"|Couldn't ack '[^']+', reason:ConnectionError\(|Message Error: Couldn't apply scheduled task \S+: (Error -?\d+"
        r" connecting to redis-ha-master|You can't write against a read only replica)|Unrecoverable error: ReadOnlyError)"
        r"|\"OperationalError\('Error -?\d+ connecting to redis-ha-master(\.[\w.-]+)?:6379",
        "a Celery app while redis-ha restarts or fails over",
        while_disrupted=True,
    ),
    KnownError(
        r'"msg":"(Failed to Get the role Info of the|failed to check redis role, skipping pod|failed to configure sentinel'
        r' pod|Reconciler error|requeue with error)","controller":"redisreplication"'
        r"|status\.masterNode not set in RedisReplication CR",
        "the redis-operator while a redis-ha pod restarts",
        while_disrupted=True,
    ),
    KnownError(
        r'"code": 500, "request": "GET /_healthz/(livez/|readyz/)?", "event": "request_(finished|failed)"'
        r'|"event": "Internal Server Error: /_healthz/(livez/)?"',
        "a health check while the app or a dependency starts",
        while_disrupted=True,
    ),
    KnownError(
        r"has no healthy etcd endpoint available|config_etcd\.lua:\d+: run_watch or check_worker thread terminates"
        r"|resty/etcd/v3\.lua:\d+: attempt to compare nil with number"
        r"|exporter\.lua:\d+: handler\(\): Failed to retrieve cached metrics: data is nil"
        r"|exporter\.lua:\d+: prometheus: failed to reach config server while processing metrics endpoint"
        r'|setting up serving from embedded etcd failed\.","error":"(accept tcp \S+: use of closed network connection'
        r'|(http|mux): [Ss]erver closed)"',
        "Frank!Gateway while its etcd members restart",
        while_disrupted=True,
    ),
    KnownError(
        r'unlink\(\) "/tmp/nginx\.pid" failed \(2: No such file or directory\)'
        r"|upstream prematurely closed connection while reading response header",
        "an nginx proxy whose pod or app restarts",
        while_disrupted=True,
    ),
    KnownError(
        r"openbao-consumer-auth: cannot read frankgateway/consumers: status 404",
        "podiumd-minikube's post-deploy mTLS check calls the inway before the bootstrap registers its consumers",
        while_disrupted=True,
    ),
    KnownError(
        r"core: (skipping invalidation streaming as no GRPC client is present|failed to begin streaming invalidations)",
        "an OpenBao standby before it reaches the active node",
        while_disrupted=True,
    ),
    KnownError(
        r'"message":"(MSC000001: Failed to start service jboss\.deployment\.unit\.|WFLYCTL0013: Operation .*zaakafhandelcomponent'
        r"\.war|WFLYCTL0403: |WFLYSRV0026: .*started \(with errors\)|RESTEASY004655: Unable to invoke request: |UT005071:"
        r" Undertow request failed|UT00502[23]: |UT015023: This Context has been already destroyed|XNIO00(0011|1009|7007): "
        r"|WFLYTX0002: |Service is not installed|ARJUNA016102: The transaction is not active!)",
        "ZAC while Open Zaak or Keycloak does not answer at its start, or while it stops",
        while_disrupted=True,
    ),
    KnownError(
        r'"log\.level":"FATAL","message":"(Started (Frank!Framework Console|Ladybug TestTool) in \d+ ms'
        r"|unable to start application)"
        r"|main ERROR Log4j API could not find a logging provider\.|checkThreadLocalMapForLeaks The web application",
        "Zaakbrug's Frank!Framework logs its start at level fatal and thread leaks at its stop",
        while_disrupted=True,
    ),
    KnownError(
        r'msg="(Loki health check failed" error="error from loki: <html>|failed to save dashboard"|Post-timeout activity"'
        r'|Unhandled Error" err="apiserver (received an error|was unable to write)|Error processing check" app=advisor'
        r'|failed to fast-join the memberlist cluster at startup"|error getting ingester clients" err="empty ring"'
        r'|Failed to send gossip to [^"]+: transport is shutting down"|Server lock for secret migration already exists")'
        r'|(error|reason)="(store set: kv set: )?database is locked"',
        "Grafana and Loki while they start or stop",
        while_disrupted=True,
    ),
    KnownError(
        r'msg="Failed to connect to clamd" err="dial tcp \[::1\]:3310: connect: connection refused"',
        "the ClamAV exporter before clamd listens",
        while_disrupted=True,
    ),
    KnownError(
        r"\]\[ERROR\]\[(plugins\.[\w.-]+|status[\w.]*|elasticsearch-service)\] .*(resource_already_exists_exception"
        r"|Request timed out|Error fetching value lists? (overview|items) metrics|is now (critical|unavailable)"
        r"|Error installing data service|Re-authentication is not possible)",
        "Kibana while Elasticsearch starts",
        while_disrupted=True,
    ),
    KnownError(
        r"io\.cloudbeaver\.server\.(CBPlatform - \tDriver '\w+' is missing library"
        r"|CBApplication - Error loading server auto configuration)",
        "CloudBeaver at its start",
        while_disrupted=True,
    ),
    KnownError(
        r"StaticHostProvider Unable to resolve address: zac-solr-solrcloud-zookeeper"
        r'|Reconciler error\t\{"controller": "solrcloud"|"msg":"Reconciler error","controller":"zookeepercluster"',
        "ZAC's Solr and ZooKeeper while they start",
        while_disrupted=True,
    ),
    KnownError(
        r"Signal handler <function worker_ready at 0x[0-9a-f]+> raised: FileNotFoundError",
        "Open Klant's worker at its start",
        while_disrupted=True,
    ),
    KnownError(r"fk_id_mail_template", "[zac-60] deleting a mailtemplate linked to a zaaktype fails at the database"),
    KnownError(
        r'"event": "invalid_jsonschema"'
        r'|(registration_failure.*|"error": ")400 Client Error: Bad Request for url: \S+/api/v2/objects',
        "[podiumd-chart-42] [podiumd-chart-59] Objecten refuses the productaanvraag of a vestiging, line or polygon",
    ),
    KnownError(
        r'open\(\) "/app/media//custom_fonts/',
        "Open Inwoner's stylesheet asks for uploaded fonts first and falls back to its own",
    ),
    KnownError(
        r'err(or)?="(rpc error: code = Canceled|context canceled)|error notifying scheduler about finished query',
        "Loki logs a query its client gave up on",
    ),
    # No known issue (integration team, 2026-12-09): Frank!Gateway drops etcd soon; remove this entry with it.
    KnownError(
        r"ERROR: Failed to decode request: http: invalid Read on closed Body",
        "etcd's gRPC gateway when APISIX closes a watch that was idle for 50 s, as it does by design",
    ),
    KnownError(
        r"Trying to delete zaak with archiefactiedatum in the future",
        "the vernietiging test destroys a zaak that is not yet due",
    ),
    KnownError(
        r'unique constraint "unique_user_case_(status|info_object)"',
        "Open Inwoner drops a second delivery of a notification through this unique constraint",
    ),
    KnownError(
        r"datamodel_(notificati_abonnement_id|scheduledn_sub_id)_\w+_fk|Internal Server Error: /api/v1/abonnement/"
        r'|"code": 500, "request": "(DELETE /api/v1/abonnement/|POST /api/v1/(notificaties|cloudevents)")'
        r'|Internal Server Error: /api/v1/(notificaties|cloudevents)"|scheduled_notification_does_not_exist'
        r"|send_to_sub\[\S+\] raised unexpected: DatabaseError"
        # Open Zaak raises this Django error too.
        r"|/app/src/nrc/api/tasks\.py.*Save with update_fields did not affect any rows"
        # The cloudevent is stored before the 500, so Open Notificaties refuses each retry as a duplicate (400).
        r'|"source": "openvtb", .*"event": "cloudevent_delivery_failed", .*(500 Server|400 Client) Error: '
        r"[\w ]+ for url: \S+/api/v1/cloudevents"
        # The task's last try ends so; a worker restart can deliver that try again a day later.
        r"|send_cloudevent\[\S+\] raised unexpected: CloudEventException\(\)"
        r'|in send_cloudevent\\n +raise CloudEventException from exc\\n.*"event": "task_failed"',
        "[open-notificaties-2] an abonnement deleted while Open Notificaties delivers to it",
    ),
    KnownError(
        r'authorizations_applicatie_uuid_key|"(code": 500, "request": "POST|event": "Internal Server Error:) /api/v1/callbacks"'
        # The auth middleware stores the applicatie of a client not cached yet; the 500 names the request's own path.
        r"|in _save_auth\\n.*on a serializer with invalid data"
        # The callback path logs its traceback as api.uncaught_exception.
        r"|applicatie_serializer\.save\(\)\\n.*on a serializer with invalid data",
        "[open-notificaties-3] one new applicatie stored twice at once (callback or auth middleware)",
    ),
    KnownError(
        # Only an app without a broker falls back to localhost; with redis-ha the line names redis-ha-master.
        r'"event": "log_saving_failed", .*OperationalError\(\\?\'\[Errno 111\] Connection refused',
        "[podiumd-chart-64] Referentielijsten without a Celery broker",
    ),
    KnownError(
        r"KeyError\('selectielijstklasse'\)|get_selectielijstklasse\(",
        "[open-archiefbeheer-16] a destruction after a test restored the empty Archiefinstellingen fails on its report",
    ),
    KnownError(r'cycle while evaluating variable "csp_headers"', "[open-archiefbeheer-17] the nginx CSP map"),
    KnownError(
        r'msg="failed to search for dashboards" error="failed to get or create provisioning folder.*'
        r"failed to update index to guarantee strong consistency",
        "[grafana-1] Grafana 12.3.0's search index sometimes fails a dashboard provisioning run",
    ),
    KnownError(
        r'"event": "Error fetching (raw zaken for group|and pre-processing formulieren)".*401 Client Error: '
        r"Unauthorized for url: https://[^/]+/(zgw-apis-provider|formulieren-provider)/",
        "[externalspodiumd-12] the eSuite refuses Open Inwoner's client",
        environment_issue="externalspodiumd-12",
    ),
    KnownError(
        r'"event": "eSuite failed during profile update".*401 Client Error: Unauthorized for url: '
        r"https://[^/]+/klanten-api-provider/",
        "[externalspodiumd-12] the eSuite refuses Open Inwoner's client",
        environment_issue="externalspodiumd-12",
    ),
    # These lines have no status code: on such an environment any failure of the eSuite's questions or klant sync is
    # excused.
    KnownError(
        r'"service_type": "esuite", "event": "Error fetching questions for service"|'
        r'"event": "Error updating klant during post-registration sync"',
        "[externalspodiumd-12] the eSuite refuses Open Inwoner's client",
        environment_issue="externalspodiumd-12",
    ),
    KnownError(
        r'"event": "Failed to update klant via eSuite during registration".*'
        r"ValueError: You must specify .user_kvk_or_rsin. if .vestigingsnummer. is set",
        "[open-inwoner-20] Open Inwoner 2.5 makes no eSuite klant for a vestiging whose company has no RSIN; "
        "not yet reported upstream",
    ),
    KnownError(
        r'"event": "Callback failed for instrument [^"]+", "exc_info": \["<class .django\.db\.utils\.OperationalError.>", '
        r'"OperationalError\(.the connection is closed.\)"',
        "[maykin-common-2] the OTEL gauge callbacks of web, worker and beat pods keep a closed database connection until a restart",
    ),
    KnownError(r"name=frankgateway-alerts .*level=error", "[podiumd-chart-61] Grafana provider without its dashboard"),
    KnownError(
        r'msg="Failed to read response" err="read tcp \S+:3310: i/o timeout"',
        "[podiumd-chart-62] the ClamAV exporter's scrape race",
    ),
    KnownError(
        r"Could not retrieve status type config for url", "[open-inwoner-10] a statustype without configuration"
    ),
    KnownError(
        r"CredentialFactory properties to use the new namespace", "[zaakbrug-6] ff-common's legacy CredentialFactory"
    ),
    KnownError(
        r'"event": "Internal Server Error: /500\.json"|views\.py\\", line \d+, in get\\n +raise self\.exception_cls\(\)',
        "Open Zaak renders the page of a 500 whose own line names the cause",
    ),
    KnownError(r"^\s+Severity: ERROR$", "Npgsql repeats the severity of an exception whose fail: line is checked"),
    KnownError(
        r"AttributeError: 'StatusType' object has no attribute 'catalogus'"
        r'|"event": "Internal Server Error: /(besluiten/api/v1/besluiten|zaken/api/v1/zaken)"',
        "[open-zaak-5] a statustype URL",
    ),
    KnownError(
        r"TypeError: Model instances without primary key value are unhashable"
        r'|"event": "Internal Server Error: /zaken/api/v1/zaken/[0-9a-f-]+"',
        "[open-zaak-1] Open Zaak before 1.31.0: the DELETE of a zaak with a resultaat",
    ),
    KnownError(
        r"FileNotFoundError: \[Errno 2\] No such file or directory: '/app/private-media/"
        r'|"event": "Internal Server Error: /documenten/api/v1/enkelvoudiginformatieobjecten/[0-9a-f-]+/unlock"',
        "[open-zaak-4] the unlock of a document whose bestandsdelen another document with its bestandsnaam took",
    ),
    KnownError(
        r"AttributeError: 'list' object has no attribute 'get'"
        r'|"code": 500, "request": "POST /api/v2/objects"',
        "[open-object-1] an object of a draft-07 objecttype schema with an items list",
    ),
    KnownError(
        r'"event": "object_type_version_not_found"',
        "Objecten logs at level error the unknown objecttype version a test sends; it answers 400",
    ),
    KnownError(
        r'Key \(zaaktype_id, statustypevolgnummer\)=|"event": "Internal Server Error: /catalogi/api/v1/statustypen"',
        "[open-zaak-12] a duplicate statustype volgnummer",
    ),
    KnownError(
        r'catalogi_roltype_zaaktype_id_omschrijving_\w+_uniq|"event": "Internal Server Error: /catalogi/api/v1/roltypen"',
        "[open-zaak-22] a duplicate roltype omschrijving",
    ),
    KnownError(
        r"Key \(identificatie, bronorganisatie\)=\([^)]+\) already exists",
        "[open-zaak-24] concurrent creates of zaken with one identificatie",
    ),
    KnownError(
        r"Key \(identificatie, verantwoordelijke_organisatie\)=\(BESLUIT-"
        r'|"event": "Internal Server Error: /besluiten/api/v1/besluiten"',
        "[open-zaak-8] concurrent besluit creates",
    ),
    KnownError(
        r"ValueError: Cannot use None as a query value"
        r'|"event": "Internal Server Error: /documenten/api/v1/enkelvoudiginformatieobjecten"',
        "[open-zaak-10] an empty vertrouwelijkheidaanduiding",
    ),
    KnownError(
        r"The base part of url http://openzaak\.invalid/"
        r'|"event": "Internal Server Error: /documenten/api/v1/objectinformatieobjecten"',
        "[open-zaak-6] the objectinformatieobject test names an object on an unknown host",
    ),
    KnownError(
        r'ZaakBesluit\.DoesNotExist|"event": "Internal Server Error: /besluiten/api/v1/besluiten/[0-9a-f-]+"',
        "[open-zaak-7] deleting a besluit of a zaak that holds a document",
    ),
    KnownError(r"Reverse for 'zaakeigenschap-detail'", "[open-zaak-15] expand=eigenschappen.eigenschap"),
    KnownError(
        r"TypeError: Model instances without primary key value are unhashable"
        r'|"event": "Internal Server Error: /zaken/api/v1/zaken/[0-9a-f-]+"',
        "[open-zaak-1] deleting a zaak with a resultaat",
        fixed_in=("openzaak", DELETE_WITH_RESULTAAT_FIXED),
    ),
    KnownError(
        r"No such file or directory: '/app/private-media/"
        r'|"event": "Internal Server Error: /documenten/api/v1/enkelvoudiginformatieobjecten/[0-9a-f-]+/unlock"',
        "[open-zaak-4] concurrent unlocks of documents uploaded in parts under one bestandsnaam",
        fixed_in=("openzaak", (1, 31, 0)),
    ),
    KnownError(
        r"EnkelvoudigInformatieObject\.DoesNotExist"
        r'|"event": "Internal Server Error: /(zaken/api/v1/zaakinformatieobjecten|besluiten/api/v1/besluitinformatieobjecten)"',
        "[open-zaak-28] a list of zaak or besluit links filtered on a deleted document",
        fixed_in=("openzaak", DELETED_OBJECT_FILTER_FIXED),
    ),
    KnownError(
        r"RequestDataTooBig: Request body exceeded|DRC API implementation: 502 .*convertEnkelvoudigInformatieObjectToPDF"
        r'|"event": "Internal Server Error: /documenten/api/v1/enkelvoudiginformatieobjecten/[0-9a-f-]+"',
        "[zac-44] the converted PDF exceeds Open Zaak's request limit",
    ),
    KnownError(
        r"Max retries exceeded with url: /webhook \(Caused by NameResolutionError\(.*\.example\.invalid"
        r'|"event": "Internal Server Error: /api/v1/abonnement"|"code": 500, "request": "POST /api/v1/abonnement"',
        "[open-notificaties-1] an abonnement with an unreachable callback",
    ),
    KnownError(
        r"'NoneType' object has no attribute 'url'.*in process_review_response"
        r"|process_review_response\[[0-9a-f-]+\] raised unexpected: AttributeError\(\"'NoneType' object has no attribute 'url'\"\)",
        "[open-archiefbeheer-6] a review of a zaak deleted elsewhere",
    ),
    KnownError(
        r'"plugin": "worldline", "event": "hosted_checkout_creation_failed"'
        r'|Internal Server Error: /payment/[0-9a-f-]+/worldline/start|"request": "POST /payment/[0-9a-f-]+/worldline/start"',
        "[open-formulieren-10] a payment start while Worldline is down",
    ),
    KnownError(r'"message":"SmartDocuments is disabled"', "[zac-53] document maken without SmartDocuments"),
    KnownError(
        r"Unable to deserialize property 'resource' because of: Problem adapting object of type class"
        r" nl\.info\.zac\.notification\.Resource ",
        "[zac-66] a notification of a resource ZAC does not know, such as substatus",
    ),
    KnownError(
        r"Row was already updated or deleted by another transaction for entity \[nl\.info\.zac\.admin\.model\.",
        "[zac-26] zaakafhandelparameters saved after another save",
    ),
    KnownError(
        r'"message":"ARJUNA016(102: The transaction is not active!|053: Could not commit transaction\.)'
        r'.*"method":"handleZaaktype"'
        r'|duplicate key value violates unique constraint "zaaktype_configuration_uuid_zaaktype_key"',
        "[zac-45] parallel notifications of a new zaaktype version: the reaper aborts one stuck on the configuration"
        " cache, or one inserts its configuration second",
    ),
    KnownError(
        r"Failed to handle signalering event: \w+ ZAAK_DOCUMENT_TOEGEVOEGD .*RoltypeNotFoundException: Roltype with aard"
        r" 'behandelaar'",
        "[zac-65] a document on a zaak whose zaaktype has no Behandelaar roltype",
    ),
    KnownError(
        r'"message":"Cannot parse null string".*ZaakRestService","method":"terminateZaak"',
        "[zac-31] afbreken without reden",
    ),
    KnownError(
        r'"message":" : null".*NullFilteringReaderInterceptor', "[zac-28] an unknown vertrouwelijkheidaanduiding"
    ),
    KnownError(r"DetachedDocumentService\.create, parameter reason", "[zac-11] ontkoppelen without reden"),
    KnownError(r"KVK nummer and vestigingsnummer are required", "[zac-27] a vestiging initiator without kvkNummer"),
    KnownError(r"getBijlagen\(\.\.\.\) must not be null", "[zac-36] an inbox productaanvraag without bijlagen"),
    KnownError(
        r"Required field 'vertrouwelijkheidaanduiding' is missing|'ONBEKEND' is not a valid 'vertrouwelijkheidaanduiding'",
        "the BPMN mail test sends a mail without a valid vertrouwelijkheidaanduiding",
    ),
    KnownError(
        r'"Error while closing command context".*InputValidationFailedException.*"processBrondatumProcedure"',
        "the BPMN brondatum test completes the closing taak with a brondatum before the einddatum",
    ),
    KnownError(
        r'"message":"Unexpected failure while reindexing".*"exceptionType":"(jakarta\.ws\.rs\.NotFoundException'
        r'|nl\.info\.client\.zgw\.shared\.exception\.ZgwValidationErrorException",.*zaak \[invalid_choice\])',
        "ZAC reindexes a zaak a test deleted (Open Zaak answers 404, or 400 to its zaakinformatieobjecten)",
    ),
    KnownError(
        r"Failed to handle signalering event: \w+ ZAAK_OP_NAAM .*zaak \[invalid_choice\]",
        "ZAC gets the notification of a rol of a zaak a test deleted",
    ),
    KnownError(
        r'"filename": "ptest-[^"]*", .*"event": "Failed to upload document for zaak"',
        "the refused upload test sends a document Open Zaak refuses",
    ),
    KnownError(
        r'"reason": "different_owner", "event": "object_ownership_failure"',
        "the objects prefill test opens a form with another person's object",
    ),
    KnownError(
        r"Uncaught server error: jakarta\.ws\.rs\.WebApplicationException: Feature not enabled",
        "the Keycloak features test asks for impersonation, which is off",
    ),
    KnownError(
        r"java\.lang\.RuntimeException: org\.frankframework\.xml\.SaxException: exitState=ERROR",
        "the Zaakbrug test sends a status at a datum that already has one",
    ),
    # Lines with only a logger name, the same for a refusal and a 500: explained only while a test provokes them.
    KnownError(
        r"^fail: (InterneTaakAfhandeling\.Web\.Server\.\S+|Microsoft\.AspNetCore\.Diagnostics\.ExceptionHandlerMiddleware"
        r"|Microsoft\.EntityFrameworkCore\.(Update|Database\.Command))\[\d+\]\s*$",
        "[ita-7] ITA logs a refused request at level error, also every request while Keycloak is not yet reachable",
        while_disrupted=True,
        while_provoked="ita",
    ),
    KnownError(
        r"^fail: Microsoft\.EntityFrameworkCore\.Database\.Command\[20102\]\s*$"
        # PostgreSQL logs the same refusal.
        r'|ERROR:  update or delete on table "domain" violates foreign key constraint "fk_mapping_domain_domain_id"',
        "[pabc-2] PABC logs the foreign key's refusal of a domain delete at level error",
        while_provoked="pabc",
    ),
    KnownError(
        r'ERROR:  duplicate key value violates unique constraint "IX_Kanalen_Naam"',
        "PostgreSQL logs its refusal of a second ITA kanaal with the same naam, which ITA answers with 409",
        while_provoked="ita",
    ),
    KnownError(
        r'violates unique constraint "un_dashboard_card"|"message":"ARJUNA016053: Could not commit transaction\.',
        "[zac-70] a second add of a dashboard card: PostgreSQL refuses the row and ZAC answers 500",
        while_provoked="zac",
    ),
    KnownError(
        r'"event": "validate_jsonschema failed: JSON not valid"',
        "Open VTB logs a verzoek refused by its verzoektype's schema at level error, with a traceback",
        while_provoked="openvtb",
    ),
    KnownError(
        r"^fail: WebQueries\.(BRP\.KeycloakTokenService|MOBB\.MessageBoxScenarioImplementation)\[\d+\]\s*$",
        "[omc-6] OMC's letter fallback without Keycloak and BRP settings",
        while_provoked="omc",
    ),
    KnownError(
        r"in _dollar_id\\n.*AttributeError: 'list' object has no attribute 'get'"
        r'|"event": "Internal Server Error: /api/v2/objects"',
        "[open-object-1] an object of a draft-07 schema with items as a list",
        while_provoked="objecten",
    ),
)
# Covers a tier run before this test; Loki on minikube answers a longer window too slowly.
ERROR_WINDOW = "1h"


@pytest.mark.source(INTEGRATIETEAM, "PodiumD logging: er staan geen onverwachte errors/warnings")
@pytest.mark.check_env("platform", "fix the cause of each line, or register it as a known issue")
@pytest.mark.scenario("""
    Given the log lines of the last hour in Loki, of the application and the monitoring namespace
    When the lines at level error or worse are read through Grafana
    Then each is a known issue or noise the tests cause
    And errors of a stopped component count as noise only while the environment was booked as disrupted
    And errors of a restarting component also count as noise during a deploy and in the 10 minutes after it
    And so do they while the cluster autoscaler removes a node and in the 10 minutes after it
    And errors a test provokes on purpose count as noise only while that test ran
    And errors of a known issue count only below the component version that fixes it
""")
def test_logs_have_no_unexpected_errors(grafana: Grafana, podiumd_env: Environment) -> None:
    """Loki has no error line of the last ERROR_WINDOW that KNOWN_ERRORS leaves unexplained."""
    if not grafana.uid("loki"):
        pytest.skip("no loki datasource (metrics without logging)")
    # None until env-ledger.py has `status --json`: the while_disrupted errors then explain lines at any time.
    disruptions = disruptive_windows(podiumd_env)
    if disruptions is not None:
        disruptions = [*disruptions, *deploy_windows(podiumd_env), *scale_down_windows(podiumd_env)]
    windows = provoked.windows(provoked.entries(podiumd_env.kube), datetime.now(UTC))
    issues = podiumd_env.profile.setting_list(ENVIRONMENT_ISSUES)
    versions = component_versions(podiumd_env, sorted({error.fixed_in[0] for error in KNOWN_ERRORS if error.fixed_in}))
    known = [error for error in KNOWN_ERRORS if error.is_known_on(issues, versions)]
    found = unexpected_errors(grafana, podiumd_env.namespaces, known, ERROR_WINDOW, disruptions, provoked=windows)
    assert not found, "\n".join([f"unexpected error lines in Loki, last {ERROR_WINDOW}:", *found])
