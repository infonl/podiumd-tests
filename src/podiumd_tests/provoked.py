"""Time windows of the tests that make a component log error lines on purpose (marker provokes_errors); a plugin.

The log check explains such a component's known error lines only inside these windows. They live in a ConfigMap of
the environment, so a later run from another machine, such as a pipeline agent, sees them too.
"""

from __future__ import annotations

import hashlib
import json

from datetime import UTC
from datetime import datetime
from datetime import timedelta
from typing import TYPE_CHECKING
from typing import cast

import pytest

from podiumd_tests.credential_store import MANAGED_BY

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
type Entry = dict[str, object]


def _stored(kube: Kube) -> dict[str, Entry]:
    found = kube.get_optional("configmap", NAME) or {}
    data = cast("dict[str, str]", found.get("data") or {})
    return {key: cast("Entry", json.loads(value)) for key, value in data.items()}


def entries(kube: Kube) -> list[Entry]:
    """Return the recorded windows of the environment: test, components, start and end (None while it runs)."""
    return list(_stored(kube).values())


def record(kube: Kube, test: str, components: list[str], start: datetime, end: datetime | None = None) -> None:
    """Write a test's window as one key of the ConfigMap; at its start, also drop the windows older than KEEP.

    A merge patch of one key, so xdist workers that record at the same time never overwrite each other.
    """
    stored = _stored(kube)
    if not stored and kube.get_optional("configmap", NAME) is None:
        metadata = {"name": NAME, "namespace": kube.namespace, "labels": MANAGED_BY}
        kube.apply({"apiVersion": "v1", "kind": "ConfigMap", "metadata": metadata})
    entry = {"test": test, "components": components, "start": start.isoformat(), "end": end and end.isoformat()}
    data: dict[str, str | None] = {_key(test, start): json.dumps(entry)}
    if end is None:
        data |= {key: None for key, old in stored.items() if _start(old) < start - KEEP}
    kube.run("patch", "configmap", NAME, "--type", "merge", "--patch", json.dumps({"data": data}))


def _key(test: str, start: datetime) -> str:
    return hashlib.sha256(f"{test} {start.isoformat()}".encode()).hexdigest()[:20]


def _start(entry: Entry) -> datetime:
    return datetime.fromisoformat(str(entry["start"]))


def windows(recorded: Iterable[Entry], now: datetime) -> Windows:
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
