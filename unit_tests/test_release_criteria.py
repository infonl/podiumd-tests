"""Unit tests for the Mastertestplan acceptance criteria over runs and the known-issues index."""

import json

import pytest

from podiumd_tests import cli
from podiumd_tests import release_criteria
from podiumd_tests.release_criteria import FAILS
from podiumd_tests.release_criteria import MEETS
from podiumd_tests.release_criteria import MEETS_WITH_RISKS
from podiumd_tests.release_criteria import UNDECIDED
from podiumd_tests.release_criteria import Index
from podiumd_tests.release_criteria import InputError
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
"""

JUNIT = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest">
  <testcase classname="t" name="a"><skipped type="pytest.xfail" message="[x-2] symptom one"/></testcase>
  <testcase classname="t" name="b"><failure message="[XPASS(strict)] [v-1] symptom two"/></testcase>
  <testcase classname="t" name="c"><properties><property name="xpass" value="[x-3] symptom three"/></properties>
  </testcase>
</testsuite></testsuites>
"""


def _issue(issue_id: str, severity: str = "High", section: str = "Needs triage", mtp: str = "") -> Issue:
    return Issue(issue_id, severity, section, "component a", "title one", "pr 1", mtp)


def _index(*issues: Issue) -> Index:
    return Index(issues={issue.id: issue for issue in issues})


def _run(outcomes: dict[str, list[bool]], chart: str = "1.0.0", unexplained: tuple[str, ...] = ()) -> Run:
    return Run("r", chart, "full", outcomes, unexplained)


@pytest.fixture
def known_issues(tmp_path):
    root = tmp_path / "known"
    (root / "issues").mkdir(parents=True)
    (root / "README.md").write_text(INDEX, encoding="utf-8")
    (root / "issues" / "x-2-a.md").write_text("<!-- status -->\n\n# title one\n", encoding="utf-8")
    return root


@pytest.fixture
def results(tmp_path):
    folder = tmp_path / "results" / "2026-12" / "20261202-120000_e_full_2612021200abcd"
    folder.mkdir(parents=True)
    (folder / "junit.xml").write_text(JUNIT, encoding="utf-8")
    return folder


def test_read_index_keeps_rows_with_an_id_and_lists_open_rows_without_one(known_issues):
    index = read_index(known_issues)
    assert sorted(index.issues) == ["v-1", "w-1", "x-2", "x-3", "y-1", "z-1"]
    fix = "- (not yet reported upstream)"
    assert index.issues["x-2"] == Issue("x-2", "High", "Needs triage", "component a", "title one", fix)
    assert index.issues["y-1"].title == ""
    assert index.issues["z-1"].section == "Mitigated"
    assert index.without_id == ["y H1"]
    assert index.duplicates == []


def test_read_index_names_an_id_in_two_sections(known_issues):
    row = "| Medium | [x-2](issues/x-2-a.md) | component a | what | - | seen | test |\n"
    (known_issues / "README.md").write_text(INDEX + row, encoding="utf-8")
    index = read_index(known_issues)
    assert index.duplicates == ["x-2"]
    assert index.issues["x-2"].section == "Needs triage"
    assert "ids in more than one index section: x-2" in assess([_run({})], index).undecided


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


def test_issue_file_sets_the_priority_and_a_workaround(known_issues):
    text = "<!--\nstate: needs-triage\nmtp: Midden\n-->\n\n# title two\n\n## Fix or workaround\n\nby hand\n"
    (known_issues / "issues" / "x-3-a.md").write_text(text, encoding="utf-8")
    text = (
        "<!--\nstate: needs-triage\n-->\n# title three\n## Workaround\n\n## No workaround from the deployment\n\nnone\n"
    )
    (known_issues / "issues" / "y-1-a.md").write_text(text, encoding="utf-8")
    issues = read_index(known_issues).issues
    assert (issues["x-3"].mtp, issues["x-3"].priority) == ("Midden", "Midden")
    assert issues["x-3"].has_workaround
    assert not issues["y-1"].has_workaround
    assert not issues["x-2"].has_workaround
    assert issues["z-1"].has_workaround
    assert issues["x-2"].next_step == "- (not yet reported upstream)"


