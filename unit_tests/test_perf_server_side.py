"""Unit tests for the server-side times of a load window."""

import math

from typing import TYPE_CHECKING
from typing import cast
from typing import final

import pytest

from podiumd_tests.config import REPO_ROOT
from podiumd_tests.perf import server_side
from podiumd_tests.perf.availability import Watch
from podiumd_tests.perf.availability import availability_limits
from podiumd_tests.perf.availability_report import report
from podiumd_tests.perf.server_side import ServerTimes

if TYPE_CHECKING:
    from podiumd_tests.grafana import Grafana

POST = {"job": "openzaak", "http_method": "POST", "http_target": r"zaken/api/v(?P<version>\d+)/zaakinformatieobjecten$"}


def _bucket(instance, le, value, *, named=False):
    metric = {**POST, "instance": instance, "le": le}
    return {"metric": {"__name__": server_side.BUCKETS, **metric} if named else metric, "value": [1, str(value)]}


@final
class FakeGrafana:
    """Answers max_over_time with highest and last_over_time with before; records the queries."""

    def __init__(self, highest, before):
        self.answers = {"max_over_time": highest, "last_over_time": before}
        self.queries = []

    def proxy(self, kind, path, params):
        assert (kind, path) == ("prometheus", "/api/v1/query")
        self.queries.append(params)
        return {"status": "success", "data": {"result": self.answers[params["query"].split("(")[0]]}}


def test_a_new_worker_counts_from_zero_and_an_old_one_from_its_value_before_the_window():
    highest = [
        _bucket("new", "500", 30),
        _bucket("new", "+Inf", 39),
        _bucket("old", "500", 20),
        _bucket("old", "+Inf", 60),
    ]
    before = [_bucket("old", "500", 10, named=True), _bucket("old", "+Inf", 40, named=True)]
    grafana = FakeGrafana(highest, before)
    increases = server_side.bucket_increases(cast("Grafana", grafana), 1000.0, 1100.0)
    target = (POST["job"], POST["http_method"], POST["http_target"])
    assert increases == {(*target, "500"): 40, (*target, "+Inf"): 59}
    assert grafana.queries[0]["query"].startswith(f"max_over_time({server_side.BUCKETS}[160s])")
    assert grafana.queries[1]["time"] == "1000"


@pytest.mark.parametrize(("share", "expected"), [(0.25, 250), (0.5, 500), (0.7, 900), (0.95, 1000)])
def test_quantiles_interpolate_within_the_bucket(share, expected):
    buckets = dict(zip((500.0, 1000.0, math.inf), (10, 15, 20), strict=True))
    assert server_side.quantile(buckets, share) == pytest.approx(expected)


def test_times_per_job_and_per_target_with_readable_routes():
    target = (POST["job"], POST["http_method"], POST["http_target"])
    increases = {(*target, "1000"): 9, (*target, "+Inf"): 10}
    assert server_side.times(increases, per_target=False)[0] == ServerTimes("openzaak", "", 10, 500 * 10 / 9, 1000)
    route = server_side.times(increases, per_target=True)[0].target
    assert route == "POST zaken/api/v{version}/zaakinformatieobjecten"


def test_the_report_shows_jobs_and_the_slowest_targets():
    watch = Watch(frozenset(), availability_limits(REPO_ROOT / "perf.yaml"), started=0, ended=60)
    watch.server = [
        ServerTimes("openzaak", "", 9878, 154, 757),
        ServerTimes("openzaak", "POST zaken/api/v{version}/zaakinformatieobjecten", 399, None, 1975),
    ]
    text = report(watch, "")
    assert "| openzaak | 9878 | 154 | 757 |" in text
    assert "| openzaak POST zaken/api/v{version}/zaakinformatieobjecten | 399 | 1975 |" in text


def test_no_grafana_url_is_a_note(env_factory):
    missing = "server-side times: the profile has no Grafana URL"
    assert server_side.measure(env_factory(), {}, 0, 60) == server_side.Measured(missing=missing)
