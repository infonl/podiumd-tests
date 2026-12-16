"""Unit tests for run directories, junit parsing and result files."""

import json

from datetime import UTC
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from xml.etree import ElementTree as ET  # nosec B405

from podiumd_tests import results
from podiumd_tests.credentials import Redactor
from podiumd_tests.results import Counts
from podiumd_tests.results import Details
from podiumd_tests.results import Entry
from podiumd_tests.results import LocalDirSink
from podiumd_tests.results import RunInfo
from podiumd_tests.results import annotate_junit
from podiumd_tests.results import defect_outcomes
from podiumd_tests.results import issue_key
from podiumd_tests.results import known_defects
from podiumd_tests.results import parse_junit
from podiumd_tests.results import run_dir
from podiumd_tests.results import run_tag
from podiumd_tests.results import runner_details
from podiumd_tests.results import summary_markdown
from podiumd_tests.results import write_run

JUNIT = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest">
  <testcase classname="tests.smoke.test_up" name="test_ok">
    <properties><property name="report" value="| a |&#10;| 1 |"/></properties></testcase>
  <testcase classname="tests.smoke.test_up" name="test_bad">
    <properties><property name="check_env" value="wiring"/><property name="fix" value="fix it"/></properties>
    <failure message="assert 500 == 200&#10;more"/></testcase>
  <testcase classname="tests.smoke.test_up" name="test_err"><error message="fixture failed"/></testcase>
  <testcase classname="tests.smoke.test_up" name="test_skip"><skipped type="pytest.skip" message="requires: oab"/></testcase>
  <testcase classname="tests.smoke.test_up" name="test_known">
    <properties><property name="source" value="TA regression/1-x.spec.ts: why"/></properties>
    <skipped type="pytest.xfail" message="TICKET-1"/></testcase>
  <testcase classname="tests.smoke.test_up" name="test_fixed">
    <properties><property name="xpass" value="TICKET-2"/></properties></testcase>
