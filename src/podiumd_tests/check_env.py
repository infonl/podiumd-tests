"""`podiumd-tests check-env`: marker check_env(group, fix) of its checks, and their findings per owner."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from podiumd_tests.auth.keycloak import TokenError
from podiumd_tests.credentials import SecretError
from podiumd_tests.results import by_message

if TYPE_CHECKING:
    import pytest

    from podiumd_tests.doctor import Check
    from podiumd_tests.results import Details
    from podiumd_tests.results import Entry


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
PREREQUISITES = "prerequisites"
# Doctor checks that are no test prerequisite: a check_env test reports them (workloads, cilium), or check-env
# takes no lock.
NOT_PREREQUISITES = ("workloads ", "cilium", "lock")
# Doctor checks of podiumd-tests' own bootstrap: an estate with wiring off (profile bootstrap.wiring) is not
# bootstrapped by design.
BOOTSTRAP = "bootstrap "
# @pytest.mark.check_env(group, fix, blocks=True): the names of its junit properties; blocks only when set.
PROPERTIES = ("check_env", "fix")
BLOCKS = "blocks"
# junit messages of a test that could not log in or read a secret: the check did not run, so the marker's fix
# does not apply.
NOT_RUN = tuple(f"{error.__module__}.{error.__qualname__}: " for error in (TokenError, SecretError))


def marker_problems(item: pytest.Item) -> list[str]:
    """Why the test's check_env marker is malformed, or why check-env cannot run the test; empty when fine."""
    marker = item.get_closest_marker("check_env")
    if marker is None:
        return []
    args = marker.args
    problems: list[str] = []
    texts = all(isinstance(arg, str) and arg.strip() for arg in args)
    is_wellformed = len(args) == len(PROPERTIES) and texts and args[0] in GROUPS
    if not is_wellformed or set(marker.kwargs) - {BLOCKS}:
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
    blocks = [(BLOCKS, "true")] if marker.kwargs.get(BLOCKS) else []
    named = zip(PROPERTIES, map(str, marker.args), strict=False)
    return [*named, *blocks]


@dataclass(frozen=True)
class Finding:
    """A check that is not ok."""

    group: str
    check: str
    fact: str
    fix: str
    # The environment cannot carry the tiers after check-env.
    blocks: bool = False


def _check_name(test_id: str) -> str:
    """Return module::test of a junit test id (tests.smoke.test_cluster::test_pods_healthy)."""
    module, _, test = test_id.partition("::")
    return f"{module.rpartition('.')[2]}::{test}"


def findings(checks: list[Check], details: Details, *, wiring: bool) -> list[Finding]:
    """Return the doctor checks that warn or fail as test prerequisites, then the failed and errored tests.

    A test without the marker (an error at collection), or one that could not log in or read a secret, counts as a
    test prerequisite. A failed doctor check, a test without the marker and a test whose marker sets blocks give a
    finding that blocks.
    """
    ignored = NOT_PREREQUISITES if wiring else (*NOT_PREREQUISITES, BOOTSTRAP)
    found = [
        Finding(PREREQUISITES, check.name, check.detail, check.hint, blocks=check.status == "fail")
        for check in checks
        if check.status in {"warn", "fail"} and not check.name.startswith(ignored)
    ]
    found += [_test_finding(entry) for entry in details.failures]
    return found


def _test_finding(entry: Entry) -> Finding:
    check = _check_name(entry.test_id)
    if entry.message.startswith(NOT_RUN):
        return Finding(PREREQUISITES, check, entry.message, "", blocks=entry.blocks)
    fact = entry.message.removeprefix("AssertionError: ")
    return Finding(entry.group or PREREQUISITES, check, fact, entry.fix, blocks=entry.blocks or not entry.group)


def report(env: str, found: list[Finding], details: Details) -> str:
    """Markdown of the findings per owner, then the known defects and the reasons of skipped checks."""
    lines = [f"# check-env {env}", "", f"Findings: {len(found)}."]
    for owner in dict.fromkeys(group.owner for group in GROUPS.values()):
        owned = [finding for finding in found if GROUPS[finding.group].owner == owner]
        lines += ["", f"## {owner}", ""]
        lines += [_line(finding) for finding in owned] or ["No findings."]
    for title, entries in (("Known defects (no finding)", details.xfailed), ("Skipped", details.skipped)):
        if entries:
            lines += ["", f"## {title}", "", *by_message(entries, named=False)]
    return "\n".join([*lines, ""])


def _line(finding: Finding) -> str:
    fix = f"; fix: {finding.fix}" if finding.fix else ""
    blocks = "; blocks the next tiers" if finding.blocks else ""
    return f"- {GROUPS[finding.group].title}, `{finding.check}`: {finding.fact}{fix}{blocks}"
