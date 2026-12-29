"""Unit tests for the Grafana client."""

import itertools
import re

from datetime import UTC
from datetime import datetime
from datetime import timedelta
from urllib.parse import parse_qs
from urllib.parse import unquote
from urllib.parse import unquote_plus

import pytest
import requests

from podiumd_tests.credentials import env_var_name
from podiumd_tests.grafana import ERROR_LINE
from podiumd_tests.grafana import ERROR_WORDS
from podiumd_tests.grafana import RED_METRICS
from podiumd_tests.grafana import Grafana
from podiumd_tests.grafana import GrafanaError
from podiumd_tests.grafana import KnownError
from podiumd_tests.grafana import available_replicas
from podiumd_tests.grafana import connected_grafana
from podiumd_tests.grafana import down_targets
from podiumd_tests.grafana import error_lines_query
from podiumd_tests.grafana import error_summary
from podiumd_tests.grafana import grafana_auth
from podiumd_tests.grafana import is_logged_before
from podiumd_tests.grafana import logged_lines
from podiumd_tests.grafana import loki_time
from podiumd_tests.grafana import monitors_without_targets
from podiumd_tests.grafana import otel_jobs_query
from podiumd_tests.grafana import outside
from podiumd_tests.grafana import pods_in_loki
from podiumd_tests.grafana import red_gaps
from podiumd_tests.grafana import running_pods_not_in_loki
from podiumd_tests.grafana import target_count
from podiumd_tests.grafana import unexpected_errors
from podiumd_tests.grafana import without_metrics
from podiumd_tests.responses import UnexpectedStatusError

DATASOURCES = [
    {"name": "Prometheus", "type": "prometheus", "uid": "prom-1"},
    {"name": "loki", "type": "loki", "uid": "loki-1"},
]


BASE = "https://grafana.example.test"


def grafana_with(_sent, auth=None):
    """A Grafana with datasources loaded; _sent only makes callers install the fake answers first."""
    grafana = Grafana(requests.Session(), BASE, auth)
    grafana.load_datasources()
    return grafana


def test_datasources_are_found_by_type(fake_http):
    grafana = grafana_with(fake_http({"/api/datasources": (200, DATASOURCES)}))
    assert grafana.uid("loki") == "loki-1"
    assert grafana.uid("tempo") is None


def test_login_problem_leaves_no_datasources(fake_http):
    fake_http({"/api/datasources": (401, {"message": "Unauthorized"})})
    grafana = Grafana(requests.Session(), BASE)
    assert grafana.load_datasources().status_code == 401
    assert grafana.datasources == []


def test_proxy_goes_through_the_datasource_uid_with_auth(fake_http):
    sent = fake_http(
        {
            "/api/datasources": (200, DATASOURCES),
            "/api/datasources/proxy/uid/loki-1/loki/api/v1/query_range": (200, {"status": "success"}),
        }
    )
    grafana = grafana_with(sent, auth=("viewer", "pw"))
    assert grafana.proxy("loki", "/loki/api/v1/query_range", {"limit": "5"}) == {"status": "success"}
    assert sent[-1].url == f"{BASE}/api/datasources/proxy/uid/loki-1/loki/api/v1/query_range?limit=5"
    assert sent[-1].headers["Authorization"].startswith("Basic ")


def test_proxy_errors(fake_http):
    grafana = grafana_with(fake_http({"/api/datasources": (200, DATASOURCES)}))
    with pytest.raises(GrafanaError, match="no tempo datasource"):
        grafana.proxy("tempo", "/api/search")
    with pytest.raises(UnexpectedStatusError, match="HTTP 404, expected 200"):
        grafana.proxy("prometheus", "/api/v1/targets")


def test_connected_grafana_is_none_without_the_login_it_needs(fake_http, env_factory):
    fake_http({"/api/datasources": (401, {"message": "Unauthorized"})})
    assert connected_grafana(requests.Session(), BASE, env_factory().credentials) is None


def test_connected_grafana_has_its_datasources(fake_http, env_factory):
    fake_http({"/api/datasources": (200, DATASOURCES)})
    grafana = connected_grafana(requests.Session(), BASE, env_factory().credentials)
    assert grafana is not None
    assert grafana.uid("prometheus") == "prom-1"