</testsuite></testsuites>
"""


def test_run_dir_uses_utc_month_partition_and_underscores():
    started = datetime(2026, 10, 1, 1, 30, 5, tzinfo=timezone(timedelta(hours=2)))
    assert run_dir(started, "ontw-icat", "smoke", "a1b2c3") == "2026-09/20260930-233005_ontw-icat_smoke_a1b2c3"


def test_parse_junit_counts_every_outcome():
    counts, details = parse_junit(JUNIT)
    found = (counts.passed, counts.failed, counts.errors, counts.skipped, counts.xfailed, counts.xpassed)
    assert (*found, counts.total) == (1, 1, 1, 1, 1, 1, 6)
    assert [f.message for f in details.failures] == ["assert 500 == 200", "fixture failed"]
    assert details.failures[0].test_id == "tests.smoke.test_up::test_bad"
    assert [(f.group, f.fix) for f in details.failures] == [("wiring", "fix it"), ("", "")]
    assert [(e.test_id, e.message) for e in details.xpassed] == [("tests.smoke.test_up::test_fixed", "TICKET-2")]
    assert [e.message for e in details.xfailed + details.skipped] == ["TICKET-1", "requires: oab"]
    assert details.xfailed[0].sources == ["TA regression/1-x.spec.ts: why"]
    assert details.reports == [("tests.smoke.test_up::test_ok", "| a |\n| 1 |")]


def test_annotated_junit_names_reason_scenario_source_and_fix_in_system_out_and_parses_the_same():
    scenario = '<property name="scenario" value="Given x&#10;Then y"/>'
    annotated = annotate_junit(JUNIT.replace('<property name="check_env"', f'{scenario}<property name="check_env"'))
    outs = {case.get("name"): case.findtext("system-out") for case in ET.fromstring(annotated).iter("testcase")}  # noqa: S314
    assert outs == {
        "test_ok": None,
        "test_bad": "scenario:\nGiven x\nThen y\ncheck-env: wiring; fix: fix it",
        "test_err": None,
        "test_skip": "skipped: requires: oab",
        "test_known": "known defect: TICKET-1\nsource: TA regression/1-x.spec.ts: why",
        "test_fixed": "known defect did not show: TICKET-2",
    }
    assert 'message="known defect: TICKET-1"' in annotated
    assert 'message="known defect: known defect' not in annotate_junit(annotated)
    assert parse_junit(annotated)[1].xfailed == parse_junit(JUNIT)[1].xfailed


def test_executed_junit_holds_only_the_tests_that_ran(tmp_path):
    junit = tmp_path / "junit.xml"
    junit.write_text(JUNIT, encoding="utf-8")
    results.write_viewer_junit(junit)
    assert "known defect: TICKET-1" in junit.read_text(encoding="utf-8")
    suite = ET.fromstring((tmp_path / results.EXECUTED_JUNIT).read_text(encoding="utf-8")).find("testsuite")  # noqa: S314
    assert suite is not None
    names = [case.get("name") for case in suite.iter("testcase")]
    assert names == ["test_ok", "test_bad", "test_err", "test_fixed"]
    assert (suite.get("tests"), suite.get("skipped")) == ("4", "0")


def test_known_defects_lists_reports_whose_defect_did_not_show_first():
    details = Details(
        xfailed=[
            Entry("t1", "[open-zaak-1] Open Zaak answers 500"),
            Entry("t2", "[kiss-1] KISS 500"),
            Entry("t3", "[kiss-1] KISS 500"),
            Entry("t4", "untagged reason"),
        ],
        xpassed=[Entry("t5", "[kiss-1] KISS 500")],
        failures=[Entry("t6", "[XPASS(strict)] [zac-4] ZAC unready"), Entry("t7", "assert 500 == 200")],
    )
    assert known_defects(details) == [
        "| kiss-1 | **did not show in 1 of 3 tests** | 3 |",
        "| zac-4 | **did not show** | 1 |",
        "| no report id | still fails | 1 |",
        "| open-zaak-1 | still fails | 1 |",
    ]
    assert known_defects(Details()) == []


def test_defect_outcomes_counts_only_xfails_as_shown():
    details = Details(
        xfailed=[Entry("t1", "[x-4] symptom")],
        xpassed=[Entry("t2", "[x-4] symptom")],
        failures=[Entry("t3", "[XPASS(strict)] no id"), Entry("t4", "[x-5] a plain failure")],
    )
    assert defect_outcomes(details) == {"x-4": [True, False], "no report id": [False]}


def test_known_issues_sort_by_their_number():
    assert sorted(["open-zaak-10", "open-zaak-2", "kiss-1"], key=issue_key) == [
        "kiss-1",
        "open-zaak-2",
        "open-zaak-10",
    ]


def test_write_run_redacts_secrets(tmp_path):
    redactor = Redactor()
    redactor.add("super-secret-token")
    info = RunInfo(
        run_id="a1b2c3",
        env="kees00",
        tier="smoke",
        started=datetime.now(UTC).isoformat(),
        finished=datetime.now(UTC).isoformat(),
        exit_code=1,
        selection=["--token=super-secret-token"],
        suite_commit="abc1234",
        runner={"name": "azure test-agent1", "os": "Linux", "public_ip": "203.0.113.7"},
    )
    counts, details = parse_junit(JUNIT)
    info.counts = counts
    info.versions = {"ita": "3.3.4"}
    info.build = {"podiumd": "4.10.0", "command": "deploy --full"}
    details.disruptions = ["pod openzaak-0 restarted"]
    write_run(LocalDirSink(tmp_path), "2026-10/run", info, details, redactor)
    run_json = (tmp_path / "2026-10/run/run.json").read_text()
    summary = (tmp_path / "2026-10/run/summary.md").read_text()
    assert "super-secret-token" not in run_json + summary
    assert json.loads(run_json)["counts"]["failed"] == 1
    assert "| 1 | 1 | 1 | 1 | 1 | 1 | 6 |" in summary
    assert "- Component versions: ita 3.3.4" in summary
    assert "- Runner: name azure test-agent1, os Linux, public_ip 203.0.113.7" in summary
    assert json.loads(run_json)["runner"]["name"] == "azure test-agent1"
    assert "- Deployed build: command deploy --full; podiumd 4.10.0" in summary
    assert "- TICKET-2 (1): `tests.smoke.test_up::test_fixed`" in summary
    assert "| no report id | **did not show in 1 of 2 tests** | 2 |" in summary
    assert "- requires: oab (1): `tests.smoke.test_up::test_skip`" in summary
    assert "## Pods replaced or restarted during the run\n\n- pod openzaak-0 restarted" in summary
    assert "## Report of `tests.smoke.test_up::test_ok`\n\n| a |\n| 1 |\n" in summary


def test_summary_table_puts_each_count_under_its_header():
    info = RunInfo("r", "e", "smoke", "s", "f", 0, [], "c")
    info.counts = Counts(passed=1, failed=2, errors=3, skipped=4, xfailed=5, xpassed=6, total=21)
    summary = summary_markdown(info, Details())
    assert (
        "| Passed | Failed | Errors | Skipped | XFailed | XPassed | Total |\n|---|---|---|---|---|---|---|\n" in summary
    )
    assert "| 1 | 2 | 3 | 4 | 5 | 6 | 21 |" in summary


def test_run_tag_marks_resources_of_a_run():
    assert run_tag("a1b2c3") == "ptest-a1b2c3"


def test_summary_lists_the_sources_of_known_defect_tests():
    details = Details(xfailed=[Entry("t1", "[kiss-1] KISS 500", ["TA regression/1-x.spec.ts: why"])])
    info = RunInfo("r", "e", "full", "s", "f", 0, [], "c")
    assert "- `t1`: TA regression/1-x.spec.ts: why" in summary_markdown(info, details)


def test_summary_shows_the_scenarios_of_failed_tests():
    details = Details(failures=[Entry("t1", "boom", [], "Given a\nWhen b\nThen c"), Entry("t2", "boom")])
    info = RunInfo("r", "e", "full", "s", "f", 1, [], "c")
    summary = summary_markdown(info, details)
    assert "## Scenarios of the failed tests\n\n`t1`\n\n```gherkin\nGiven a\nWhen b\nThen c\n```\n" in summary
    assert "`t2`\n\n```gherkin" not in summary


def test_runner_details_name_the_agent_and_leave_out_addresses_not_found(monkeypatch):
    monkeypatch.setattr("socket.gethostname", lambda: "laptop")
    agent = {"TF_BUILD": "True", "AGENT_NAME": "test-agent1"}
    azure = runner_details("https://127.0.0.1/", agent, lambda: " 203.0.113.7\n")
    assert azure["name"] == "azure test-agent1"
    assert (azure["local_ip"], azure["public_ip"]) == ("127.0.0.1", "203.0.113.7")
    assert azure["python"].startswith("3.")
    local = runner_details("https://host.invalid./", {}, lambda: "<html>blocked</html>")
    assert local["name"] == "local laptop"
    assert "local_ip" not in local
    assert "public_ip" not in local


def test_summary_ends_with_every_test_and_its_result():
    _counts, details = parse_junit(JUNIT)
    lines = summary_markdown(RunInfo("r", "e", "full", "s", "f", 0, [], "c"), details).splitlines()
    table = lines[lines.index("## All tests") + 4 :]
    assert len(table) == len(details.tests) == JUNIT.count("<testcase")
    assert {row.split(" | ")[1] for row in table} >= {"passed", "failed", "skipped", "known defect"}
    assert all(row.count("|") == 4 for row in table)
