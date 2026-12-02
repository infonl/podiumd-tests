"""Whether runs of a release candidate meet the acceptance criteria of Dimpact's Mastertestplan PodiumD (v1.3, ch. 4).

A finding is open on the candidate when a run xfails with its known-issue id. The severities, sections and titles come
from the podiumd-known-issues index at run time.
"""

from __future__ import annotations

import json
import re

from dataclasses import dataclass
from dataclasses import field
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

from podiumd_tests import json_data
from podiumd_tests.markdown import markdown_table
from podiumd_tests.results import NO_REPORT_ID
from podiumd_tests.results import STRICT_XPASS
from podiumd_tests.results import defect_outcomes
from podiumd_tests.results import issue_key
from podiumd_tests.results import parse_junit

if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Mapping

# Mastertestplan priorities, most severe first.
PRIORITIES = ("Blokkerend", "Hoog", "Midden", "Laag")
# Open findings the Mastertestplan allows per priority; None: no limit.
LIMITS: dict[str, int | None] = {"Blokkerend": 0, "Hoog": 2, "Midden": 5, "Laag": None}
# Severity (SEVERITY.md) to priority: both scales order the harm to the process the same way; Info is no defect.
PRIORITY = {"Critical": "Blokkerend", "High": "Hoog", "Medium": "Midden", "Low": "Laag", "Info": "Laag"}
# Index section of issues a workaround hides: one priority lower, as the Mastertestplan lowers for a workaround.
MITIGATED = "Mitigated"
# Index sections of issues that are no longer open.
CLOSED = frozenset(("Fixed", "Won't fix"))
CELL = re.compile(r"(?<!\\)\|")
ISSUE_ID = re.compile(r"^\[?([a-z0-9]+(?:-[a-z0-9]+)*-\d+)\b")
ISSUE_LINK = re.compile(r"\((issues/[^)]+\.md)\)")
LINK_TEXT = re.compile(r"\[([^\]]*)\]\([^)]*\)")
# Index columns: Severity, Issue, Component, What, Fix or next step, Last check, Source.
COLUMNS = 7
# What the Mastertestplan asks a Hoog finding to record; acceptant: name and date of the OK.
HOOG_FIELDS = ("impact", "plan", "workaround", "acceptant")
# The line-1 fields read here; mtp sets the priority in place of the map.
ISSUE_FIELDS = frozenset(("mtp", *HOOG_FIELDS))
# A "key: value" field of an issue file's line-1 comment; fields end at "; " or the comment's end.
FIELD = re.compile(r"(?:<!--|;)\s*([a-z]+):\s*(.*?)\s*(?=;\s*[a-z]+:|-->)")
MEETS = "meets"
FAILS = "does not meet"
UNDECIDED = "undecided"


@dataclass(frozen=True)
class Issue:
    """One row of the known-issues index."""

    id: str
    severity: str
    section: str
    component: str
    title: str
    # The issue file's line-1 fields mtp and HOOG_FIELDS that have a value.
    fields: Mapping[str, str] = field(default_factory=dict[str, str])

    @property
    def priority(self) -> str:
        """Return the Mastertestplan priority: the mtp field, else the map; a mitigated issue counts one lower."""
        if "mtp" in self.fields:
            return self.fields["mtp"]
        level = PRIORITIES.index(PRIORITY[self.severity]) + (self.section == MITIGATED)
        return PRIORITIES[min(level, len(PRIORITIES) - 1)]

    @property
    def missing(self) -> list[str]:
        """Return the HOOG_FIELDS the issue file lacks."""
        return [name for name in HOOG_FIELDS if name not in self.fields]


def _order(issue: Issue) -> tuple[int, tuple[str, int]]:
    return PRIORITIES.index(issue.priority), issue_key(issue.id)


@dataclass(frozen=True)
class Run:
    """The parts of a results folder the criteria need."""

    name: str
    chart: str
    tier: str
    outcomes: dict[str, list[bool]]
    # Failures and errors that are no XPASS, as "test id: message"; a run without tests has one entry.
    unexplained: tuple[str, ...] = ()