def test_available_replicas_reads_kube_state_metrics(fake_http):
    query = "/api/datasources/proxy/uid/prom-1/api/v1/query"
    shown = {"data": {"result": [{"metric": {"deployment": "zac"}, "value": [1796219764.9, "0"]}]}}
    sent = fake_http({"/api/datasources": (200, DATASOURCES), query: (200, shown)})
    assert available_replicas(grafana_with(sent), "podiumd", "zac") == 0
    assert "deployment='zac'" in unquote(sent[-1].url)


def test_available_replicas_is_none_without_the_series(fake_http):
    query = "/api/datasources/proxy/uid/prom-1/api/v1/query"
    sent = fake_http({"/api/datasources": (200, DATASOURCES), query: (200, {"data": {"result": []}})})
    assert available_replicas(grafana_with(sent), "podiumd", "zac") is None
    no_prometheus = fake_http({"/api/datasources": (200, DATASOURCES[1:])})
    assert available_replicas(grafana_with(no_prometheus), "podiumd", "zac") is None


def test_down_targets():
    body = {
        "data": {
            "activeTargets": [
                {"labels": {"job": "zac-admin"}, "scrapeUrl": "http://zac:9990/metrics", "health": "up"},
                {
                    "labels": {"job": "tempo"},
                    "scrapeUrl": "http://tempo:3200/metrics",
                    "health": "down",
                    "lastError": "connection refused",
                },
                {
                    "labels": {"job": "elastic-operator"},
                    "scrapeUrl": "http://eck:8080/metrics",
                    "health": "unknown",
                    "lastError": "",
                    "scrapeInterval": "5m",
                    "scrapeTimeout": "10s",
                },
            ]
        }
    }
    assert target_count(body) == 3
    assert down_targets(body, timedelta(minutes=5)) == ["tempo http://tempo:3200/metrics: connection refused"]
    assert down_targets(body, timedelta(minutes=6))[1] == "elastic-operator http://eck:8080/metrics: unknown"
    assert down_targets({"data": {}}, timedelta()) == []
    assert target_count({}) == 0


def test_grafana_auth_needs_both_secrets(env_factory):
    assert grafana_auth(env_factory().credentials) is None
    only_user = {env_var_name("grafana_username"): "viewer"}
    assert grafana_auth(env_factory(environ=only_user).credentials) is None
    both = {**only_user, env_var_name("grafana_password"): "pw-1234"}
    assert grafana_auth(env_factory(environ=both).credentials) == ("viewer", "pw-1234")


def test_monitor_without_active_target_is_reported():
    body = {"data": {"activeTargets": [{"scrapePool": "serviceMonitor/ns/keycloak/0", "health": "up"}]}}
    monitors = ["serviceMonitor/ns/keycloak", "podMonitor/ns/traefik", "serviceMonitor/ns/keycloak-operator"]
    assert monitors_without_targets(monitors, body) == ["podMonitor/ns/traefik", "serviceMonitor/ns/keycloak-operator"]


def test_otel_jobs_query_uses_the_otel_service_names():
    query = otel_jobs_query(["openformulieren", "keycloak", "objecten"])
    assert query == 'group by (job) ({job=~"(.+/)?(objects|openforms|openobject)(-.+)?"})'


def test_without_metrics():
    targets = {
        "data": {
            "activeTargets": [
                {"scrapePool": "serviceMonitor/ns/keycloak/0", "health": "up"},
                {"scrapePool": "podMonitor/ns/redis-ha/0", "health": "down"},
                {"scrapePool": "serviceMonitor/ns/frankgateway-outway/0", "health": "up"},
                {"scrapePool": "kubernetes-pods", "health": "up"},
            ]
        }
    }
    otel = {
        "data": {
            "result": [
                {"metric": {"job": "openzaak"}},
                {"metric": {"job": "podiumd/openforms"}},
                {"metric": {"job": "openinwoner-web"}},
                {"metric": {"job": "openobjectx"}},
                {"metric": {"job": "podiumd/zac"}},
            ]
        }
    }
    components = ["keycloak", "redis", "frankgateway", "clamav", "openzaak", "openformulieren", "openvtb", "zac"]
    components += ["openinwoner", "objecten"]
    assert without_metrics(components, targets, otel) == (["clamav", "redis"], ["objecten", "openvtb"])
    # Objecten 3.x reports as objects.
    otel["data"]["result"].append({"metric": {"job": "podiumd/objects-worker-celery"}})
    assert without_metrics(components, targets, otel)[1] == ["openvtb"]