def test_issue_file_refuses_an_unknown_mtp(known_issues):
    (known_issues / "issues" / "x-3-a.md").write_text("<!--\nmtp: Hoogst\n-->\n", encoding="utf-8")
    with pytest.raises(ValueError, match="mtp Hoogst is none of Blokkerend, Hoog, Midden, Laag"):
        read_index(known_issues)


def test_assess_counts_an_id_open_when_any_run_shows_it_even_in_a_closed_section():
    index = _index(_issue("x-1"), _issue("x-2"), _issue("x-3"), _issue("x-4", section="Fixed"))
    runs = [_run({"x-1": [False], "x-2": [False]}), _run({"x-1": [True], "x-4": [True]})]
    result = assess(runs, index)
    assert [issue.id for issue in result.open] == ["x-1", "x-4"]
    assert result.not_shown == ["x-2"]
    assert [issue.id for issue in result.not_tested] == ["x-3"]
    assert result.count("Hoog") == 2
    assert result.verdict == MEETS
    assert result.warnings == []


def test_assess_fails_above_a_limit_and_is_undecided_for_what_the_counts_cannot_tell():
    index = _index(_issue("x-1"), _issue("x-2"), _issue("x-3"))
    assert assess([_run({key: [True] for key in index.issues})], index).verdict == FAILS
    unknown = assess([_run({"no report id": [True]})], index)
    assert unknown.undecided == ["shown but not in the index: xfail without an id"]
    assert unknown.verdict == UNDECIDED
    failed = assess([_run({}, unexplained=("t: assert 1 == 2",))], index)
    assert failed.unexplained == ["r: t: assert 1 == 2"]
    assert failed.verdict == UNDECIDED
    mixed = assess([_run({}), _run({}, chart="2.0.0")], index)
    assert mixed.undecided == ["the runs have different chart versions: 1.0.0, 2.0.0"]
    blocking = _index(_issue("y-1", "Critical"))
    assert assess([_run({"y-1": [True]})], blocking).is_exceeded("Blokkerend")


def test_assess_warns_without_a_full_run():
    result = assess([Run("r", "1.0.0", "smoke", {})], Index())
    assert result.warnings == ["no run of the full tier among these runs"]
    assert result.verdict == MEETS


def test_read_run_reads_outcomes_tier_chart_and_unexplained_failures(results):
    assert read_run(results) == Run(results.name, "unknown", "unknown", {"x-2": [True], "v-1": [False], "x-3": [False]})
    (results / "run.json").write_text(json.dumps({"chart_version": "1.0.0", "tier": "full"}), encoding="utf-8")
    run = read_run(results)
    assert (run.chart, run.tier) == ("1.0.0", "full")
    (results / "junit.xml").write_text(JUNIT.replace("[XPASS(strict)] ", ""), encoding="utf-8")
    assert read_run(results).unexplained == ("t::b: [v-1] symptom two",)
    (results / "junit.xml").write_text("<testsuites/>", encoding="utf-8")
    assert read_run(results).unexplained == ("no tests in junit.xml",)


def test_find_run_by_path_name_or_run_id(results, tmp_path):
    root = tmp_path / "results"
    assert find_run("2612021200abcd", root) == results
    assert find_run(results.name, root) == results
    assert find_run(str(results), tmp_path / "elsewhere") == results
    with pytest.raises(InputError, match="0 results folders match 1200abcd"):
        find_run("1200abcd", root)
    (root / "2026-11" / results.name).mkdir(parents=True)
    with pytest.raises(InputError, match="2 results folders match 2612021200abcd"):
        find_run("2612021200abcd", root)


