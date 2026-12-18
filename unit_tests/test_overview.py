"""Unit tests for the test overview."""

from podiumd_tests import overview
from podiumd_tests.flows import Flow
from podiumd_tests.overview import Case

SCENARIO = "Given a zaak\nWhen it gets a status\nThen OMC mails"
FLOW = Flow(
    "A zaak informs",
    (("openzaak", "omc"), ("omc", "notify")),
    "tests/integration/test_omc.py::test_a",
)


def _case(
    *,
    tier="component",
    area="zac",
    function="test_zac.py::test_a",
    origins=("podiumd-tests",),
    known_issues=(),
    scenario=SCENARIO,
    destructive=False,
    module="",
    core=False,
    flows=(),
    requires=(),
):
    return Case(
        tier,
        area,
        function,
        origins,
        known_issues,
        scenario,
        destructive,
        module=module,
        doc="OMC mails | texts.",
        core=core,
        flows=flows,
        requires=frozenset(requires),
    )


def _flow_case(function="test_omc.py::test_a", *, requires=("openzaak", "omc"), known_issues=(), destructive=False):
    return _case(
        tier="integration",
        area="omc",
        function=function,
        known_issues=known_issues,
        destructive=destructive,
        module="tests/integration/test_omc.py",
        flows=("zaak",),
        requires=requires,
    )


def test_area_is_the_directory_under_the_tier_or_the_module():
    assert overview.area_of(("tests", "component", "zac", "test_zac_zaak.py")) == "zac"
    assert overview.area_of(("tests", "smoke", "test_api_health.py")) == "api_health"


def test_render_counts_cases_scenarios_and_expected_failures():
    cases = [
        _case(),
        _case(function="test_zac.py::test_b", known_issues=("zac-10",)),
        _case(function="test_zac.py::test_b"),
        _case(tier="smoke", area="api_health", function="test_api_health.py::test_c", origins=()),
        _case(function="test_zac.py::test_d", destructive=True, scenario=""),
    ]
    text = overview.render(cases, unit_tests=7, perf_endpoints=3)
    assert "| smoke | 1 | 1 | 0 |" in text
    assert "| component | 4 | 3 | 1 |" in text
    assert "| **full tier** | **4** | **3** | **1** |" in text
    assert "| **chaos tier** | **1** | **1** | **0** |" in text
    assert "| **test suite** | **5** | **4** | **1** |" in text
    assert "| zac-10 | 1 |" in text
    assert "| - | 1 |" in text
    assert "Unit tests (`unit_tests/`, functions): 7. Perf endpoints (`perf/runs.py`): 3." in text
    assert "Tests without a scenario: 1." in text


def test_unit_test_count_counts_test_functions(tmp_path):
    (tmp_path / "test_a.py").write_text(
        "def test_one():\n    pass\n\ndef helper():\n    pass\n\nclass X:\n    def test_two(self):\n        pass\n"
    )
    (tmp_path / "other.py").write_text("def test_ignored():\n    pass\n")
    assert overview.unit_test_count(tmp_path) == 2


