"""Whether runs of a release candidate meet the acceptance criteria of Dimpact's Mastertestplan PodiumD (v1.3, ch. 4).

A finding is open on the candidate when a run shows its known-issue id: an xfail, or a failure naming the id. The
severities, sections and titles come from the podiumd-known-issues index at run time.
"""

from __future__ import annotations

import json
import re

from dataclasses import dataclass
from dataclasses import field
from functools import partial
from pathlib import Path

from podiumd_tests.overview import issue_key
from podiumd_tests.overview import markdown_table
from podiumd_tests.results import NO_REPORT_ID
from podiumd_tests.results import defect_outcomes
from podiumd_tests.results import parse_junit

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
# Index columns up to "Fix or next step": Severity, Issue, Component, What, Fix or next step.
COLUMNS = 5
# "Fix or next step" text that records no step.
NO_STEP = re.compile(r"not (?:yet )?reported upstream")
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
    fix: str
    title: str

    @property
    def priority(self) -> str:
        """Return the Mastertestplan priority; a mitigated issue counts one lower."""
        level = PRIORITIES.index(PRIORITY[self.severity]) + (self.section == MITIGATED)
        return PRIORITIES[min(level, len(PRIORITIES) - 1)]

    @property
    def has_step(self) -> bool:
        """Whether the index records a fix, workaround or next step."""
        return bool(NO_STEP.sub("", self.fix).strip(" -();.,"))


type Index = dict[str, Issue]


def _order(issue: Issue) -> tuple[int, tuple[str, int]]:
    return PRIORITIES.index(issue.priority), issue_key(issue.id)


@dataclass(frozen=True)
class Run:
    """The parts of a results folder the criteria need."""

    name: str
    chart: str
    outcomes: dict[str, list[bool]]


@dataclass
class Assessment:
    """The open findings of the runs against the criteria."""

    open: list[Issue] = field(default_factory=list[Issue])
    # Ids the runs exercised whose defect did not show.
    not_shown: list[str] = field(default_factory=list[str])
    # Open issues of the index that no run exercised.
    not_tested: list[Issue] = field(default_factory=list[Issue])
    # Ids the runs showed that the index lacks.
    unknown: list[str] = field(default_factory=list[str])

    @property
    def verdict(self) -> str:
        """Return MEETS, FAILS, or UNDECIDED when a shown id is not in the index."""
        if any(map(self.is_exceeded, PRIORITIES)):
            return FAILS
        return UNDECIDED if self.unknown else MEETS

    def count(self, priority: str) -> int:
        """Return the number of open findings of a priority."""
        return sum(issue.priority == priority for issue in self.open)

    def is_exceeded(self, priority: str) -> bool:
        """Whether a priority has more open findings than allowed."""
        limit = LIMITS[priority]
        return limit is not None and self.count(priority) > limit


def _title(root: Path, issue_cell: str) -> str:
    link = ISSUE_LINK.search(issue_cell)
    path = root / link.group(1) if link else None
    if path is None or not path.is_file():
        return ""
    lines = path.read_text(encoding="utf-8").splitlines()
    return next((line.removeprefix("# ") for line in lines if line.startswith("# ")), "")


def _row(root: Path, section: str, line: str) -> Issue | None:
    cells = [cell.strip() for cell in CELL.split(line.strip())[1:-1]]
    if len(cells) < COLUMNS or cells[0] not in PRIORITY:
        return None
    found = ISSUE_ID.match(cells[1])
    if not found:
        return None
    severity, cell, component = cells[:3]
    fix = cells[COLUMNS - 1]
    return Issue(found.group(1), severity, section, component, fix, _title(root, cell))


def read_index(root: Path) -> Index:
    """Return the issues of root/README.md with an id, by id; the first row of an id wins."""
    issues: Index = {}
    section = ""
    for line in (root / "README.md").read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            section = line.removeprefix("## ").strip()
        issue = _row(root, section, line)
        if issue:
            issues.setdefault(issue.id, issue)
    return issues


def read_run(folder: Path) -> Run:
    """Return the run of a results folder; run.json is optional."""
    _, details = parse_junit((folder / "junit.xml").read_text(encoding="utf-8"))
    info = folder / "run.json"
    chart = json.loads(info.read_text(encoding="utf-8")).get("chart_version") if info.is_file() else None
    return Run(folder.name, chart or "unknown", defect_outcomes(details))


def find_run(name: str, results_dir: Path) -> Path:
    """Return a results folder given as a path, or as a run id or folder name under results_dir."""
    if Path(name).is_dir():
        return Path(name)
    found = sorted(results_dir.glob(f"*/*{name}"))
    if len(found) != 1:
        msg = f"{len(found)} results folders match {name} under {results_dir}: give the folder's path"
        raise FileNotFoundError(msg)
    return found[0]


