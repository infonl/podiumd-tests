"""Run results under results/<YYYY-MM>/<timestamp>_<env>_<tier>_<runid>/.

All writing goes through a ResultsSink, so another storage needs no caller changes.
"""

from __future__ import annotations

import ipaddress
import json
import os
import platform
import re
import secrets
import socket

from contextlib import suppress
from dataclasses import asdict
from dataclasses import dataclass
from dataclasses import field
from datetime import UTC
from datetime import datetime
from itertools import chain
from typing import TYPE_CHECKING
from typing import Protocol

# Parses only the junit.xml written by our own pytest run.
from xml.etree import ElementTree as ET  # nosec B405

import requests

from podiumd_tests import ci
from podiumd_tests.process import ProcessError
from podiumd_tests.process import run_checked
from podiumd_tests.process import run_process
from podiumd_tests.responses import url_host

if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Mapping
    from pathlib import Path

    from podiumd_tests.credentials import Redactor

type IpLookup = Callable[[], str]
# Answers a GET with the caller's public IP address as plain text.
PUBLIC_IP_URL = "https://api.ipify.org"
PUBLIC_IP_TIMEOUT = 5
RUNNER_NAMES = {"github": "RUNNER_NAME", "azure": "AGENT_NAME"}


class ResultsSink(Protocol):
    """Where run results are written."""

    def write_text(self, relative_path: str, content: str) -> None:
        """Write one text file at a path relative to the sink root."""
        ...

    def location(self, relative_path: str) -> str:
        """Human-readable location of a relative path (a file path for LocalDirSink)."""
        ...


class LocalDirSink:
    """Results in a local directory, by default results/ in the repository."""

    def __init__(self, root: Path) -> None:
        self.root: Path = root

    def write_text(self, relative_path: str, content: str) -> None:
        """Write one text file at a path relative to the sink root."""
        target = self.root / relative_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    def location(self, relative_path: str) -> str:
        """Path of a file in the results directory."""
        return str(self.root / relative_path)


# A run id: its UTC start minute (yymmddHHMM) and four random hex characters. The start
# time in every tag lets sweep judge a leftover's age without a timestamp on the object.
RUN_ID = re.compile(r"(\d{10})([0-9a-f]{4})")
TAG_PREFIX = "ptest-"
# Outcome of a run: passed, passed with findings or known defects, failed.
GREEN, ORANGE, RED = "green", "orange", "red"
# junit: the type of a skipped element of a known defect that showed, and the start of its message (annotate_junit).
XFAIL = "pytest.xfail"
KNOWN_DEFECT = "known defect: "
type HelmReleases = list[dict[str, object]]
# Any run tag in a text; legacy run ids were six hex characters. ptest-bootstrap-* is no run tag.
RUN_TAG = re.compile(rf"\b{TAG_PREFIX}(\d{{10}}[0-9a-f]{{4}}|[0-9a-f]{{6}})(?![0-9a-z])")


def new_run_id(now: datetime | None = None) -> str:
    """Return a run id for a run that starts now."""
    started = (now or datetime.now(UTC)).astimezone(UTC)
    return f"{started:%y%m%d%H%M}{secrets.token_hex(2)}"


def run_started(run_id: str) -> datetime | None:
    """Return the start minute a run id carries; None for a legacy id or one whose digits are no date."""
    found = RUN_ID.fullmatch(run_id)
    try:
        return datetime.strptime(found.group(1), "%y%m%d%H%M").replace(tzinfo=UTC) if found else None
    except ValueError:
        return None


def run_tag(run_id: str) -> str:
    """Tag carried by every resource a run creates; sweep finds leftovers by it."""
    return f"{TAG_PREFIX}{run_id}"


def run_dir(started: datetime, env: str, tier: str, run_id: str) -> str:
    """Relative run directory; `_` separates fields because env names contain `-`."""
    utc = started.astimezone(UTC)
    return f"{utc:%Y-%m}/{utc:%Y%m%d-%H%M%S}_{env}_{tier}_{run_id}"


@dataclass
class Counts:
    """Test outcome counts of one run."""

    passed: int = 0
    failed: int = 0
    errors: int = 0
    skipped: int = 0
    xfailed: int = 0
    xpassed: int = 0
    total: int = 0