@dataclass
class Index:
    """The known-issues index."""

    issues: dict[str, Issue] = field(default_factory=dict[str, Issue])
    # Open rows without an id, by their Issue cell's text.
    without_id: list[str] = field(default_factory=list[str])
    # Ids with a row in more than one section.
    duplicates: list[str] = field(default_factory=list[str])


@dataclass
class Assessment:
    """The open findings of the runs against the criteria."""

    open: list[Issue] = field(default_factory=list[Issue])
    # Ids the runs exercised whose defect did not show.
    not_shown: list[str] = field(default_factory=list[str])
    # Open issues of the index that no run exercised.
    not_tested: list[Issue] = field(default_factory=list[Issue])
    # Why the counts cannot decide: unknown ids, unexplained failures, duplicate ids, mixed chart versions.
    undecided: list[str] = field(default_factory=list[str])
    warnings: list[str] = field(default_factory=list[str])
    unexplained: list[str] = field(default_factory=list[str])
    without_id: list[str] = field(default_factory=list[str])

    @property
    def verdict(self) -> str:
        """Return FAILS above a limit, else UNDECIDED when a reason is listed, else MEETS."""
        if any(map(self.is_exceeded, PRIORITIES)):
            return FAILS
        return UNDECIDED if self.undecided else MEETS

    def count(self, priority: str) -> int:
        """Return the number of open findings of a priority."""
        return sum(issue.priority == priority for issue in self.open)

    def is_exceeded(self, priority: str) -> bool:
        """Whether a priority has more open findings than allowed."""
        limit = LIMITS[priority]
        return limit is not None and self.count(priority) > limit


class InputError(Exception):
    """A results folder or the index cannot be read."""


def _issue_file(root: Path, issue_cell: str) -> tuple[str, dict[str, str]]:
    """Return the title and the line-1 fields of the issue file the cell links to; ValueError for a wrong mtp."""
    link = ISSUE_LINK.search(issue_cell)
    path = root / link.group(1) if link else None
    if path is None or not path.is_file():
        return "", {}
    lines = path.read_text(encoding="utf-8").splitlines() or [""]
    title = next((line.removeprefix("# ") for line in lines if line.startswith("# ")), "")
    pairs = FIELD.findall(lines[0])
    found = {name: value for name, value in pairs if value and name in ISSUE_FIELDS}
    if found.get("mtp", PRIORITIES[0]) not in PRIORITIES:
        msg = f"{path}: mtp {found['mtp']} is none of {', '.join(PRIORITIES)}"
        raise ValueError(msg)
    return title, found


def _cells(line: str) -> list[str] | None:
    """Return the cells of an index row up to Fix or next step, or None for any other line."""
    cells = [cell.strip() for cell in CELL.split(line.strip())[1:-1]]
    return cells if len(cells) >= COLUMNS and cells[0] in PRIORITY else None


def _add_row(index: Index, root: Path, section: str, cells: list[str]) -> None:
    severity, cell, component = cells[:3]
    found = ISSUE_ID.match(cell)
    if not found:
        if section not in CLOSED:
            index.without_id.append(LINK_TEXT.sub(r"\1", cell))
        return
    issue_id = found.group(1)
    known = index.issues.get(issue_id)
    if known is None:
        title, fields = _issue_file(root, cell)
        index.issues[issue_id] = Issue(issue_id, severity, section, component, title, fields)
    elif known.section != section and issue_id not in index.duplicates:
        index.duplicates.append(issue_id)


def read_index(root: Path) -> Index:
    """Return the index of root/README.md; the first row of an id wins."""
    index = Index()
    section = ""
    for line in (root / "README.md").read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            section = line.removeprefix("## ").strip()
        cells = _cells(line)
        if cells:
            _add_row(index, root, section, cells)
    return index


