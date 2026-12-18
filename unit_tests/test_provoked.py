"""Unit tests for the windows of tests that provoke error lines."""

from datetime import UTC
from datetime import datetime
from datetime import timedelta

from podiumd_tests import provoked

NOW = datetime(2026, 12, 3, 12, tzinfo=UTC)
MINUTE = timedelta(minutes=1)


def test_windows_have_margins_and_a_running_test_ends_now(configmap_kube):
    _fake, kube = configmap_kube
    provoked.record(kube, "t1", ["ita"], NOW - 30 * MINUTE)
    provoked.record(kube, "t1", ["ita"], NOW - 30 * MINUTE, NOW - 25 * MINUTE)
    provoked.record(kube, "t2", ["ita", "pabc"], NOW - 5 * MINUTE)
    found = provoked.windows(provoked.entries(kube), NOW)
    assert sorted(found["ita"]) == [
        (NOW - 30 * MINUTE - provoked.MARGIN_BEFORE, NOW - 25 * MINUTE + provoked.MARGIN_AFTER),
        (NOW - 5 * MINUTE - provoked.MARGIN_BEFORE, NOW + provoked.MARGIN_AFTER),
    ]
    assert found["pabc"] == [(NOW - 5 * MINUTE - provoked.MARGIN_BEFORE, NOW + provoked.MARGIN_AFTER)]


def test_no_configmap_no_windows(configmap_kube):
    _fake, kube = configmap_kube
    assert provoked.windows(provoked.entries(kube), NOW) == {}


def test_the_configmap_is_created_once_and_old_windows_go_at_a_start(configmap_kube):
    fake, kube = configmap_kube
    provoked.record(kube, "old", ["ita"], NOW - 2 * provoked.KEEP)
    provoked.record(kube, "new", ["ita"], NOW - MINUTE)
    assert fake.applied == 1
    assert [entry["test"] for entry in provoked.entries(kube)] == ["new"]


def test_recording_writes_the_start_and_then_the_end(configmap_kube):
    _fake, kube = configmap_kube
    for _ in provoked.recording(kube, "tests/x.py::test_y", ["ita"]):
        assert [entry["end"] for entry in provoked.entries(kube)] == [None]
    assert [entry["end"] is not None for entry in provoked.entries(kube)] == [True]
