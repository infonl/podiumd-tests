"""The Flows section of report.html: per flow of the run its diagram and the outcome of its tests."""

from __future__ import annotations

from html import escape
from typing import TYPE_CHECKING

import pytest

from podiumd_tests.flows import FLOWS
from podiumd_tests.flows import flows_of
from podiumd_tests.flows import mermaid
from podiumd_tests.flows import node_id
from podiumd_tests.flows import nodes

if TYPE_CHECKING:
    from collections.abc import MutableSequence
    from collections.abc import Sequence

# A test's outcome is the worst of its phases; pytest-html styles these names.
OUTCOMES = ("passed", "skipped", "xfailed", "xpassed", "failed")
# Node fill per flow outcome: red when a test failed, green when one passed, else grey.
FILLS = {"failed": "#f8d7da", "passed": "#d4edda", "other": "#e2e3e5"}
# Offline, the diagram stays its Mermaid source.
MERMAID_SCRIPT = (
    '<script src="https://cdn.jsdelivr.net/npm/mermaid@11.4.1/dist/mermaid.min.js"></script>'
    "<script>if (window.mermaid) mermaid.initialize({startOnLoad: true});</script>"
)


def outcome(report: pytest.TestReport) -> str:
    """Return one phase's outcome, in the names of OUTCOMES."""
    if report.failed:
        return "failed"
    if hasattr(report, "wasxfail"):
        return "xfailed" if report.skipped else "xpassed"
    if report.skipped:
        return "skipped"
    return "passed" if report.when == "call" else ""


class FlowResults:
    """pytest plugin: records the outcome of each test of a flow and adds the section to report.html."""

    def __init__(self) -> None:
        self.flows: dict[str, set[str]] = {}
        self.outcomes: dict[str, str] = {}

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        """Record a phase of a test that has a flow marker."""
        names = [str(value) for name, value in report.user_properties if name == "flow"]
        if not names:
            return
        for name in names:
            self.flows.setdefault(name, set()).add(report.nodeid)
        found = outcome(report)
        known = self.outcomes.get(report.nodeid, "")
        if found and (not known or OUTCOMES.index(found) > OUTCOMES.index(known)):
            self.outcomes[report.nodeid] = found

    @pytest.hookimpl(optionalhook=True)
    def pytest_html_results_summary(self, postfix: MutableSequence[str]) -> None:
        """Append the section below the summary."""
        section = self.html()
        if section:
            postfix.append(section)

    def html(self) -> str:
        """Return the section, or "" when no test of the run follows a flow."""
        names = [name for name in FLOWS if name in self.flows]
        if not names:
            return ""
        sections = "".join(self._section(name) for name in names)
        intro = "<p>Per chain across components: its diagram and its tests in this run.</p>"
        return f"<h2>Flows</h2>{intro}{sections}{MERMAID_SCRIPT}"

    def _section(self, name: str) -> str:
        flow = FLOWS[name]
        tests = sorted(self.flows[name])
        found = [self.outcomes.get(test, "") for test in tests]
        counts = ", ".join(
            f"<span class={each!r}>{found.count(each)} {each}</span>" for each in OUTCOMES if each in found
        )
        state = _state(found)
        ids = ",".join(node_id(node) for node in nodes(flow))
        diagram = [*mermaid(flow), f"    classDef state fill:{FILLS[state]}", f"    class {ids} state"]
        rows = "".join(
            f"<li><span class={each!r}>{each or 'not run'}</span> {escape(test)}</li>"
            for test, each in zip(tests, found, strict=True)
        )
        return (
            f"<h3>{escape(flow.title)} ({counts})</h3>"
            f'<pre class="mermaid">{escape(chr(10).join(diagram))}</pre>'
            f"<details><summary>{len(tests)} tests</summary><ul>{rows}</ul></details>"
        )


def _state(found: Sequence[str]) -> str:
    if "failed" in found:
        return "failed"
    return "passed" if "passed" in found else "other"


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Record each test's flows in its reports, which the xdist workers send to the controller."""
    for item in items:
        item.user_properties += [("flow", name) for name in flows_of(item)]


def pytest_configure(config: pytest.Config) -> None:
    """Add the section to report.html; the xdist controller writes it, not the workers."""
    if config.getoption("htmlpath", None) and not hasattr(config, "workerinput"):
        config.pluginmanager.register(FlowResults(), "podiumd-flows")