def test_check_reports_an_out_of_date_overview(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(overview, "OUT", tmp_path / "test-overview.md")
    monkeypatch.setattr(overview, "FLOWS_OUT", tmp_path / "flows.md")
    monkeypatch.setattr(overview, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(overview, "FLOWS", {"zaak": FLOW})
    monkeypatch.setattr(overview, "collect", lambda: [_case(), _flow_case()])
    monkeypatch.setattr(overview, "unit_test_count", lambda _: 1)
    (tmp_path / "test-overview.md").write_text("old\n")
    assert overview.main(["--check"]) == 1
    assert capsys.readouterr().out.splitlines() == [
        "test-overview.md is out of date: run python -m podiumd_tests.overview",
        "flows.md is out of date: run python -m podiumd_tests.overview",
    ]
    assert overview.main([]) == 0
    assert overview.main(["--check"]) == 0


def test_main_fails_on_a_flow_without_tests(monkeypatch, capsys):
    monkeypatch.setattr(overview, "FLOWS", {"zaak": FLOW})
    monkeypatch.setattr(overview, "collect", lambda: [_case()])
    assert overview.main(["--check"]) == 1
    assert capsys.readouterr().out == "flow zaak: no test has its marker\n"


def test_run_tier_is_chaos_for_destructive_then_core_then_full():
    assert overview.run_tier(_case(destructive=True, core=True)) == "chaos"
    assert overview.run_tier(_case(core=True)) == "core"
    assert overview.run_tier(_case()) == "full"
    assert overview.run_tier(_case(tier="smoke")) == "core"


def test_flow_problems_name_a_missing_steps_test_and_an_unrequired_component(monkeypatch):
    monkeypatch.setattr(overview, "FLOWS", {"zaak": FLOW})
    assert overview.flow_problems([_flow_case()]) == []
    assert overview.flow_problems([_flow_case(function="test_omc.py::test_b", requires=("openzaak",))]) == [
        "flow zaak: its steps test tests/integration/test_omc.py::test_a is no test of the flow with a scenario",
        "flow zaak: hop node omc is a component that no test of the flow requires",
    ]


def test_flow_problems_name_a_marker_of_an_unknown_flow(monkeypatch):
    monkeypatch.setattr(overview, "FLOWS", {"zaak": FLOW})
    unknown = _case(module="tests/integration/test_x.py", flows=("onbekend",))
    assert overview.flow_problems([_flow_case(), unknown]) == [
        "tests/integration/test_x.py: flow 'onbekend' is no key of flows.FLOWS"
    ]


def test_render_flows_shows_the_chain_its_steps_and_tests(monkeypatch):
    monkeypatch.setattr(overview, "FLOWS", {"zaak": FLOW})
    cases = [
        _flow_case(known_issues=("omc-4",)),
        _flow_case(),
        _flow_case(function="test_omc.py::test_b", destructive=True),
        _case(tier="integration", function="test_omc.py::test_d", module="tests/integration/test_omc.py"),
        _case(tier="integration", function="test_mail.py::test_c", module="tests/integration/test_mail.py"),
    ]
    text = overview.render_flows(cases)
    assert "| A zaak informs | `zaak` | 2 | 3 |" in text
    assert 'Marker `flow("zaak")`. Passes: Open Zaak, OMC, Notify (mock server).' in text
    assert '    notify["Notify (mock server)"]\n    openzaak --> omc\n    omc --> notify\n```' in text
    assert "- Given a zaak\n- When it gets a status\n- Then OMC mails\n" in text
    link = "[test_omc.py::test_a](../tests/integration/test_omc.py)"
    assert f"| {link} | OMC mails \\| texts. | full | omc-4 |" in text
    assert "| chaos |  |" in text
    assert text.endswith(
        "## Integration modules without a test in a flow\n\n- [test_mail.py](../tests/integration/test_mail.py)\n"
    )


def test_flow_problems_name_a_hop_node_without_a_label(monkeypatch):
    flow = Flow("A zaak", (("openzaak", "onbekend"),), "tests/integration/test_omc.py::test_a")
    monkeypatch.setattr(overview, "FLOWS", {"zaak": flow})
    assert overview.flow_problems([_flow_case()]) == ["flow zaak: hop node onbekend has no label in flows.LABELS"]


def test_render_flows_names_each_tier_of_a_parametrized_test(monkeypatch):
    monkeypatch.setattr(overview, "FLOWS", {"zaak": FLOW})
    core = _case(
        tier="integration",
        function="test_omc.py::test_a",
        module="tests/integration/test_omc.py",
        core=True,
        flows=("zaak",),
        requires=("openzaak", "omc"),
    )
    assert "| core, full |  |" in overview.render_flows([core, _flow_case()])


def test_render_counts_each_component_in_every_tier():
    text = overview.render([_case(requires=("omc",)), _flow_case()], unit_tests=0, perf_endpoints=0)
    assert "| Component | component | integration | Tests | Scenarios |" in text
    assert "| omc | 1 | 1 | 2 | 2 |" in text
    assert "| openzaak | 0 | 1 | 1 | 1 |" in text
    assert "\n| zac |" not in text