@dataclass
class Entry:
    """One test with the first line of its message or reason."""

    test_id: str
    message: str
    # The test's sources, "origin: reason" (marker source).
    sources: list[str] = field(default_factory=list[str])
    # The test as a Gherkin scenario (marker scenario); "" without one.
    scenario: str = ""
    # The check-env group and the fix of the finding (marker check_env); "" without one.
    group: str = ""
    fix: str = ""
    # A finding of this check-env check stops the tiers after check-env (marker check_env, blocks=True).
    blocks: bool = False


@dataclass
class Details:
    """The tests of one run that did not simply pass, per outcome."""

    failures: list[Entry] = field(default_factory=list[Entry])
    xfailed: list[Entry] = field(default_factory=list[Entry])
    xpassed: list[Entry] = field(default_factory=list[Entry])
    skipped: list[Entry] = field(default_factory=list[Entry])
    # Pods and nodes that came, went or restarted during the run (workloads.disruptions).
    disruptions: list[str] = field(default_factory=list[str])
    # (test id, Markdown) of each junit property "report", which a test records with fixture report_property.
    reports: list[tuple[str, str]] = field(default_factory=list[tuple[str, str]])
    # (test id, result, first line of its message or reason) of every test, in the order they ran.
    tests: list[tuple[str, str, str]] = field(default_factory=list[tuple[str, str, str]])


@dataclass
class RunInfo:  # pylint: disable=too-many-instance-attributes  # mirrors run.json
    """Contents of run.json."""

    run_id: str
    env: str
    tier: str
    started: str
    finished: str
    exit_code: int
    selection: list[str]
    suite_commit: str
    # runner_details, e.g. {"name": "azure test-agent1", "os": "Linux", "public_ip": "203.0.113.7"}.
    runner: dict[str, str] = field(default_factory=dict[str, str])
    chart_version: str | None = None
    # What the deployer recorded, e.g. {"monitoring-logging": "checkout ..."}.
    build: dict[str, str] = field(default_factory=dict[str, str])
    capabilities: list[str] = field(default_factory=list[str])
    # Component versions read from the cluster, e.g. {"ita": "3.3.4"}.
    versions: dict[str, str] = field(default_factory=dict[str, str])
    counts: Counts = field(default_factory=Counts)
    # GREEN, ORANGE or RED (outcome).
    outcome: str = ""
    # Why the outcome is RED although the tests passed; "" otherwise.
    reason: str = ""
    # workloads.helm_releases at the "start" and the "end" of the run.
    helm: dict[str, HelmReleases] = field(default_factory=dict[str, HelmReleases])
    helm_changed_during_run: bool = False


def outcome(*, is_failed: bool, has_findings: bool) -> str:
    """Return RED for a failed run, ORANGE for a passed one with findings or known defects, else GREEN."""
    if is_failed:
        return RED
    return ORANGE if has_findings else GREEN


def suite_commit(repo: Path) -> str:
    """Short git commit of this repository, or 'unknown'."""
    try:
        return (
            run_checked(run_process, ["git", "-C", str(repo), "rev-parse", "--short", "HEAD"], 10).strip() or "unknown"
        )
    except ProcessError:
        return "unknown"


def runner_details(
    url: str, environ: Mapping[str, str] | None = None, public_ip: IpLookup | None = None
) -> dict[str, str]:
    """Describe where the run executes: name, os, python, and its source addresses local_ip and public_ip.

    local_ip is the address on the route to the URL's host; public_ip is what PUBLIC_IP_URL sees. The
    environment sees the public one, or the VPN's own address when the local one is the VPN's. An address that
    cannot be found is left out.
    """
    environ = os.environ if environ is None else environ
    kind = ci.runner(environ) or "local"
    name = environ.get(RUNNER_NAMES.get(kind, ""), "") or socket.gethostname()
    found = {"name": f"{kind} {name}", "os": platform.system(), "python": platform.python_version()}
    with suppress(OSError), socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
        route.connect((url_host(url), 443))  # UDP: picks the route, sends nothing
        found["local_ip"] = str(route.getsockname()[0])
    with suppress(requests.RequestException, ValueError):
        answer = (public_ip or _public_ip)()
        found["public_ip"] = str(ipaddress.ip_address(answer.strip()))
    return found


