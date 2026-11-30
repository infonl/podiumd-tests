"""Marker check_env(group, fix): a check of `podiumd-tests check-env`, who owns its finding, and the fix."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pytest


@dataclass(frozen=True)
class Group:
    """A group of check-env checks and who fixes their findings."""

    title: str
    owner: str


GROUPS = {
    "platform": Group("Platform", "hosting/platform"),
    "certificates": Group("Certificates and outbound links", "hosting/platform"),
    "wiring": Group("Wiring", "functioneel beheer / platform"),
    "configuration": Group("Configuration data", "functioneel beheer"),
    "prerequisites": Group("Test prerequisites", "podiumd-tests setup"),
}
# @pytest.mark.check_env(group, fix): the names of its junit properties.
PROPERTIES = ("check_env", "fix")


def marker_problems(item: pytest.Item) -> list[str]:
    """Why the test's check_env marker is malformed, or why check-env cannot run the test; empty when fine."""
    marker = item.get_closest_marker("check_env")
    if marker is None:
        return []
    args = marker.args
    problems: list[str] = []
    texts = all(isinstance(arg, str) and arg.strip() for arg in args)
    if len(args) != len(PROPERTIES) or not texts or args[0] not in GROUPS:
        problems.append(f"{item.nodeid}: check_env needs a group of {', '.join(GROUPS)} and a fix: {args!r}")
    # check-env runs on estates that were never bootstrapped.
    if "need_bootstrap" in getattr(item, "fixturenames", ()):
        problems.append(f"{item.nodeid}: check_env test needs bootstrap (fixture need_bootstrap)")
    return problems


def properties(item: pytest.Item) -> list[tuple[str, str]]:
    """Return the junit properties check_env and fix of a test with the marker."""
    marker = item.get_closest_marker("check_env")
    if marker is None:
        return []
    return [(name, str(value)) for name, value in zip(PROPERTIES, marker.args, strict=False)]
