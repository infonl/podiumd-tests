"""Unit tests for the latest run per tier and whether it still counts."""

from datetime import UTC
from datetime import datetime
from datetime import timedelta

import pytest

from podiumd_tests import valid_results
from podiumd_tests.results import RunInfo

NOW = datetime(2026, 12, 15, 12, tzinfo=UTC)
RELEASES: list[dict[str, object]] = [
    {"namespace": "podiumd", "name": "podiumd", "revision": 98},
    {"namespace": "a", "name": "b", "revision": 1},
]
DEPLOYED = "a/b:1 podiumd/podiumd:98"


HOUR_AGO = NOW - timedelta(hours=1)


def run(tier="smoke", outcome="green", finished=HOUR_AGO):
    info = RunInfo("r1", "e", tier, "", finished.isoformat(), 0, [], "abc1234", outcome=outcome)
    info.helm["end"] = RELEASES
    return info


def test_the_deployment_is_the_sorted_releases():
    assert valid_results.deployment(RELEASES) == DEPLOYED


@pytest.mark.parametrize(
    ("recorded", "tier", "current", "reason"),
    [
        (run(), "smoke", DEPLOYED, ""),
        (run(tier="full", finished=NOW - timedelta(days=3)), "full", DEPLOYED, ""),
        (None, "smoke", DEPLOYED, "no smoke run recorded"),
        (run(), "perf", DEPLOYED, "tier perf always runs"),
        (run(outcome="orange"), "smoke", DEPLOYED, "is orange"),
        (run(finished=NOW - timedelta(hours=31)), "smoke", DEPLOYED, "older than 1 day, 6:00:00"),
        (run(), "smoke", "podiumd/podiumd:99", "ran on another deployment"),
    ],
)
def test_a_green_run_counts_within_its_period_on_the_same_deployment(configmap_kube, recorded, tier, current, reason):
    _fake, kube = configmap_kube
    if recorded is not None:
        valid_results.record(kube, recorded)
    found = valid_results.invalid_reason(kube, tier, current, NOW)
    if reason:
        assert reason in found
    else:
        assert not found


def test_each_tier_keeps_its_own_latest_run(configmap_kube):
    fake, kube = configmap_kube
    valid_results.record(kube, run())
    valid_results.record(kube, run(tier="full", outcome="red"))
    assert set(fake.data) == {"smoke", "full"}
    assert valid_results.invalid_reason(kube, "smoke", DEPLOYED, NOW) == ""
