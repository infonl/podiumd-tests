"""Unit tests for the Mastertestplan acceptance criteria over runs and the known-issues index."""

import json

import pytest

from podiumd_tests import cli
from podiumd_tests.release_criteria import FAILS
from podiumd_tests.release_criteria import MEETS
from podiumd_tests.release_criteria import UNDECIDED
from podiumd_tests.release_criteria import Issue
from podiumd_tests.release_criteria import Run
from podiumd_tests.release_criteria import assess
from podiumd_tests.release_criteria import find_run
from podiumd_tests.release_criteria import read_index
from podiumd_tests.release_criteria import read_run
from podiumd_tests.release_criteria import render_markdown
from podiumd_tests.release_criteria import render_text

INDEX = r"""# Known issues

## Needs triage

| Severity | Issue | Component | What | Fix or next step | Last check | Source |
| --- | --- | --- | --- | --- | --- | --- |
| High | [x-2](issues/x-2-a.md) | component a | what one | - (not yet reported upstream) | seen | test |
| High | [x-3](issues/x-3-a.md) | component a | a \| b | - (next step) | seen | test |
| High | [y H1](hosting-standards/components/y.md) | component b | what two | - | seen | standards |
| Critical | [y-1](issues/y-1-a.md) | component b | what three | - | seen | test |

## Mitigated

| Severity | Issue | Component | What | Fix or next step | Last check | Source |
| --- | --- | --- | --- | --- | --- | --- |
| High | z-1 ([report](issues/z-1-a.md)) | component c | what four | pr 1 | seen | test |
| Low | [w-1](issues/w-1-a.md) | component d | what five | pr 2 | seen | test |

## Fixed

| Severity | Issue | Component | What | Fix or next step | Last check | Source |
| --- | --- | --- | --- | --- | --- | --- |
| Medium | [v-1](issues/v-1-a.md) | component e | what six | pr 3 | seen | test |
| Medium | [x-2](issues/x-2-a.md) | component a | second row of an id | - | seen | test |
"""

JUNIT = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest">
  <testcase classname="t" name="a"><skipped type="pytest.xfail" message="[x-2] symptom one"/></testcase>
  <testcase classname="t" name="b"><failure message="[XPASS(strict)] [v-1] symptom two"/></testcase>
