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
| High | [zac-2](issues/zac-2-x.md) | ZAC 5.9.1 | answers 500 | - (not yet reported upstream) | seen | test |
| High | [zac-3](issues/zac-3-x.md) | ZAC 5.9.1 | a \| b | - (next runs name the app) | seen | test |
| High | [x H1](hosting-standards/components/x.md) | X | finding | - | local | standards |
| Critical | [kiss-1](issues/kiss-1-x.md) | KISS 3.2.0 | data lost | - | seen | test |

## Mitigated

| Severity | Issue | Component | What | Fix or next step | Last check | Source |
| --- | --- | --- | --- | --- | --- | --- |
| High | oidc-db-1 ([report](issues/oidc-db-1-x.md)) | Open Inwoner | KeyError | helm-charts #591 | seen | test |
| Low | [pabc-1](issues/pabc-1-x.md) | PABC 2.1.0 | no HSTS | edge | seen | test |

## Fixed

| Severity | Issue | Component | What | Fix or next step | Last check | Source |
| --- | --- | --- | --- | --- | --- | --- |
| Medium | [omc-1](issues/omc-1-x.md) | OMC | fixed | 2.3.2 | seen | test |
| Medium | [zac-2](issues/zac-2-x.md) | ZAC | second row of an id | - | seen | test |
"""

JUNIT = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest">
  <testcase classname="t" name="a"><skipped type="pytest.xfail" message="[zac-2] ZAC answers 500"/></testcase>
  <testcase classname="t" name="b"><failure message="[XPASS(strict)] [omc-1] OMC refuses"/></testcase>
</testsuite></testsuites>
"""


def _issue(issue_id: str, severity: str = "High", section: str = "Needs triage", fix: str = "-") -> Issue:
    return Issue(issue_id, severity, section, "ZAC", fix, "title")


@pytest.fixture
def known_issues(tmp_path):
    root = tmp_path / "known"
    (root / "issues").mkdir(parents=True)
    (root / "README.md").write_text(INDEX, encoding="utf-8")
    (root / "issues" / "zac-2-x.md").write_text("<!-- status -->\n\n# ZAC answers 500\n", encoding="utf-8")
    return root


def test_read_index_keeps_rows_with_an_id_and_their_section(known_issues):
    index = read_index(known_issues)
    assert sorted(index) == ["kiss-1", "oidc-db-1", "omc-1", "pabc-1", "zac-2", "zac-3"]
    fix = "- (not yet reported upstream)"
    assert index["zac-2"] == Issue("zac-2", "High", "Needs triage", "ZAC 5.9.1", fix, "ZAC answers 500")
    assert index["kiss-1"].title == ""
    assert index["oidc-db-1"].section == "Mitigated"
    assert index["zac-3"].fix == "- (next runs name the app)"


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
        ("- (not yet reported upstream); interim fix planned in helm-charts #794", True),
        ("- (next chaos runs name the app)", True),
        ("ZAC 5.11.0 (#7515)", True),
    ],
)
def test_step_recorded_ignores_a_dash_and_not_reported_upstream(fix, recorded):
    assert _issue("x-1", fix=fix).has_step is recorded


def test_assess_counts_an_id_open_when_any_run_shows_it():
    index = {key: _issue(key) for key in ("zac-1", "zac-2", "zac-3")}
    index["zac-4"] = _issue("zac-4", section="Fixed")
    runs = [Run("r1", "4.11.0", {"zac-1": [False], "zac-2": [False]}), Run("r2", "4.11.0", {"zac-1": [True]})]
    result = assess(runs, index)
    assert [issue.id for issue in result.open] == ["zac-1"]
    assert result.not_shown == ["zac-2"]
    assert [issue.id for issue in result.not_tested] == ["zac-3"]
    assert result.count("Hoog") == 1
    assert result.verdict == MEETS


def test_assess_fails_above_a_limit_and_is_undecided_for_an_unknown_id():
    index = {key: _issue(key) for key in ("zac-1", "zac-2", "zac-3")}
    shown = {key: [True] for key in index}
    assert assess([Run("r", "x", shown)], index).verdict == FAILS
    unknown = assess([Run("r", "x", {"no report id": [True]})], index)
    assert unknown.unknown == ["no report id"]
    assert unknown.verdict == UNDECIDED
    blocking = {"kiss-1": _issue("kiss-1", "Critical")}
    assert assess([Run("r", "x", {"kiss-1": [True]})], blocking).is_exceeded("Blokkerend")


def test_read_run_and_find_run(tmp_path):
    folder = tmp_path / "2026-12" / "20261202-120000_e_full_2612021200abcd"
    folder.mkdir(parents=True)
    (folder / "junit.xml").write_text(JUNIT, encoding="utf-8")
    assert read_run(folder) == Run(folder.name, "unknown", {"zac-2": [True], "omc-1": [False]})
    (folder / "run.json").write_text(json.dumps({"chart_version": "4.11.0"}), encoding="utf-8")
    assert read_run(folder).chart == "4.11.0"
    assert find_run("2612021200abcd", tmp_path) == folder
    assert find_run(str(folder), tmp_path / "elsewhere") == folder
    with pytest.raises(FileNotFoundError, match="0 results folders match nope"):
        find_run("nope", tmp_path)


def test_render_shows_counts_findings_and_lists():
    index = {
        "zac-1": _issue("zac-1", fix="- (not yet reported upstream)"),
        "pabc-1": _issue("pabc-1", "Medium", "Mitigated"),
        "zac-2": _issue("zac-2", "Low"),
        "zac-3": _issue("zac-3", "Critical"),
    }
    runs = [Run("r1", "4.11.0", {"zac-1": [True], "pabc-1": [True], "zac-2": [False], "x-9": [True]})]
    result = assess(runs, index)
    text = render_text(runs, result)
    assert "Verdict: undecided" in text
    assert "- Hoog zac-1 (High); fix or next step recorded: no" in text
    assert "- Laag pabc-1 (Medium, mitigated: one priority lower)" in text
    assert "Shown but not in the index (verdict undecided): x-9" in text
    assert "Did not show in these runs, not counted: zac-2" in text
    assert "- Blokkerend: zac-3" in text
    markdown = render_markdown(runs, result)
    assert "| Hoog | zac-1 | High | ZAC | title | no |" in markdown
    assert "| Laag | pabc-1 | Medium, mitigated: one priority lower | ZAC | title | - |" in markdown


def test_cli_release_criteria_exit_codes(tmp_path, known_issues, capsys):
    folder = tmp_path / "results" / "2026-12" / "20261202-120000_e_full_2612021200abcd"
    folder.mkdir(parents=True)
    (folder / "junit.xml").write_text(JUNIT, encoding="utf-8")
    argv = ["release-criteria", "2612021200abcd", "--results-dir", str(tmp_path / "results")]
    assert cli.main([*argv, "--known-issues", str(known_issues), "--format", "md"]) == cli.EXIT_OK
    assert "**Verdict: meets**" in capsys.readouterr().out
    assert cli.main([*argv, "--known-issues", str(tmp_path / "missing")]) == cli.EXIT_CONFIG
    assert "README.md" in capsys.readouterr().err
    (known_issues / "README.md").write_text(INDEX.replace("| Medium | [omc-1]", "| Critical | [omc-1]"), "utf-8")
    (folder / "junit.xml").write_text(JUNIT.replace("[XPASS(strict)] ", ""), encoding="utf-8")
    assert cli.main([*argv, "--known-issues", str(known_issues)]) == cli.EXIT_TESTS_FAILED
