"""Unit tests for the windows of tests that provoke error lines."""

import json

from datetime import UTC
from datetime import datetime
from datetime import timedelta
from typing import cast

from podiumd_tests import provoked
from podiumd_tests.kube import Kube

NOW = datetime(2026, 12, 3, 12, tzinfo=UTC)
MINUTE = timedelta(minutes=1)


class _ConfigMapKube:
    """Keeps one ConfigMap's data and applies merge patches like the API server."""

    namespace: str = "podiumd"

    def __init__(self) -> None:
        self.data: dict[str, str] | None = None
        self.applied: int = 0

    def get_optional(self, _kind, _name):
        return None if self.data is None else {"data": dict(self.data)}

    def apply(self, _manifest):
        self.applied += 1
        self.data = self.data or {}

    def run(self, *args):
        assert args[:5] == ("patch", "configmap", provoked.NAME, "--type", "merge")
        assert self.data is not None
        for key, value in json.loads(args[-1])["data"].items():
            if value is None:
                self.data.pop(key, None)
            else:
                self.data[key] = value


def _kube() -> tuple[_ConfigMapKube, Kube]:
    fake = _ConfigMapKube()
    return fake, cast("Kube", fake)


def test_windows_have_margins_and_a_running_test_ends_now():
    _fake, kube = _kube()
    provoked.record(kube, "t1", ["ita"], NOW - 30 * MINUTE)
    provoked.record(kube, "t1", ["ita"], NOW - 30 * MINUTE, NOW - 25 * MINUTE)
    provoked.record(kube, "t2", ["ita", "pabc"], NOW - 5 * MINUTE)
    found = provoked.windows(provoked.entries(kube), NOW)
    assert sorted(found["ita"]) == [
        (NOW - 30 * MINUTE - provoked.MARGIN_BEFORE, NOW - 25 * MINUTE + provoked.MARGIN_AFTER),
        (NOW - 5 * MINUTE - provoked.MARGIN_BEFORE, NOW + provoked.MARGIN_AFTER),
    ]
    assert found["pabc"] == [(NOW - 5 * MINUTE - provoked.MARGIN_BEFORE, NOW + provoked.MARGIN_AFTER)]


def test_no_configmap_no_windows():
    _fake, kube = _kube()
    assert provoked.windows(provoked.entries(kube), NOW) == {}


def test_the_configmap_is_created_once_and_old_windows_go_at_a_start():
    fake, kube = _kube()
    provoked.record(kube, "old", ["ita"], NOW - 2 * provoked.KEEP)
    provoked.record(kube, "new", ["ita"], NOW - MINUTE)
    assert fake.applied == 1
    assert [entry["test"] for entry in provoked.entries(kube)] == ["new"]


def test_recording_writes_the_start_and_then_the_end():
    _fake, kube = _kube()
    for _ in provoked.recording(kube, "tests/x.py::test_y", ["ita"]):
        assert [entry["end"] for entry in provoked.entries(kube)] == [None]
    assert [entry["end"] is not None for entry in provoked.entries(kube)] == [True]