def pod(name, phase="Running", created="2026-10-20T08:00:00Z"):
    return {"metadata": {"namespace": "ns", "name": name, "creationTimestamp": created}, "status": {"phase": phase}}


def test_running_pods_not_in_loki_skips_young_and_finished_pods():
    body = {"data": {"result": [{"metric": {"namespace": "ns", "pod": "logged"}, "value": [0, "3"]}]}}
    pods = [pod("logged"), pod("silent"), pod("young", created="2026-10-20T08:55:00Z"), pod("done", phase="Succeeded")]
    now = datetime(2026, 10, 20, 9, 0, tzinfo=UTC)
    assert running_pods_not_in_loki(pods, pods_in_loki(body), now) == [pods[1]]


def test_logged_before_reads_the_first_timestamp():
    logs = "2026-10-29T11:03:08.451094127Z first\n2026-10-29T11:04:00.000000001Z second\n"
    assert is_logged_before(logs, datetime(2026, 10, 29, 11, 3, 9, tzinfo=UTC))
    assert not is_logged_before(logs, datetime(2026, 10, 29, 11, 3, 8, tzinfo=UTC))
    assert not is_logged_before("", datetime(2026, 10, 29, 11, 3, 9, tzinfo=UTC))


PROMETHEUS_QUERY = "/api/datasources/proxy/uid/prom-1/api/v1/query"


def test_red_metrics_of_django_apps_use_their_otel_jobs():
    assert RED_METRICS["openformulieren"].requests == (
        'http_server_duration_milliseconds_count{job=~"(.+/)?(openforms)(-.+)?"}'
    )
    assert "zac" not in RED_METRICS


def test_red_gaps_name_each_missing_series(fake_http):
    series = {"data": {"result": [{"metric": {"status": "200"}, "value": [1, "3"]}]}}
    sent = fake_http({"/api/datasources": (200, DATASOURCES), PROMETHEUS_QUERY: (200, series)})
    assert red_gaps(grafana_with(sent), ["keycloak"]) == []
    assert "count by (status) (last_over_time(http_server_requests_seconds_count" in unquote_plus(sent[-2].url)
    assert "[24h]))" in unquote_plus(sent[-1].url)
    no_status = {"data": {"result": [{"metric": {}, "value": [1, "3"]}]}}
    sent = fake_http({"/api/datasources": (200, DATASOURCES), PROMETHEUS_QUERY: (200, no_status)})
    assert red_gaps(grafana_with(sent), ["keycloak"]) == ["keycloak: no errors"]
    sent = fake_http({"/api/datasources": (200, DATASOURCES), PROMETHEUS_QUERY: (200, {"data": {"result": []}})})
    expected = ["frankgateway: no rate", "frankgateway: no errors", "frankgateway: no duration"]
    assert red_gaps(grafana_with(sent), ["frankgateway"]) == expected


def test_error_words_pass_every_line_error_line_matches():
    lines = [
        '"level": "error"',
        '"level":"critical"',
        '"level": "fatal"',
        "level=ERROR",
        "level=crit",
        "[error]",
        "[Crit]",
        "[alert]",
        "[emerg]",
        "fail: x",
        "crit: x",
        "SEVERE x",
        "x FATAL y",
        "CRITICAL",
        "an ERROR",
    ]
    assert all(re.search(ERROR_LINE, line) for line in lines)
    assert all(re.search(ERROR_WORDS, line) for line in lines)


def test_a_known_error_refuses_a_backtick_in_its_pattern():
    with pytest.raises(ValueError, match="backtick"):
        KnownError("must specify `user_kvk_or_rsin`", "[open-inwoner-20] ...")


@pytest.mark.parametrize("pattern", ["a(?!b)", "a(?=b)", "(?<=a)b", "(?<!a)b"])
def test_a_known_error_refuses_a_lookaround(pattern):
    with pytest.raises(ValueError, match="lookaround"):
        KnownError(pattern, "...")


def test_error_lines_query_leaves_out_known_errors():
    query = error_lines_query(["podiumd", "monitoring"], [KnownError("fk_id_mail_template", "[zac-60] ...")])
    assert query.startswith('{namespace=~"podiumd|monitoring"} |~ `')
    assert query.endswith(" !~ `fk_id_mail_template`")


