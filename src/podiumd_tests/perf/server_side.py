"""Server-side request times of a load window: OTEL's http.server.duration of the Django apps in Prometheus.

Read through Grafana, as the other monitoring checks. The client-side times include the gateway, the front end and
the network on top.
"""

from __future__ import annotations

import math
import re
import time

from collections import defaultdict
from dataclasses import dataclass
from dataclasses import field
from typing import TYPE_CHECKING
from typing import cast

import requests

from podiumd_tests.grafana import Grafana
from podiumd_tests.grafana import GrafanaError
from podiumd_tests.grafana import connected_grafana
from podiumd_tests.json_data import entries
from podiumd_tests.json_data import section

if TYPE_CHECKING:
    from collections.abc import Mapping

    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject

BUCKETS = "http_server_duration_milliseconds_bucket"
# The OTEL SDK exports every 60 s by default: the window's last requests reach Prometheus up to this much later.
EXPORT_LAG_S = 60
# How far back a series' value before the window is looked up: a worker process exports only after it served
# requests, so an idle one leaves gaps longer than Prometheus' 5 min lookback.
BEFORE_S = 86400
# A Django route's named group, shown as {name}.
ROUTE_GROUP = re.compile(r"\(\?P<(\w+)>[^)]*\)")
MEDIAN = 0.5
P95 = 0.95
# The slowest targets shown, and the requests a target needs in the window to count.
TOP = 5
MIN_REQUESTS = 5

# A series: its labels but the name.
type Series = frozenset[tuple[str, str]]
# One histogram bucket of a request target: job, method, target and the bucket's upper bound.
type BucketKey = tuple[str, str, str, str]
# Cumulative requests per upper bound of one group.
type Buckets = dict[float, float]


@dataclass(frozen=True)
class ServerTimes:
    """One job's, or one request target's (method and path), requests and times in the window."""

    job: str
    target: str
    requests: float
    p50_ms: float | None
    p95_ms: float | None


@dataclass
class Measured:
    """The jobs' times, then the slowest targets; or why there are none."""

    rows: list[ServerTimes] = field(default_factory=list[ServerTimes])
    missing: str = ""


def _labels(result: JsonObject) -> Series:
    # last_over_time keeps __name__, max_over_time drops it.
    metric = section(result, "metric")
    return frozenset((key, str(value)) for key, value in metric.items() if key != "__name__")


def _series(grafana: Grafana, query: str, at: float) -> dict[Series, float]:
    """Return an instant query's value per series."""
    body = cast("JsonObject", grafana.proxy("prometheus", "/api/v1/query", {"query": query, "time": f"{at:.0f}"}))
    found: dict[Series, float] = {}
    for result in entries(section(body, "data").get("result")):
        sample = cast("list[object]", result.get("value") or [])
        if len(sample) > 1:
            found[_labels(result)] = float(str(sample[1]))
    return found


# The labels of a BucketKey, in its order.
BUCKET_LABELS = ("job", "http_method", "http_target", "le")


def _bucket_key(series: Series) -> BucketKey:
    labels = dict(series)
    return cast("BucketKey", tuple(labels.get(label, "") for label in BUCKET_LABELS))


def bucket_increases(grafana: Grafana, started: float, ended: float) -> dict[BucketKey, float]:
    """Return each bucket's requests from started to EXPORT_LAG_S after ended, summed over the worker processes.

    Every worker process exports its own cumulative series, whose first sample already counts its first minute;
    increase() would drop that. A series counts its highest value in the window minus its value before it (none: 0).
    """
    at = min(ended + EXPORT_LAG_S, time.time())
    window = max(math.ceil(at - started), 1)
    highest = _series(grafana, f"max_over_time({BUCKETS}[{window}s]) > 0", at)
    before = _series(grafana, f"last_over_time({BUCKETS}[{BEFORE_S}s])", started)
    totals: dict[BucketKey, float] = defaultdict(float)
    for series, value in highest.items():
        totals[_bucket_key(series)] += value - before.get(series, 0)
    return totals


def _between(lower: float, upper: float, fraction: float) -> float:
    return lower + (upper - lower) * fraction


def quantile(buckets: Mapping[float, float], share: float) -> float | None:
    """Return the share's quantile of cumulative bucket counts by upper bound, interpolated as histogram_quantile."""
    total = buckets.get(math.inf, 0)
    if total <= 0:
        return None
    rank = share * total
    lower, below = 0, 0
    for bound in sorted(buckets):
        count = buckets[bound]
        if count >= rank and math.isinf(bound):
            return lower
        if count >= rank:
            return _between(lower, bound, (rank - below) / (count - below or 1))
        lower, below = bound, count
    return lower


def _route(method: str, target: str) -> str:
    return ROUTE_GROUP.sub(r"{\1}", f"{method} {target}").removesuffix("$")


def times(increases: Mapping[BucketKey, float], *, per_target: bool) -> list[ServerTimes]:
    """Return requests, p50 and p95 per job, or per job, method and target."""
    groups: dict[tuple[str, str], Buckets] = defaultdict(lambda: defaultdict(float))
    for (job, method, target, bound), count in increases.items():
        groups[job, _route(method, target) if per_target else ""][float(bound)] += count
    rows = (
        ServerTimes(job, route, buckets.get(math.inf, 0), quantile(buckets, MEDIAN), quantile(buckets, P95))
        for (job, route), buckets in sorted(groups.items())
    )
    return [row for row in rows if row.requests > 0]


def _slowest(increases: Mapping[BucketKey, float]) -> list[ServerTimes]:
    targets = [row for row in times(increases, per_target=True) if row.requests >= MIN_REQUESTS]
    return sorted(targets, key=lambda row: -(row.p95_ms or 0))[:TOP]


def measure(env: Environment, urls: Mapping[str, str], started: float, ended: float) -> Measured:
    """Return the jobs' times and the TOP slowest targets by p95 in the window; or why not."""
    if "grafana" not in urls:
        return Measured(missing="server-side times: the profile has no Grafana URL")
    grafana = connected_grafana(env.session(), urls["grafana"], env.credentials)
    if grafana is None:
        return Measured(missing="server-side times: Grafana needs a login the profile does not provide")
    try:
        increases = bucket_increases(grafana, started, ended)
    except (GrafanaError, requests.RequestException) as exc:
        return Measured(missing=f"server-side times: {exc}")
    return Measured([*times(increases, per_target=False), *_slowest(increases)])
