"""Time windows of the tests that make a component log error lines on purpose (marker provokes_errors); a plugin.

The log check explains such a component's known error lines only inside these windows. Each console keeps the
windows of its own runs per environment, so a run's log check also sees those of its earlier runs.
"""

from __future__ import annotations

import json
import os

from datetime import UTC
from datetime import datetime
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING
from typing import cast

import pytest

if TYPE_CHECKING:
    from collections.abc import Generator

# Pod clocks and the console's differ by seconds; OMC handles a notification after the test step that sent it.
MARGIN_BEFORE = timedelta(seconds=30)
MARGIN_AFTER = timedelta(minutes=2)
# Windows older than this are dropped when the file is written.
KEEP = timedelta(days=1)

type Window = tuple[datetime, datetime]
type Windows = dict[str, list[Window]]


def windows_file(env_name: str) -> Path:
    """Return the console's windows file of an environment."""
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return cache / "podiumd-tests" / "provoked" / f"{env_name}.jsonl"


def record(path: Path, test: str, components: list[str], moment: datetime, *, end: bool = False) -> None:
    """Append the start (or end) of a test that provokes error lines of the components."""
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = {"test": test, "components": components, ("end" if end else "start"): moment.isoformat()}
    # One short line per append: workers of a run append to the same file.
    with path.open("a", encoding="utf-8") as handle:
        handle.write(f"{json.dumps(entry)}\n")


type _Start = tuple[list[str], datetime]


def windows(path: Path, now: datetime) -> Windows:
    """Return per component the windows of the file, with their margins; a test still running ends now."""
    starts: dict[str, _Start] = {}
    found: Windows = {}
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    for entry in map(json.loads, lines):
        if "start" in entry:
            starts[entry["test"]] = (entry["components"], datetime.fromisoformat(entry["start"]))
            continue
        components, start = starts.pop(entry["test"], (entry["components"], None))
        if start is not None:
            _add(found, components, start, datetime.fromisoformat(entry["end"]))
    for components, start in starts.values():
        _add(found, components, start, now)
    return found


def _add(found: Windows, components: list[str], start: datetime, end: datetime) -> None:
    for component in components:
        found.setdefault(component, []).append((start - MARGIN_BEFORE, end + MARGIN_AFTER))


def prune(path: Path, now: datetime) -> None:
    """Drop the entries older than KEEP."""
    if not path.exists():
        return
    lines = path.read_text(encoding="utf-8").splitlines()
    kept = [line for line in lines if _moment(json.loads(line)) > now - KEEP]
    path.write_text("".join(f"{line}\n" for line in kept), encoding="utf-8")


def _moment(entry: dict[str, str]) -> datetime:
    return datetime.fromisoformat(
        entry.get("end") or entry.get("start") or datetime.min.replace(tzinfo=UTC).isoformat()
    )


@pytest.fixture(autouse=True, name="_provoked_window")
def fixture_provoked_window(request: pytest.FixtureRequest) -> Generator[None]:
    """Record the start and end of a test marked provokes_errors, in its environment's windows file."""
    yield from recording(cast("pytest.Item", request.node), request.config.getoption("--podiumd-env"))


def recording(item: pytest.Item, env_name: object) -> Generator[None]:
    """Record the item's start, yield, record its end; nothing for an unmarked item or without an environment."""
    marker = item.get_closest_marker("provokes_errors")
    if marker is None or not env_name:
        yield
        return
    path, components = windows_file(str(env_name)), [str(arg) for arg in marker.args]
    record(path, item.nodeid, components, datetime.now(UTC))
    yield
    record(path, item.nodeid, components, datetime.now(UTC), end=True)


def pytest_configure(config: pytest.Config) -> None:
    """Prune the windows file of the run's environment (--podiumd-env); the xdist controller, not the workers."""
    name = config.getoption("--podiumd-env", None)
    if name and not hasattr(config, "workerinput"):
        prune(windows_file(str(name)), datetime.now(UTC))
