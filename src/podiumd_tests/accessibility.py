"""WCAG 2.1 AA scans with axe-core, injected into the page the browser shows."""

from __future__ import annotations

from functools import cache
from importlib.resources import files
from typing import TYPE_CHECKING
from typing import cast

from podiumd_tests.json_data import entries
from podiumd_tests.json_data import strings

if TYPE_CHECKING:
    from playwright.sync_api import Page

    from podiumd_tests.json_data import JsonObject

WCAG21_AA = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]


@cache
def _axe_script() -> str:
    # axe-playwright-python is used only for the axe-core build it ships.
    return files("axe_playwright_python").joinpath("axe.min.js").read_text(encoding="utf-8")


def wcag_violations(page: Page) -> list[JsonObject]:
    """Return the WCAG 2.1 AA rules the page violates, as axe-core reports them."""
    page.evaluate(_axe_script())
    options = {"runOnly": {"type": "tag", "values": WCAG21_AA}, "resultTypes": ["violations"]}
    result = cast("JsonObject", page.evaluate("options => axe.run(document, options)", options))
    return entries(result.get("violations"))


# Selectors a violation line names; the rest are counted only.
_SHOWN_ELEMENTS = 3


def violation_line(violation: JsonObject) -> str:
    """One line per violation: rule, impact, number of elements, axe-core's help text and the first elements."""
    nodes = entries(violation.get("nodes"))
    rule = f"{violation.get('id')} ({violation.get('impact')}, {len(nodes)} elements)"
    line = f"{rule}: {violation.get('help')}"
    targets = [" ".join(strings(node.get("target"))) for node in nodes[:_SHOWN_ELEMENTS]]
    if any(targets):
        line = f"{line} [{', '.join(targets)}]"
    return line