</testsuite></testsuites>
"""


def _issue(issue_id: str, severity: str = "High", section: str = "Needs triage", fix: str = "-") -> Issue:
    return Issue(issue_id, severity, section, "component a", fix, "title one")


@pytest.fixture
def known_issues(tmp_path):
    root = tmp_path / "known"
    (root / "issues").mkdir(parents=True)
    (root / "README.md").write_text(INDEX, encoding="utf-8")
    (root / "issues" / "x-2-a.md").write_text("<!-- status -->\n\n# title one\n", encoding="utf-8")
    return root


def test_read_index_keeps_rows_with_an_id_and_their_section(known_issues):
    index = read_index(known_issues)
    assert sorted(index) == ["v-1", "w-1", "x-2", "x-3", "y-1", "z-1"]
    fix = "- (not yet reported upstream)"
    assert index["x-2"] == Issue("x-2", "High", "Needs triage", "component a", fix, "title one")
    assert index["y-1"].title == ""
    assert index["z-1"].section == "Mitigated"
    assert index["x-3"].fix == "- (next step)"


@pytest.mark.parametrize(
    ("severity", "section", "priority"),
    [
        ("Critical", "To do", "Blokkerend"),
        ("Critical", "Mitigated", "Hoog"),
        ("High", "Mitigated", "Midden"),
        ("Medium", "Needs triage", "Midden"),
        ("Low", "Mitigated", "Laag"),
        ("Info", "To do", "Laag"),
    ],
)
def test_priority_maps_the_severity_and_lowers_a_mitigated_issue(severity, section, priority):
    assert _issue("x-1", severity, section).priority == priority


@pytest.mark.parametrize(
    ("fix", "recorded"),
    [
        ("-", False),
        ("- (not yet reported upstream)", False),
        ("- (not yet reported upstream); pr 1", True),
        ("- (next step)", True),
        ("pr 1", True),
    ],
)
def test_step_recorded_ignores_a_dash_and_not_reported_upstream(fix, recorded):
    assert _issue("x-1", fix=fix).has_step is recorded


def test_assess_counts_an_id_open_when_any_run_shows_it():
    index = {key: _issue(key) for key in ("x-1", "x-2", "x-3")}
    index["x-4"] = _issue("x-4", section="Fixed")
    runs = [Run("r1", "1.0.0", {"x-1": [False], "x-2": [False]}), Run("r2", "1.0.0", {"x-1": [True]})]
    result = assess(runs, index)
    assert [issue.id for issue in result.open] == ["x-1"]
    assert result.not_shown == ["x-2"]
    assert [issue.id for issue in result.not_tested] == ["x-3"]
    assert result.count("Hoog") == 1
    assert result.verdict == MEETS


def test_assess_fails_above_a_limit_and_is_undecided_for_an_unknown_id():
    index = {key: _issue(key) for key in ("x-1", "x-2", "x-3")}
    shown = {key: [True] for key in index}
    assert assess([Run("r", "x", shown)], index).verdict == FAILS
    unknown = assess([Run("r", "x", {"no report id": [True]})], index)
    assert unknown.unknown == ["no report id"]
    assert unknown.verdict == UNDECIDED
    blocking = {"y-1": _issue("y-1", "Critical")}
    assert assess([Run("r", "x", {"y-1": [True]})], blocking).is_exceeded("Blokkerend")


def test_read_run_and_find_run(tmp_path):
    folder = tmp_path / "2026-12" / "20261202-120000_e_full_2612021200abcd"
    folder.mkdir(parents=True)
    (folder / "junit.xml").write_text(JUNIT, encoding="utf-8")
    assert read_run(folder) == Run(folder.name, "unknown", {"x-2": [True], "v-1": [False]})
    (folder / "run.json").write_text(json.dumps({"chart_version": "1.0.0"}), encoding="utf-8")
    assert read_run(folder).chart == "1.0.0"
    assert find_run("2612021200abcd", tmp_path) == folder
    assert find_run(str(folder), tmp_path / "elsewhere") == folder
    with pytest.raises(FileNotFoundError, match="0 results folders match nope"):
        find_run("nope", tmp_path)


def test_render_shows_counts_findings_and_lists():
    index = {
        "x-1": _issue("x-1", fix="- (not yet reported upstream)"),
        "w-1": _issue("w-1", "Medium", "Mitigated"),
        "x-2": _issue("x-2", "Low"),
        "x-3": _issue("x-3", "Critical"),
    }
    runs = [Run("r1", "1.0.0", {"x-1": [True], "w-1": [True], "x-2": [False], "x-9": [True]})]
    result = assess(runs, index)
    text = render_text(runs, result)
    assert "Verdict: undecided" in text
    assert "- Hoog x-1 (High); fix or next step recorded: no" in text
    assert "- Laag w-1 (Medium, mitigated: one priority lower)" in text
    assert "Shown but not in the index (verdict undecided): x-9" in text
    assert "Did not show in these runs, not counted: x-2" in text
    assert "- Blokkerend: x-3" in text
    markdown = render_markdown(runs, result)
    assert "| Hoog | x-1 | High | component a | title one | no |" in markdown
    assert "| Laag | w-1 | Medium, mitigated: one priority lower | component a | title one | - |" in markdown


def test_cli_release_criteria_exit_codes(tmp_path, known_issues, capsys):
    folder = tmp_path / "results" / "2026-12" / "20261202-120000_e_full_2612021200abcd"
    folder.mkdir(parents=True)
    (folder / "junit.xml").write_text(JUNIT, encoding="utf-8")
    argv = ["release-criteria", "2612021200abcd", "--results-dir", str(tmp_path / "results")]
    assert cli.main([*argv, "--known-issues", str(known_issues), "--format", "md"]) == cli.EXIT_OK
    assert "**Verdict: meets**" in capsys.readouterr().out
    assert cli.main([*argv, "--known-issues", str(tmp_path / "missing")]) == cli.EXIT_CONFIG
    assert "README.md" in capsys.readouterr().err
    (known_issues / "README.md").write_text(INDEX.replace("| Medium | [v-1]", "| Critical | [v-1]"), "utf-8")
    (folder / "junit.xml").write_text(JUNIT.replace("[XPASS(strict)] ", ""), encoding="utf-8")
    assert cli.main([*argv, "--known-issues", str(known_issues)]) == cli.EXIT_TESTS_FAILED