def read(names: list[str], results_dir: Path, known_issues: Path) -> tuple[list[Run], Index]:
    """Return the named runs and the index; OSError for a missing folder or file."""
    folders = [find_run(name, results_dir) for name in names]
    return list(map(read_run, folders)), read_index(known_issues)


def _shown(runs: list[Run]) -> dict[str, bool]:
    """Per id the runs exercised, whether any of its tests showed the defect."""
    shown: dict[str, bool] = {}
    for run in runs:
        for report, outcomes in run.outcomes.items():
            shown[report] = shown.get(report, False) or any(outcomes)
    return shown


def assess(runs: list[Run], index: Index) -> Assessment:
    """Return the open findings of the runs together: an id is open when any run shows it."""
    shown = _shown(runs)
    result = Assessment()
    for report in sorted(shown, key=issue_key):
        if shown[report] and report in index:
            result.open.append(index[report])
        elif shown[report]:
            result.unknown.append(report)
        else:
            result.not_shown.append(report)
    result.open.sort(key=_order)
    untested = [issue for key, issue in index.items() if key not in shown and issue.section not in CLOSED]
    result.not_tested = sorted(untested, key=_order)
    return result


HOOG_NOTE = "Hoog also needs impact, plan, workaround and the acceptant's OK recorded; the index records only the step."


def _limit(priority: str) -> str:
    limit = LIMITS[priority]
    return "-" if limit is None else str(limit)


def _severity(issue: Issue) -> str:
    return f"{issue.severity}, mitigated: one priority lower" if issue.section == MITIGATED else issue.severity


def _step(issue: Issue) -> str:
    if issue.priority != "Hoog":
        return ""
    return "yes" if issue.has_step else "no"


def _ids_per_priority(issues: list[Issue]) -> list[str]:
    per_priority = {priority: [issue.id for issue in issues if issue.priority == priority] for priority in PRIORITIES}
    return [f"- {priority}: {', '.join(ids)}" for priority, ids in per_priority.items() if ids]


def _tail(result: Assessment) -> list[str]:
    """Return the lines after the open findings, the same in text and Markdown."""
    lines = ["", HOOG_NOTE]
    if result.unknown:
        ids = ", ".join("xfail without an id" if report == NO_REPORT_ID else report for report in result.unknown)
        lines += ["", f"Shown but not in the index (verdict undecided): {ids}"]
    if result.not_shown:
        lines += ["", f"Did not show in these runs, not counted: {', '.join(result.not_shown)}"]
    if result.not_tested:
        lines += ["", "Open in the index, not tested in these runs, not counted:", ""]
        lines += _ids_per_priority(result.not_tested)
    return [*lines, ""]


def render_text(runs: list[Run], result: Assessment) -> str:
    """Return the assessment as plain text."""
    lines = ["Acceptance criteria, Mastertestplan PodiumD v1.3 ch. 4", ""]
    lines += [f"Run: {run.name} (chart {run.chart})" for run in runs]
    lines += ["", f"Verdict: {result.verdict}", "", f"{'Priority':<11} {'Open':>4} {'Limit':>5}"]
    for priority in PRIORITIES:
        over = "  exceeded" if result.is_exceeded(priority) else ""
        count = result.count(priority)
        lines.append(f"{priority:<11} {count:>4} {_limit(priority):>5}{over}")
    lines += ["", "Open findings:"]
    for issue in result.open:
        step = _step(issue) and f"; fix or next step recorded: {_step(issue)}"
        lines.append(f"- {issue.priority} {issue.id} ({_severity(issue)}){step}")
        lines.append(f"  {issue.component}: {issue.title}")
    return "\n".join(lines + _tail(result))


def _cell(text: str) -> str:
    return text.replace("|", r"\|")


def _markdown_row(issue: Issue) -> tuple[str, ...]:
    step = _step(issue) or "-"
    cells = (issue.priority, issue.id, _severity(issue), issue.component, issue.title, step)
    return tuple(map(_cell, cells))


def _count_row(result: Assessment, priority: str) -> tuple[str, str, str]:
    count = str(result.count(priority))
    return priority, f"**{count}**" if result.is_exceeded(priority) else count, _limit(priority)


def render_markdown(runs: list[Run], result: Assessment) -> str:
    """Return the assessment as Markdown for a release note."""
    lines = ["## Acceptance criteria (Mastertestplan PodiumD v1.3, ch. 4)", ""]
    lines += [f"- Run `{run.name}` (chart {run.chart})" for run in runs]
    lines += ["", f"**Verdict: {result.verdict}**", ""]
    lines += markdown_table(("Priority", "Open", "Limit"), map(partial(_count_row, result), PRIORITIES))
    header = ("Priority", "Issue", "Severity", "Component", "Title", "Fix or next step recorded")
    lines += markdown_table(header, map(_markdown_row, result.open))
    return "\n".join(lines[:-1] + _tail(result))