def test_error_summary_counts_lines_that_differ_in_numbers_and_ids():
    nginx = "2026/12/02 17:29:59 [error] 77#77: *6870 cycle while evaluating variable"
    body = {
        "data": {
            "result": [
                {
                    "stream": {"namespace": "podiumd", "container": "nginx"},
                    "values": [["2", nginx], ["1", nginx.replace("6870", "6855")]],
                },
                {"stream": {"namespace": "podiumd", "container": "zac"}, "values": [["3", '{"level":"SEVERE"}']]},
            ]
        }
    }
    assert error_summary(body) == [f"podiumd/nginx 2x: {nginx}", 'podiumd/zac 1x: {"level":"SEVERE"}']
    assert error_summary({"data": {"result": []}}) == []


def test_unexpected_errors_asks_loki_for_the_window_in_slices(fake_http):
    path = "/api/datasources/proxy/uid/loki-1/loki/api/v1/query_range"
    sent = fake_http({"/api/datasources": (200, DATASOURCES), f"POST {path}": (200, {"data": {"result": []}})})
    assert unexpected_errors(grafana_with(sent), ["podiumd"], [], "1h") == []
    ranges = [parse_qs(request.body) for request in sent if path in request.url]
    spans = [int(query["end"][0]) - int(query["start"][0]) for query in ranges]
    assert len(spans) == 4
    assert set(spans) == {15 * 60 * 10**9}
    assert all(newer["start"] == older["end"] for newer, older in itertools.pairwise(ranges))


def test_logged_lines_are_the_workloads_lines_with_the_text(fake_http, monkeypatch):
    grafana = grafana_with(fake_http({"/api/datasources": (200, DATASOURCES)}))
    now = datetime.now(UTC)
    queries = loki_honouring(grafana, monkeypatch, [now - timedelta(minutes=5)])
    assert logged_lines(grafana, "podiumd", "nginx", "ptest-marker", now - timedelta(minutes=10)) == [STOPPED]
    assert queries[0]["query"] == '{namespace="podiumd", pod=~"nginx-.*"} |= `ptest-marker`'


def test_outside_leaves_the_stretches_no_disruption_covers():
    start, end = datetime(2026, 12, 2, 17, tzinfo=UTC), datetime(2026, 12, 2, 18, tzinfo=UTC)
    minute = timedelta(minutes=1)
    disruptions = [(start + 40 * minute, end + minute), (start - minute, start + 10 * minute)]
    assert outside(disruptions, start, end) == [(start + 10 * minute, start + 40 * minute)]
    assert outside([], start, end) == [(start, end)]
    assert outside([(start - 2 * minute, start - minute)], start, end) == [(start, end)]
    assert outside([(start, end)], start, end) == []
    assert outside([(end, start)], start, end) == [(start, end)]


STOPPED = "[error] connect() failed (111: Connection refused)"
HOUR = timedelta(hours=1)


def loki_honouring(grafana, monkeypatch, moments):
    """Grafana whose Loki returns a STOPPED line per moment within a query's range, unless the query excludes it."""
    queries = []

    def proxy(_kind, _path, params=None, *, post=False):
        assert post
        params = params or {}
        queries.append(params)
        now = datetime.now(UTC)
        start = int(params.get("start", loki_time(now - HOUR)))
        end = int(params.get("end", loki_time(now)))
        excluded = "!~ `connect`" in params["query"]
        values = [[loki_time(m), STOPPED] for m in moments if not excluded and start <= int(loki_time(m)) <= end]
        return {"data": {"result": [{"stream": {"namespace": "podiumd", "container": "nginx"}, "values": values}]}}

    monkeypatch.setattr(grafana, "proxy", proxy)
    return queries


KNOWN = [KnownError("connect", "a stopped app", while_disrupted=True), KnownError("fk_id", "[zac-60] ...")]


def test_errors_of_a_disruption_count_only_outside_it(fake_http, monkeypatch):
    grafana = grafana_with(fake_http({"/api/datasources": (200, DATASOURCES)}))
    now = datetime.now(UTC)
    inside, outside_window = now - timedelta(minutes=10), now - timedelta(minutes=50)
    queries = loki_honouring(grafana, monkeypatch, [inside, outside_window])
    disruptions = [(now - timedelta(minutes=30), now + timedelta(minutes=1))]
    assert unexpected_errors(grafana, ["podiumd"], KNOWN, "1h", disruptions) == [f"podiumd/nginx 1x: {STOPPED}"]
    timed = [query["query"] for query in queries if "|~ `(?:connect)`" in query["query"]]
    assert timed
    assert all("!~ `fk_id`" in query for query in timed)
    # An hour and the 30 minutes before the disruption, in 15-minute slices.
    assert len(queries) == 6