def _public_ip() -> str:
    return requests.get(PUBLIC_IP_URL, timeout=PUBLIC_IP_TIMEOUT).text


def _first_line(text: str | None) -> str:
    return (text or "").partition("\n")[0][:300]


def annotate_junit(xml_text: str) -> str:
    """Return the junit.xml as a test viewer needs it, which shows no properties and one kind of skip.

    The message of a known defect starts with KNOWN_DEFECT. Each testcase's system-out names why it did not run
    or what its known defect is, then its scenario, sources and check-env fix.
    """
    root = ET.fromstring(xml_text)  # nosec B314  # noqa: S314
    for case in root.iter("testcase"):
        skipped = case.find("skipped")
        if skipped is not None and skipped.get("type") == XFAIL and not _is_known_defect(skipped):
            skipped.set("message", f"{KNOWN_DEFECT}{skipped.get('message') or ''}")
        lines = _viewer_lines(case, skipped)
        if lines:
            ET.SubElement(case, "system-out").text = "\n".join(lines)
    return ET.tostring(root, encoding="unicode", xml_declaration=True)


# Beside junit.xml: only the tests that ran, for a viewer that counts a skipped test against the pass percentage.
EXECUTED_JUNIT = "junit-executed.xml"


def executed_junit(xml_text: str) -> str:
    """Return the junit.xml without its skipped testcases (skips and known defects that showed)."""
    root = ET.fromstring(xml_text)  # nosec B314  # noqa: S314
    for suite in root.iter("testsuite"):
        skipped = [case for case in suite.findall("testcase") if case.find("skipped") is not None]
        for case in skipped:
            suite.remove(case)
        suite.set("tests", str(len(suite.findall("testcase"))))
        suite.set("skipped", "0")
    return ET.tostring(root, encoding="unicode", xml_declaration=True)


def write_viewer_junit(path: Path) -> None:
    """Rewrite the junit.xml with annotate_junit and write EXECUTED_JUNIT beside it."""
    annotated = annotate_junit(path.read_text(encoding="utf-8"))
    path.write_text(annotated, encoding="utf-8")
    (path.parent / EXECUTED_JUNIT).write_text(executed_junit(annotated), encoding="utf-8")


def _is_known_defect(skipped: ET.Element) -> bool:
    return (skipped.get("message") or "").startswith(KNOWN_DEFECT)


def _properties(case: ET.Element) -> list[tuple[str | None, str]]:
    """Return (name, value) of each junit property of the testcase."""
    elements = case.iter("property")
    return [(prop.get("name"), prop.get("value") or "") for prop in elements]


def _viewer_lines(case: ET.Element, skipped: ET.Element | None) -> list[str]:
    """Return the lines of a testcase's system-out: the reason first."""
    properties = _properties(case)
    single = dict(properties)
    lines: list[str] = []
    if skipped is not None:
        reason = skipped.get("message") or ""
        lines.append(reason if _is_known_defect(skipped) else f"skipped: {reason}")
    if "xpass" in single:
        lines.append(f"known defect did not show: {single['xpass']}")
    if single.get("scenario"):
        lines += ["scenario:", single["scenario"]]
    lines += [f"source: {value}" for name, value in properties if name == "source"]
    if single.get("check_env"):
        lines.append(f"check-env: {single['check_env']}; fix: {single.get('fix') or ''}")
    return lines


def parse_junit(xml_text: str) -> tuple[Counts, Details]:
    """Return the counts and the tests per outcome from a pytest junit.xml.

    pytest writes a non-strict xpass as a pass; the pytest plugin adds the property "xpass" with its reason.
    """
    counts = Counts()
    details = Details()
    root = ET.fromstring(xml_text)  # nosec B314  # noqa: S314
    for case in root.iter("testcase"):
        test_id = f"{case.get('classname', '')}::{case.get('name', '')}".strip(":")
        result, message = _count(case, test_id, counts, details)
        # A "|" would end the cell of summary.md's table "All tests".
        details.tests.append((test_id, result, message.replace("|", "/")))
    return counts, details


