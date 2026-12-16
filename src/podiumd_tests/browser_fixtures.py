"""pytest-playwright's own fixtures, extended for every test of a run, also those of --extra-tests outside tests/.

Registered after pytest-playwright (tests/conftest.py's pytest_plugins), so these wrap its fixtures.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from typing import cast

import pytest

from podiumd_tests.browser import context_args
from podiumd_tests.browser import guard_navigation
from podiumd_tests.browser import launch_args

if TYPE_CHECKING:
    from playwright.sync_api import Page

    from podiumd_tests.environment import Environment


@pytest.fixture(scope="session", name="browser_type_launch_args")
def fixture_launch_args(browser_type_launch_args: dict[str, object], podiumd_env: Environment) -> dict[str, object]:
    """Chromium reaches the profile hosts as the HTTP sessions do."""
    args = [*cast("list[str]", browser_type_launch_args.get("args") or []), *launch_args(podiumd_env)]
    return {**browser_type_launch_args, "args": args}


@pytest.fixture(scope="session", name="browser_context_args")
def fixture_context_args(browser_context_args: dict[str, object], podiumd_env: Environment) -> dict[str, object]:
    """Every page starts with the profile's TLS settings, in Dutch."""
    return {**browser_context_args, **context_args(podiumd_env), "locale": "nl-NL"}


@pytest.fixture(name="page")
def fixture_navigation_guard(page: Page) -> Page:
    """pytest-playwright's page; a host network change does not abort its goto or reload."""
    return guard_navigation(page)