def read_run(folder: Path) -> Run:
    """Return the run of a results folder; run.json is optional."""
    counts, details = parse_junit((folder / "junit.xml").read_text(encoding="utf-8"))
    info_file = folder / "run.json"
    text = info_file.read_text(encoding="utf-8") if info_file.is_file() else "{}"
    info = json_data.section({"run": json.loads(text)}, "run")
    failures = [failure for failure in details.failures if not failure.message.startswith(STRICT_XPASS)]
    unexplained = [f"{failure.test_id}: {failure.message or 'no message'}" for failure in failures]
    if not counts.total:
        unexplained.append("no tests in junit.xml")
    chart, tier = (str(info.get(key) or "unknown") for key in ("chart_version", "tier"))
    return Run(folder.name, chart, tier, defect_outcomes(details), tuple(unexplained))


def _run_id(folder: Path) -> str:
    return folder.name.rpartition("_")[2]


def find_run(name: str, results_dir: Path) -> Path:
    """Return a results folder given as a path, or by its name or run id under results_dir."""
    if Path(name).is_dir():
        return Path(name)
    folders = sorted(results_dir.glob("*/*"))
    found = [folder for folder in folders if name in {folder.name, _run_id(folder)}]
    if len(found) != 1:
        msg = f"{len(found)} results folders match {name} under {results_dir}: give the folder's path"
        raise InputError(msg)
    return found[0]


def _guarded[Read](path: Path, reader: Callable[[Path], Read]) -> Read:
    try:
        return reader(path)
    # ValueError: JSON and UTF-8 decoding.
    except (OSError, ValueError) as exc:
        msg = f"{path}: {exc}"
        raise InputError(msg) from exc
    # The junit.xml's ParseError.
    except SyntaxError as exc:
        msg = f"{path}: {exc}"
        raise InputError(msg) from exc


def read(names: list[str], results_dir: Path, known_issues: Path) -> tuple[list[Run], Index]:
    """Return the named runs and the index; InputError when one cannot be read."""
    folders = [find_run(name, results_dir) for name in names]
    runs = [_guarded(folder, read_run) for folder in folders]
    return runs, _guarded(known_issues, read_index)


def _shown(runs: list[Run]) -> dict[str, bool]:
    """Per id the runs exercised, whether any of its tests showed the defect."""
    shown: dict[str, bool] = {}
    for run in runs:
        for report, outcomes in run.outcomes.items():
            shown[report] = shown.get(report, False) or any(outcomes)
    return shown


def _undecided(runs: list[Run], index: Index, unknown: list[str], unexplained: list[str]) -> list[str]:
    reasons: list[str] = []
    if unknown:
        ids = ", ".join("xfail without an id" if report == NO_REPORT_ID else report for report in unknown)
        reasons.append(f"shown but not in the index: {ids}")
    if unexplained:
        reasons.append(f"{len(unexplained)} unexplained failures, investigate (listed below)")
    if index.duplicates:
        reasons.append(f"ids in more than one index section: {', '.join(index.duplicates)}")
    charts = sorted({run.chart for run in runs})
    if len(charts) > 1:
        reasons.append(f"the runs have different chart versions: {', '.join(charts)}")
    return reasons


def assess(runs: list[Run], index: Index) -> Assessment:
    """Return the open findings of the runs together: an id is open when any run shows it."""
    shown = _shown(runs)
    result = Assessment(without_id=index.without_id)
    unknown: list[str] = []
    for report in sorted(shown, key=issue_key):
        if shown[report] and report in index.issues:
            result.open.append(index.issues[report])
        elif shown[report]:
            unknown.append(report)
        else:
            result.not_shown.append(report)
    result.open.sort(key=_order)
    issues = index.issues.items()
    untested = [issue for key, issue in issues if key not in shown and issue.section not in CLOSED]
    result.not_tested = sorted(untested, key=_order)
    result.unexplained = [f"{run.name}: {failure}" for run in runs for failure in run.unexplained]
    result.undecided = _undecided(runs, index, unknown, result.unexplained)
    if not any(run.tier == "full" for run in runs):
        result.warnings.append("no run of the full tier among these runs")
    return result


HOOG_NOTE = "A Hoog finding records impact, plan, workaround and acceptant (name, date) in its issue file's line 1."


def _limit(priority: str) -> str:
    limit = LIMITS[priority]
    return "-" if limit is None else str(limit)