def _count(case: ET.Element, test_id: str, counts: Counts, details: Details) -> tuple[str, str]:
    """Count one junit testcase and list it under its outcome; return its result and message."""
    counts.total += 1
    properties = _properties(case)
    found = [value for name, value in properties if name == "source"]
    details.reports += [(test_id, value) for name, value in properties if name == "report"]
    single = dict(properties)
    group, fix = single.get("check_env") or "", single.get("fix") or ""
    failure = case.find("failure")
    problem = case.find("error") if failure is None else failure
    if problem is not None:
        if problem.tag == "failure":
            counts.failed += 1
        else:
            counts.errors += 1
        story = single.get("scenario") or ""
        message = _first_line(problem.get("message"))
        blocks = single.get("blocks") == "true"
        details.failures.append(Entry(test_id, message, found, story, group, fix, blocks))
        return _RESULTS[problem.tag], message
    skipped = case.find("skipped")
    if skipped is not None:
        reason = _first_line(skipped.get("message")).removeprefix(KNOWN_DEFECT)
        if skipped.get("type") == XFAIL:
            counts.xfailed += 1
            details.xfailed.append(Entry(test_id, reason, found, group=group, fix=fix))
            return "known defect", reason
        counts.skipped += 1
        details.skipped.append(Entry(test_id, reason, group=group, fix=fix))
        return "skipped", reason
    xpass = single.get("xpass")
    if xpass is None:
        counts.passed += 1
        return "passed", ""
    counts.xpassed += 1
    details.xpassed.append(Entry(test_id, _first_line(xpass), found))
    return "known defect did not show", _first_line(xpass)


_RESULTS = {"failure": "failed", "error": "error"}


def by_message(entries: list[Entry], *, named: bool = True) -> list[str]:
    """One line per distinct message with its count, and its tests when named, most tests first."""
    groups: dict[str, list[str]] = {}
    for entry in entries:
        groups.setdefault(entry.message or "no reason given", []).append(entry.test_id)
    ordered = sorted(groups.items(), key=lambda item: -len(item[1]))
    lines: list[str] = []
    for message, ids in ordered:
        tests = ", ".join(f"`{test_id}`" for test_id in ids)
        line = f"- {message} ({len(ids)})"
        lines.append(f"{line}: {tests}" if named else line)
    return lines


# Known-defect reasons start with their bug report id, e.g. "[open-zaak-1] ...".
REPORT_ID = re.compile(r"^\[([a-z0-9-]+)\]")
STRICT_XPASS = "[XPASS(strict)] "
NO_REPORT_ID = "no report id"


def issue_key(issue: str) -> tuple[str, int]:
    """Return the sort key of a known-issue id: component, then number (open-zaak-2 before open-zaak-10)."""
    component, _, number = issue.rpartition("-")
    return component, int(number) if number.isdigit() else 0


def _shown_first(report: tuple[str, list[bool]]) -> tuple[bool, str]:
    """Sort key: reports whose defect did not show in some test first, then by id."""
    return all(report[1]), report[0]


def defect_outcomes(details: Details) -> dict[str, list[bool]]:
    """Per bug report id, per test whether its defect showed: xfailed, not an XPASS; NO_REPORT_ID without an id."""
    shown: dict[str, list[bool]] = {}
    xpassed = [*details.xpassed, *(failure for failure in details.failures if failure.message.startswith(STRICT_XPASS))]
    for entries, failed in ((details.xfailed, True), (xpassed, False)):
        for entry in entries:
            match = REPORT_ID.match(entry.message.removeprefix(STRICT_XPASS))
            shown.setdefault(match.group(1) if match else NO_REPORT_ID, []).append(failed)
    return shown


def known_defects(details: Details) -> list[str]:
    """Table rows per bug report: whether its tests still fail; reports whose defect did not show first."""
    shown = defect_outcomes(details)

    def result(outcomes: list[bool]) -> str:
        if all(outcomes):
            return "still fails"
        if not any(outcomes):
            return "**did not show**"
        return f"**did not show in {outcomes.count(False)} of {len(outcomes)} tests**"

    ordered = sorted(shown.items(), key=_shown_first)
    return [f"| {report} | {result(outcomes)} | {len(outcomes)} |" for report, outcomes in ordered]


# Counts field: column header of the summary table.
_COUNT_COLUMNS = {
    "passed": "Passed",
    "failed": "Failed",
    "errors": "Errors",
    "skipped": "Skipped",
    "xfailed": "XFailed",
    "xpassed": "XPassed",
    "total": "Total",
}


