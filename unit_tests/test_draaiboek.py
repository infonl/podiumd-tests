"""Unit tests for the draaiboek coverage report."""

import yaml

from podiumd_tests import draaiboek
from podiumd_tests.draaiboek import marked
from podiumd_tests.draaiboek import report_row
from podiumd_tests.draaiboek import uncovered


def test_tc_markers_of_functions_and_modules_are_found(tmp_path):
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_x.py").write_text(
        'import pytest\npytestmark = [pytest.mark.ui, pytest.mark.tc("OF-001")]\n\n'
        '@pytest.mark.tc("OF-002", "OF-003")\ndef test_a():\n    pass\n\ndef test_b():\n    pass\n\n'
        '@pytest.mark.parametrize("x", [pytest.param(1, marks=pytest.mark.tc("OF-004"))])\ndef test_c(x):\n    pass\n',
        encoding="utf-8",
    )
    found = marked(tests)
    assert found["OF-001"] == {"tests/test_x.py::test_a", "tests/test_x.py::test_b", "tests/test_x.py::test_c"}
    assert found["OF-003"] == {"tests/test_x.py::test_a"}
    assert found["OF-004"] == {"tests/test_x.py::test_c"}


def test_uncovered_reads_the_draaiboek_reasons():
    reasons = uncovered()
    assert reasons["OI-022"] == reasons["KI-021"] == ("out of scope", "eSuite, outside PodiumD")
    assert "ARCH-011" not in reasons


def test_a_reason_makes_an_uncovered_case_out_of_scope_but_never_hides_a_test():
    case = {"test_id": "OF-066", "klasse": "A", "sub": "Verwijderen", "proces": ""}
    assert (
        report_row(case, set(), ("out of scope", "unclear"))[1]
        == "| OF-066 | A | out of scope | Verwijderen | unclear |"
    )
    assert report_row(case, set())[0] == "not covered"
    assert report_row(case, {"tests/test_x.py::test_a"}, ("out of scope", "unclear"))[1] == (
        "| OF-066 | A | covered | Verwijderen | `test_a` |"
    )


def test_main_writes_the_report_with_totals_per_class(tmp_path, monkeypatch, capsys):
    ta = tmp_path / "ta"
    (ta / "test-catalog").mkdir(parents=True)
    case = {"sub": "Zaak | aanmaken", "proces": ""}
    cases = [
        {**case, "test_id": "ZAC-1", "klasse": "A"},
        {**case, "test_id": "ZAC-2", "klasse": "A"},
        {**case, "test_id": "ZAC-3", "klasse": "C"},
    ]
    (ta / "test-catalog" / "cases.yaml").write_text(yaml.safe_dump({"cases": cases}), encoding="utf-8")
    repo = tmp_path / "repo"
    (repo / "docs").mkdir(parents=True)
    (repo / "tests").mkdir()
    (repo / "tests" / "test_x.py").write_text(
        'import pytest\n\n@pytest.mark.tc("ZAC-1")\ndef test_a():\n    pass\n', encoding="utf-8"
    )
    monkeypatch.setattr(draaiboek, "REPO_ROOT", repo)
    monkeypatch.setattr(draaiboek, "uncovered", dict)
    draaiboek.main(ta)
    report = (repo / "docs" / "draaiboek-coverage.md").read_text(encoding="utf-8")
    assert "| A | 1 | 0 | 1 | 0 |" in report
    assert "| C | 0 | 0 | 0 | 1 |" in report
    assert "| ZAC-1 | A | covered | Zaak / aanmaken | `test_a` |" in report
    assert capsys.readouterr().out.strip() == str(repo / "docs" / "draaiboek-coverage.md")


def test_a_waiting_case_is_blocked_until_a_test_is_marked_with_it():
    case = {"test_id": "OI-042", "klasse": "A", "sub": "document notificatie", "proces": ""}
    state, row = report_row(case, set(), ("blocked", "no subscription"))
    assert (state, row.endswith("| no subscription |")) == ("blocked", True)
    assert report_row(case, {"tests/test_x.py::test_a"}, ("blocked", "no subscription"))[0] == "covered"


def test_uncovered_reads_the_waiting_cases_as_blocked(tmp_path, monkeypatch):
    waiting = "## Draaiboek, waiting\n\n| Cases | Reason |\n|---|---|\n| OI-042, OI-043 | no subscription |\n"
    (tmp_path / "MIGRATION.md").write_text(waiting, encoding="utf-8")
    monkeypatch.setattr(draaiboek, "REPO_ROOT", tmp_path)
    assert uncovered()["OI-043"] == ("blocked", "no subscription")
