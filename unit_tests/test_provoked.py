"""Unit tests for the windows of tests that provoke error lines."""

from datetime import UTC
from datetime import datetime
from datetime import timedelta
from typing import cast

import pytest

from podiumd_tests import provoked

NOW = datetime(2026, 12, 3, 12, tzinfo=UTC)
MINUTE = timedelta(minutes=1)


def test_windows_have_margins_and_a_running_test_ends_now(tmp_path):
    path = tmp_path / "e.jsonl"
    provoked.record(path, "t1", ["ita"], NOW - 30 * MINUTE)
    provoked.record(path, "t1", ["ita"], NOW - 25 * MINUTE, end=True)
    provoked.record(path, "t2", ["ita", "pabc"], NOW - 5 * MINUTE)
    found = provoked.windows(path, NOW)
    assert found["ita"] == [
        (NOW - 30 * MINUTE - provoked.MARGIN_BEFORE, NOW - 25 * MINUTE + provoked.MARGIN_AFTER),
        (NOW - 5 * MINUTE - provoked.MARGIN_BEFORE, NOW + provoked.MARGIN_AFTER),
    ]
    assert list(found["pabc"]) == [found["ita"][1]]


def test_no_file_no_windows(tmp_path):
    assert provoked.windows(tmp_path / "none.jsonl", NOW) == {}


def test_prune_keeps_the_last_day(tmp_path):
    path = tmp_path / "e.jsonl"
    provoked.record(path, "old", ["ita"], NOW - 2 * provoked.KEEP)
    provoked.record(path, "new", ["ita"], NOW - MINUTE)
    provoked.prune(path, NOW)
    assert [window[0] for window in provoked.windows(path, NOW)["ita"]] == [NOW - MINUTE - provoked.MARGIN_BEFORE]


def test_windows_file_is_per_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    assert provoked.windows_file("kees00") == tmp_path / "podiumd-tests" / "provoked" / "kees00.jsonl"


class _Item:
    nodeid: str = "tests/x.py::test_y"

    def __init__(self, marker: object) -> None:
        self.marker: object = marker

    def get_closest_marker(self, name):
        return self.marker if name == "provokes_errors" else None


def _item(marker: object) -> pytest.Item:
    return cast("pytest.Item", _Item(marker))


class _Config:
    def __init__(self, env: str, *, worker: bool = False) -> None:
        self.env: str = env
        if worker:
            self.workerinput: dict[str, object] = {}

    def getoption(self, name, default=None):
        return self.env if name == "--podiumd-env" else default


def test_recording_writes_the_start_and_end_of_a_marked_test(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    for _ in provoked.recording(_item(pytest.mark.provokes_errors("ita").mark), "e"):
        assert "ita" in provoked.windows(provoked.windows_file("e"), NOW)
    assert len(provoked.windows_file("e").read_text(encoding="utf-8").splitlines()) == 2
    list(provoked.recording(_item(None), "e"))
    list(provoked.recording(_item(pytest.mark.provokes_errors("ita").mark), None))
    assert len(provoked.windows_file("e").read_text(encoding="utf-8").splitlines()) == 2


def test_only_the_controller_prunes(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    path = provoked.windows_file("e")
    provoked.record(path, "old", ["ita"], datetime.now(UTC) - 2 * provoked.KEEP)
    provoked.pytest_configure(cast("pytest.Config", _Config("e", worker=True)))
    assert path.read_text(encoding="utf-8")
    provoked.pytest_configure(cast("pytest.Config", _Config("e")))
    assert not path.read_text(encoding="utf-8")
