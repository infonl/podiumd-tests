"""Write docs/draaiboek-coverage.md: which podiumd-tests test covers each case of the PodiumD test draaiboek.

The draaiboek is TA's test-catalog/cases.yaml (the Excel "Testscript PodiumD 4.6", 546 cases, class
A automatable, B with a mock, C manual, N placeholder). A test names the cases it asserts with
@pytest.mark.tc("OF-001"); MIGRATION.md lists the cases no test covers on purpose or yet.
Run: python -m podiumd_tests.draaiboek <path to TA test-automation>.
"""

from __future__ import annotations

import ast
import re
import sys

from collections import Counter
from collections import defaultdict
from pathlib import Path
from typing import TYPE_CHECKING

import yaml

from podiumd_tests.config import REPO_ROOT

if TYPE_CHECKING:
    from collections.abc import Mapping

# (status, why) of a case no test covers; empty for any other case.
Reason = tuple[str, str]
NO_REASON: Reason = ("", "")
REASON_ROW = re.compile(r"^\| ([A-Z]+-\d+(?:, [A-Z]+-\d+)*) \| (.*) \|$")


def _section(name: str) -> list[str]:
    """Return the lines of a MIGRATION.md section."""
    lines: list[str] = []
    current = ""
    for line in (REPO_ROOT / "MIGRATION.md").read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            current = line[3:].strip()
        elif current == name:
            lines.append(line)
    return lines


def uncovered() -> dict[str, Reason]:
    """Case id -> (status, reason) of a case no test shows: MIGRATION.md's sections Draaiboek and Draaiboek, waiting."""
    found: dict[str, Reason] = {}
    for section, state in (("Draaiboek", "out of scope"), ("Draaiboek, waiting", "blocked")):
        for match in filter(None, (REASON_ROW.match(line) for line in _section(section))):
            found.update(dict.fromkeys(match[1].split(", "), (state, match[2])))
    return found


def _tc_ids(node: ast.AST) -> list[str]:
    """Return the case ids of a pytest.mark.tc(...) call, or none for any other expression."""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "tc":
        return [arg.value for arg in node.args if isinstance(arg, ast.Constant) and isinstance(arg.value, str)]
    return []


def marked(tests: Path) -> dict[str, set[str]]:
    """Case id -> the tests ("path::function") marked with @pytest.mark.tc for it (also through pytestmark)."""
    found: dict[str, set[str]] = defaultdict(set)
    for path in sorted(tests.rglob("test_*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        module_ids = _module_ids(tree)
        functions = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name.startswith("test_")]
        for function in functions:
            for case in module_ids + _function_ids(function):
                found[case].add(f"{path.relative_to(tests.parent).as_posix()}::{function.name}")
    return found


def _module_ids(tree: ast.Module) -> list[str]:
    """Return the case ids of the module's pytestmark."""
    ids: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.Assign) and _is_pytestmark_assignment(node):
            values = node.value.elts if isinstance(node.value, ast.List) else [node.value]
            ids += [case for value in values for case in _tc_ids(value)]
    return ids


def _is_pytestmark_assignment(node: ast.Assign) -> bool:
    return any(getattr(target, "id", "") == "pytestmark" for target in node.targets)


def _function_ids(function: ast.FunctionDef) -> list[str]:
    """Return the case ids of the test's decorators, also the marks of pytest.param(...) in a parametrize decorator."""
    decorator_nodes = [node for decorator in function.decorator_list for node in ast.walk(decorator)]
    return [case for node in decorator_nodes for case in _tc_ids(node)]


def report_row(case: Mapping[str, object], own: set[str], reason: Reason = NO_REASON) -> tuple[str, str]:
    """Return the case's status and its report row; reason from `uncovered`."""
    names = sorted(test.split("::")[1] for test in own)
    if names:
        state, where = "covered", ", ".join(f"`{name}`" for name in names)
    elif reason[0]:
        state, where = reason
    else:
        state = "not covered" if case["klasse"] in {"A", "B"} else "out of scope"
        where = ""
    description = str(case["sub"] or case["proces"])
    text = re.sub(r"\s+", " ", description)
    text = text.replace("|", "/").replace("<", "&lt;")[:110]
    return state, f"| {case['test_id']} | {case['klasse']} | {state} | {text} | {where} |"


def main(ta: Path) -> None:
    """Write the report."""
    catalog = yaml.safe_load((ta / "test-catalog" / "cases.yaml").read_text(encoding="utf-8"))
    reasons = uncovered()
    tests = marked(REPO_ROOT / "tests")
    rows: list[str] = []
    totals: dict[str, Counter[str]] = defaultdict(Counter)
    for case in catalog["cases"]:
        case_id = case["test_id"]
        reason = reasons.get(case_id, NO_REASON)
        state, row = report_row(case, tests.get(case_id, set()), reason)
        totals[case["klasse"]][state] += 1
        rows.append(row)
    states = ("covered", "blocked", "not covered", "out of scope")
    summary = [f"| Class | {' | '.join(states)} |", f"|---|{'---|' * len(states)}"]
    for klasse in sorted(totals):
        counts = " | ".join(str(totals[klasse][column]) for column in states)
        summary.append(f"| {klasse} | {counts} |")
    out = REPO_ROOT / "docs" / "draaiboek-coverage.md"
    out.write_text(
        "# Draaiboek coverage\n\n"
        "Generated by `python -m podiumd_tests.draaiboek` from TA's test-catalog (draaiboek PodiumD 4.6, "
        "546 cases), `MIGRATION.md` and the tests' `@pytest.mark.tc` markers. Class A: automatable, B: with a "
        "mock, C: manual, N: placeholder. A case is covered when a test that asserts it is marked with it. "
        "Why an A or B case "
        "is out of scope: `MIGRATION.md`, section Draaiboek; what a blocked case waits for: its section "
        "Draaiboek, waiting.\n\n"
        + "\n".join(summary)
        + "\n\n| Case | Class | Status | Draaiboek | podiumd-tests |\n|---|---|---|---|---|\n"
        + "\n".join(rows)
        + "\n",
        encoding="utf-8",
    )
    print(out)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