def test_render_shows_counts_findings_and_lists():
    index = _index(
        _issue("x-1"),
        _issue("x-4", "Low", "Mitigated", mtp="Hoog"),
        _issue("w-1", "Medium", "Mitigated"),
        _issue("x-2", "Low"),
        _issue("x-3", "Critical"),
        Issue("x-5", "Low", "To do", "component a | b", "title one", "pr 1"),
    )
    index.without_id.append("y H1")
    runs = [
        _run(
            {"x-1": [True], "w-1": [True], "x-2": [False], "x-4": [True], "x-5": [True], "x-9": [True]},
            unexplained=("t: e",),
        )
    ]
    result = assess(runs, index)
    text = render_text(runs, result)
    assert "- Run r (tier full, chart 1.0.0)" in text
    assert "Verdict: undecided" in text
    assert "Undecided because:" in text
    assert "- shown but not in the index: x-9" in text
    assert "- Hoog x-1 (High)\n  component a: title one\n  workaround: no; next step: pr 1" in text
    assert (
        "- Hoog x-4 (Low, priority set by the issue)\n  component a: title one\n  workaround: yes; next step: pr 1"
        in text
    )
    assert "- Laag w-1 (Medium, mitigated: one priority lower)" in text
    assert "Unexplained failures, investigate:\n\n- r: t: e" in text
    assert "Did not show in these runs, not counted: x-2" in text
    assert "Not counted, findings without an id: y H1" in text
    assert "- Blokkerend: x-3" in text
    markdown = render_markdown(runs, result)
    assert "**Verdict: undecided**" in markdown
    assert "| Hoog | x-1 | High | component a | title one | no | pr 1 |" in markdown
    assert "| Laag | w-1 | Medium, mitigated: one priority lower | component a | title one | - | - |" in markdown
    assert r"| Laag | x-5 | Low | component a \| b | title one | - | - |" in markdown


def test_render_lists_reasons_to_investigate_under_a_failed_verdict():
    index = _index(_issue("y-1", "Critical"))
    runs = [_run({"y-1": [True]}, unexplained=("t: e",))]
    assert "Also to investigate:" in render_text(runs, assess(runs, index))


def test_cli_release_criteria_exit_codes(tmp_path, known_issues, results, capsys):
    argv = ["release-criteria", "2612021200abcd", "--results-dir", str(tmp_path / "results")]
    assert cli.main([*argv, "--known-issues", str(known_issues), "--format", "md"]) == cli.EXIT_OK
    assert "**Verdict: meets**" in capsys.readouterr().out
    assert cli.main([*argv, "--known-issues", str(tmp_path / "missing")]) == cli.EXIT_CONFIG
    assert "README.md" in capsys.readouterr().err
    (results / "junit.xml").write_text(JUNIT.replace("[x-2]", "[y-1]"), encoding="utf-8")
    assert cli.main([*argv, "--known-issues", str(known_issues)]) == cli.EXIT_TESTS_FAILED
    (results / "junit.xml").write_text("<testsuites>", encoding="utf-8")
    assert cli.main([*argv, "--known-issues", str(known_issues)]) == cli.EXIT_CONFIG
    assert capsys.readouterr().err.startswith(f"error: {results}: ")


@pytest.mark.parametrize(
    ("name", "content"),
    [("run.json", "{"), ("junit.xml", b"\xff")],
)
def test_read_refuses_malformed_files_in_one_line(known_issues, results, name, content):
    target = results / name
    if isinstance(content, bytes):
        target.write_bytes(content)
    else:
        target.write_text(content, encoding="utf-8")
    with pytest.raises(InputError, match=str(results)):
        release_criteria.read([str(results)], results.parent, known_issues)


ACCEPTED_LINE = "Kees, 2026-12-24, 1.0.0: the trigger needs a database outage"


def test_issue_file_reads_the_accepted_field_and_refuses_a_wrong_one(known_issues):
    path = known_issues / "issues" / "y-1-a.md"
    path.write_text(f"<!--\naccepted: {ACCEPTED_LINE}\n-->\n# title\n", encoding="utf-8")
    assert read_index(known_issues).issues["y-1"].accepted == ACCEPTED_LINE
    path.write_text("<!--\naccepted: Kees: known risk\n-->\n", encoding="utf-8")
    with pytest.raises(ValueError, match="is not '<who>, <YYYY-MM-DD>, <release>: <reason>'"):
        read_index(known_issues)


def test_an_accepted_blokkerend_is_reported_not_counted_for_its_release_only():
    accepted = Issue("y-1", "Critical", "Needs triage", "component b", "title", "-", accepted=ACCEPTED_LINE)
    index = _index(accepted)
    result = assess([_run({"y-1": [True]})], index)
    assert (result.count("Blokkerend"), [issue.id for issue in result.accepted]) == (0, ["y-1"])
    assert result.verdict == MEETS_WITH_RISKS
    assert f"- Blokkerend y-1: {ACCEPTED_LINE}" in render_text([_run({})], result)
    assert assess([_run({"y-1": [True]}, chart="1.0.1")], index).verdict == FAILS
