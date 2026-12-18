"""Time windows of the tests that make a component log error lines on purpose (marker provokes_errors); a plugin.

The log check explains such a component's known error lines only inside these windows. They live in a ConfigMap of
the environment, so a later run from another machine, such as a pipeline agent, sees them too.
"""

from __future__ import annotations

import hashlib

from datetime import UTC
from datetime import datetime
from datetime import timedelta
from typing import TYPE_CHECKING
from typing import cast

import pytest

from podiumd_tests import cluster_records

if TYPE_CHECKING:
    from collections.abc import Generator
    from collections.abc import Iterable

    from podiumd_tests.environment import Environment
    from podiumd_tests.kube import Kube

NAME = "podiumd-tests-provoked"
# Pod clocks and the console's differ by seconds; OMC handles a notification after the test step that sent it.
MARGIN_BEFORE = timedelta(seconds=30)
MARGIN_AFTER = timedelta(minutes=2)
# Windows that started longer ago are dropped when a test starts.
KEEP = timedelta(days=1)

type Window = tuple[datetime, datetime]
type Windows = dict[str, list[Window]]


def entries(kube: Kube) -> list[cluster_records.Entry]:
    """Return the recorded windows of the environment: test, components, start and end (None while it runs)."""
    return list(cluster_records.read(kube, NAME).values())


def record(kube: Kube, test: str, components: list[str], start: datetime, end: datetime | None = None) -> None:
    """Write a test's window as one key of the ConfigMap; at its start, also drop the windows older than KEEP."""
    entry: cluster_records.Entry = {
        "test": test,
        "components": components,
        "start": start.isoformat(),
        "end": end and end.isoformat(),
    }
    data: dict[str, cluster_records.Entry | None] = {_key(test, start): entry}
    if end is None:
        stored = cluster_records.read(kube, NAME)
        data |= {key: None for key, old in stored.items() if _start(old) < start - KEEP}
    cluster_records.write(kube, NAME, data)


def _key(test: str, start: datetime) -> str:
    return hashlib.sha256(f"{test} {start.isoformat()}".encode()).hexdigest()[:20]


def _start(entry: cluster_records.Entry) -> datetime:
    return datetime.fromisoformat(str(entry["start"]))


def windows(recorded: Iterable[cluster_records.Entry], now: datetime) -> Windows:
    """Return per component the windows, with their margins; a test still running ends now."""
    found: Windows = {}
    for entry in recorded:
        end = entry.get("end")
        until = datetime.fromisoformat(str(end)) if end else now
        window = (_start(entry) - MARGIN_BEFORE, until + MARGIN_AFTER)
        for component in cast("list[str]", entry["components"]):
            found.setdefault(component, []).append(window)
    return found


@pytest.fixture(autouse=True, name="_provoked_window")
def fixture_provoked_window(request: pytest.FixtureRequest) -> Generator[None]:
    """Record the window of a test marked provokes_errors in its environment."""
    marker = cast("pytest.Item", request.node).get_closest_marker("provokes_errors")
    if marker is None:
        yield
        return
    env = cast("Environment", request.getfixturevalue("podiumd_env"))
    components = [str(arg) for arg in marker.args]
    yield from recording(env.kube, cast("pytest.Item", request.node).nodeid, components)


def recording(kube: Kube, test: str, components: list[str]) -> Generator[None]:
    """Record the test's start, yield, record its end."""
    start = datetime.now(UTC)
    record(kube, test, components, start)
    yield
    record(kube, test, components, start, datetime.now(UTC))