def summary_markdown(info: RunInfo, details: Details) -> str:
    """Human-readable summary.md of one run; results/README.md explains the outcomes."""
    build_pairs = sorted(info.build.items())
    build = "; ".join(f"{name} {version}" for name, version in build_pairs)
    pairs = sorted(info.versions.items())
    versions = ", ".join(f"{name} {version}" for name, version in pairs) or "unknown"
    runner = ", ".join(map(" ".join, info.runner.items())) or "unknown"
    lines = [
        f"# {info.env} {info.tier} {info.run_id}",
        "",
        f"- Started: {info.started}",
        f"- Finished: {info.finished}",
        f"- Outcome: {info.outcome}{f' ({info.reason})' if info.reason else ''}",
        f"- Exit code: {info.exit_code}",
        f"- Chart version: {info.chart_version or 'unknown'}",
        *([f"- Deployed build: {build}"] if info.build else []),
        f"- Component versions: {versions}",
        f"- Suite commit: {info.suite_commit}",
        f"- Runner: {runner}",
        "- What the outcomes mean: [results/README.md](../../README.md)",
        "",
        f"| {' | '.join(_COUNT_COLUMNS.values())} |",
        f"|{'---|' * len(_COUNT_COLUMNS)}",
        f"| {' | '.join(str(getattr(info.counts, count)) for count in _COUNT_COLUMNS)} |",
    ]
    return "\n".join([*lines, *_detail_lines(details), ""])


def _detail_lines(details: Details) -> list[str]:
    """Return the sections of summary.md after the counts; only those with content."""
    lines: list[str] = []
    rows = known_defects(details)
    if rows:
        lines += ["", "## Known defects", "", "| Report | Result | Tests |", "|---|---|---|", *rows]
    if details.disruptions:
        lines += ["", "## Pods replaced or restarted during the run", ""]
        lines += [f"- {disruption}" for disruption in details.disruptions]
    reports = (["", f"## Report of `{test_id}`", "", report] for test_id, report in details.reports)
    lines += chain.from_iterable(reports)
    if details.failures:
        lines += ["", "## Failed and errors", ""]
        lines += [f"- `{failure.test_id}`: {failure.message or 'no message'}" for failure in details.failures]
    sections = [
        ("Known defects that did not show (XPassed)", details.xpassed),
        ("Known defects (XFailed)", details.xfailed),
        ("Skipped", details.skipped),
    ]
    for title, entries in sections:
        if entries:
            lines += ["", f"## {title}", "", *by_message(entries)]
    sourced = [entry for entry in (*details.xpassed, *details.xfailed, *details.failures) if entry.sources]
    if sourced:
        lines += ["", "## Sources of the failed and known-defect tests", ""]
        lines += [f"- `{entry.test_id}`: {'; '.join(entry.sources)}" for entry in sourced]
    return lines + _scenario_lines(details) + _test_lines(details)


def _test_lines(details: Details) -> list[str]:
    """Return the table of every test with its result."""
    if not details.tests:
        return []
    rows = [f"| `{test_id}` | {result} | {message} |" for test_id, result, message in details.tests]
    return ["", "## All tests", "", "| Test | Result | Reason |", "|---|---|---|", *rows]


def _scenario_lines(details: Details) -> list[str]:
    told = [failure for failure in details.failures if failure.scenario]
    if not told:
        return []
    lines = ["", "## Scenarios of the failed tests", ""]
    for entry in told:
        lines.extend((f"`{entry.test_id}`", "", "```gherkin", entry.scenario, "```", ""))
    return lines[:-1]


def write_run(sink: ResultsSink, directory: str, info: RunInfo, details: Details, redactor: Redactor) -> None:
    """Write run.json and summary.md; every text passes the redactor first."""
    run_json = json.dumps(asdict(info), indent=2)
    sink.write_text(f"{directory}/run.json", redactor.redact(f"{run_json}\n"))
    sink.write_text(f"{directory}/summary.md", redactor.redact(summary_markdown(info, details)))


def now_iso(timespec: str = "seconds") -> str:
    """Return the current UTC time, ISO 8601, to the given precision (datetime.isoformat timespec)."""
    return datetime.now(UTC).isoformat(timespec=timespec)
