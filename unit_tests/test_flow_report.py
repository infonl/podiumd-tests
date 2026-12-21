"""Unit tests for the Flows section of report.html."""

from typing import Literal

import pytest

from podiumd_tests import flow_report
from podiumd_tests.flow_report import FlowResults
from podiumd_tests.flow_report import outcome
from podiumd_tests.flows import FLOWS


def _report(
    when: Literal["setup", "call", "teardown"] = "call",
    result: Literal["passed", "failed", "skipped"] = "passed",
    *,
    flow: str | None = "formulier-zaak",
    nodeid: str = "tests/x.py::test_a",
    wasxfail: str | None = None,
) -> pytest.TestReport:
    properties = [("flow", flow)] if flow else []
    report = pytest.TestReport(nodeid, ("x.py", 1, "test_a"), {}, result, None, when, user_properties=properties)
    if wasxfail is not None:
        report.wasxfail = wasxfail
    return report


@pytest.mark.parametrize(
    ("when", "result", "wasxfail", "expected"),
    [
        ("call", "passed", None, "passed"),
        ("setup", "passed", None, ""),
        ("setup", "skipped", None, "skipped"),
        ("call", "failed", None, "failed"),
        ("teardown", "failed", None, "failed"),
        ("call", "skipped", "[zac-1] reason", "xfailed"),
        ("call", "passed", "[zac-1] reason", "xpassed"),
    ],
)
def test_outcome_names_the_phase_result(when, result, wasxfail, expected):
    assert outcome(_report(when, result, wasxfail=wasxfail)) == expected


def test_a_failed_teardown_outweighs_a_passed_call():
    results = FlowResults()
    for report in (_report("setup"), _report("call"), _report("teardown", "failed")):
        results.pytest_runtest_logreport(report)
    assert results.outcomes == {"tests/x.py::test_a": "failed"}


def test_tests_without_a_flow_add_no_section():
    results = FlowResults()
    results.pytest_runtest_logreport(_report(flow=None))
    postfix: list[str] = []
    results.pytest_html_results_summary(postfix)
    assert not postfix


def test_section_shows_the_diagram_coloured_by_outcome_and_the_tests():
    results = FlowResults()
    results.pytest_runtest_logreport(_report())
    results.pytest_runtest_logreport(_report(nodeid="tests/x.py::test_b", result="failed"))
    postfix: list[str] = []
    results.pytest_html_results_summary(postfix)
    section = "".join(postfix)
    assert f"<h3>{FLOWS['formulier-zaak'].title} (" in section
    assert "<span class='passed'>1 passed</span>, <span class='failed'>1 failed</span>" in section
    assert '<pre class="mermaid">flowchart LR' in section
    assert "classDef state fill:#f8d7da" in section
    assert "<span class='failed'>failed</span> tests/x.py::test_b" in section
    assert "mermaid.min.js" in section


def test_a_test_that_never_ran_a_phase_shows_as_not_run():
    results = FlowResults()
    results.pytest_runtest_logreport(_report("setup"))
    assert "<span class=''>not run</span> tests/x.py::test_a" in results.html()


def test_the_section_is_registered_on_the_controller_of_an_html_run(pytestconfig, monkeypatch):
    registered: list[str] = []
    monkeypatch.setattr(pytestconfig.pluginmanager, "register", lambda _plugin, name: registered.append(name))
    monkeypatch.setattr(pytestconfig.option, "htmlpath", "report.html", raising=False)
    monkeypatch.delattr(pytestconfig, "workerinput", raising=False)
    flow_report.pytest_configure(pytestconfig)
    assert registered == ["podiumd-flows"]