def _severity(issue: Issue) -> str:
    if "mtp" in issue.fields:
        return f"{issue.severity}, priority set by the issue"
    return f"{issue.severity}, mitigated: one priority lower" if issue.section == MITIGATED else issue.severity


def _missing(issue: Issue) -> str:
    """Return the HOOG_FIELDS a Hoog finding lacks, "none", or "" for another priority."""
    if issue.priority != "Hoog":
        return ""
    return ", ".join(issue.missing) or "none"


def _ids_per_priority(issues: list[Issue]) -> list[str]:
    per_priority = {priority: [issue.id for issue in issues if issue.priority == priority] for priority in PRIORITIES}
    return [f"- {priority}: {', '.join(ids)}" for priority, ids in per_priority.items() if ids]


def _head(runs: list[Run], result: Assessment, verdict: str) -> list[str]:
    """Return the runs, the verdict and why it is undecided, the same in text and Markdown."""
    lines = [f"- Run {run.name} (tier {run.tier}, chart {run.chart})" for run in runs]
    lines += ["", verdict]
    if result.undecided:
        heading = "Undecided because:" if result.verdict == UNDECIDED else "Also to investigate:"
        lines += ["", heading, "", *(f"- {reason}" for reason in result.undecided)]
    lines += [f"Warning: {warning}" for warning in result.warnings]
    return [*lines, ""]


def _tail(result: Assessment) -> list[str]:
    """Return the lines after the open findings, the same in text and Markdown."""
    lines = ["", HOOG_NOTE]
    if result.unexplained:
        lines += ["", "Unexplained failures, investigate:", "", *(f"- {failure}" for failure in result.unexplained)]
    if result.not_shown:
        lines += ["", f"Did not show in these runs, not counted: {', '.join(result.not_shown)}"]
    if result.without_id:
        lines += ["", f"Not counted, findings without an id: {', '.join(result.without_id)}"]
    if result.not_tested:
        lines += ["", "Open in the index, not tested in these runs, not counted:", ""]
        lines += _ids_per_priority(result.not_tested)
    return [*lines, ""]


def render_text(runs: list[Run], result: Assessment) -> str:
    """Return the assessment as plain text."""
    lines = ["Acceptance criteria, Mastertestplan PodiumD v1.3 ch. 4", ""]
    lines += _head(runs, result, f"Verdict: {result.verdict}")
    lines.append(f"{'Priority':<11} {'Open':>4} {'Limit':>5}")
    for priority in PRIORITIES:
        over = "  exceeded" if result.is_exceeded(priority) else ""
        count = result.count(priority)
        lines.append(f"{priority:<11} {count:>4} {_limit(priority):>5}{over}")
    lines += ["", "Open findings:"]
    for issue in result.open:
        missing = _missing(issue) and f"; missing: {_missing(issue)}"
        lines.append(f"- {issue.priority} {issue.id} ({_severity(issue)}){missing}")
        lines.append(f"  {issue.component}: {issue.title}")
    return "\n".join(lines + _tail(result))


def _cell(text: str) -> str:
    return text.replace("|", r"\|")


def _markdown_row(issue: Issue) -> tuple[str, ...]:
    missing = _missing(issue) or "-"
    cells = (issue.priority, issue.id, _severity(issue), issue.component, issue.title, missing)
    return tuple(map(_cell, cells))


def _count_row(result: Assessment, priority: str) -> tuple[str, str, str]:
    count = str(result.count(priority))
    return priority, f"**{count}**" if result.is_exceeded(priority) else count, _limit(priority)


def render_markdown(runs: list[Run], result: Assessment) -> str:
    """Return the assessment as Markdown for a release note."""
    lines = ["## Acceptance criteria (Mastertestplan PodiumD v1.3, ch. 4)", ""]
    lines += _head(runs, result, f"**Verdict: {result.verdict}**")
    lines += markdown_table(("Priority", "Open", "Limit"), map(partial(_count_row, result), PRIORITIES))
    header = ("Priority", "Issue", "Severity", "Component", "Title", "Missing for Hoog")
    lines += markdown_table(header, map(_markdown_row, result.open))
    return "\n".join(lines[:-1] + _tail(result))