def test_errors_of_a_disruption_count_everywhere_without_disruptions(fake_http, monkeypatch):
    grafana = grafana_with(fake_http({"/api/datasources": (200, DATASOURCES)}))
    loki_honouring(grafana, monkeypatch, [datetime.now(UTC) - timedelta(minutes=10)])
    assert unexpected_errors(grafana, ["podiumd"], KNOWN, "1h", []) == [f"podiumd/nginx 1x: {STOPPED}"]


def test_errors_of_a_disruption_are_explained_without_ledger_answer(fake_http, monkeypatch):
    grafana = grafana_with(fake_http({"/api/datasources": (200, DATASOURCES)}))
    queries = loki_honouring(grafana, monkeypatch, [datetime.now(UTC) - timedelta(minutes=10)])
    assert unexpected_errors(grafana, ["podiumd"], KNOWN, "1h") == []
    assert len(queries) == 4


def test_loki_time_is_in_nanoseconds():
    assert loki_time(datetime(1970, 1, 1, 0, 0, 1, 500000, tzinfo=UTC)) == "1500000000"


PROVOKED = [KnownError("connect", "[ita-7] ...", while_provoked="ita")]


def test_provoked_errors_count_only_outside_their_tests(fake_http, monkeypatch):
    grafana = grafana_with(fake_http({"/api/datasources": (200, DATASOURCES)}))
    now = datetime.now(UTC)
    during, after = now - timedelta(minutes=50), now - timedelta(minutes=10)
    loki_honouring(grafana, monkeypatch, [during, after])
    windows = {"ita": [(now - timedelta(minutes=55), now - timedelta(minutes=45))]}
    assert unexpected_errors(grafana, ["podiumd"], PROVOKED, "1h", provoked=windows) == [f"podiumd/nginx 1x: {STOPPED}"]


def test_provoked_errors_count_everywhere_without_windows(fake_http, monkeypatch):
    grafana = grafana_with(fake_http({"/api/datasources": (200, DATASOURCES)}))
    loki_honouring(grafana, monkeypatch, [datetime.now(UTC) - timedelta(minutes=10)])
    assert unexpected_errors(grafana, ["podiumd"], PROVOKED, "1h") == [f"podiumd/nginx 1x: {STOPPED}"]


def test_environment_issue_error_applies_only_where_the_profile_lists_it():
    error = KnownError("x", "[externalspodiumd-12] ...", environment_issue="externalspodiumd-12")
    assert error.is_known_on(["podiumd-chart-70", "externalspodiumd-12"], {})
    assert not error.is_known_on(["podiumd-chart-70"], {})
    assert KnownError("x", "y").is_known_on([], {})


def test_fixed_error_applies_only_below_its_fixed_version():
    error = KnownError("x", "[open-zaak-1] ...", fixed_in=("openzaak", (1, 31, 0)))
    assert error.is_known_on([], {"openzaak": (1, 29, 3)})
    assert not error.is_known_on([], {"openzaak": (1, 31, 1)})
    assert error.is_known_on([], {})


def test_timing_names_the_windows():
    assert KnownError("x", "y").timing == ""
    assert KnownError("x", "y", while_disrupted=True).timing == "disrupted"
    assert KnownError("x", "y", while_provoked="omc").timing == "provoked:omc"
    assert KnownError("x", "y", while_disrupted=True, while_provoked="omc").timing == "disrupted+provoked:omc"


def test_an_error_of_both_timings_counts_only_outside_either_window(fake_http, monkeypatch):
    grafana = grafana_with(fake_http({"/api/datasources": (200, DATASOURCES)}))
    now = datetime.now(UTC)
    provoked, disrupted, after = now - timedelta(minutes=50), now - timedelta(minutes=30), now - timedelta(minutes=10)
    loki_honouring(grafana, monkeypatch, [provoked, disrupted, after])
    both = [KnownError("connect", "[ita-7] ...", while_disrupted=True, while_provoked="ita")]
    windows = {"ita": [(now - timedelta(minutes=55), now - timedelta(minutes=45))]}
    disruptions = [(now - timedelta(minutes=35), now - timedelta(minutes=25))]
    found = unexpected_errors(grafana, ["podiumd"], both, "1h", disruptions, provoked=windows)
    assert found == [f"podiumd/nginx 1x: {STOPPED}"]
