"""Open Formulieren's admin side: its JavaScript bundle renders, and its own checks find no broken forms."""

from __future__ import annotations

from typing import TYPE_CHECKING
from typing import cast

import pytest

from playwright.sync_api import expect

from podiumd_tests.auth.django_admin import superuser_login
from podiumd_tests.browser import share_cookies
from podiumd_tests.defects import expect_environment_issue
from podiumd_tests.defects import symptom
from podiumd_tests.django_snippets import run_snippet

if TYPE_CHECKING:
    from collections.abc import Callable

    from playwright.sync_api import Page

    from podiumd_tests.environment import Environment

pytestmark = [pytest.mark.component, pytest.mark.requires("openformulieren")]

# Admin pages that load the bundle; it renders a marker element with this test id (js/components/admin/e2e-marker.js).
BUNDLE_PAGES = ("/admin/forms/form/add/", "/admin/forms/formdefinition/add/", "/admin/config/globalconfiguration/")
MARKER = "e2e-test-id"


@pytest.mark.ui
@pytest.mark.parametrize("path", BUNDLE_PAGES)
@pytest.mark.source(
    "upstream open-formulieren/open-forms src/openforms/tests/e2e/test_admin_js.py",
    "Admin pages that include the Webpack admin JS bundle do not crash: the bundle renders its e2e marker.",
)
@pytest.mark.scenario("""
    Given a beheerder is logged in to the Open Formulieren admin
    When the beheerder opens an admin page that uses the admin's JavaScript
    Then the admin's JavaScript renders on the page
""")
def test_admin_page_renders_its_javascript_bundle(
    page: Page, podiumd_env: Environment, need_bootstrap: Callable[..., None], path: str
) -> None:
    """The superuser opens the page and the bundle's marker renders: static files, CSP and the bundle itself work."""
    http, _, _ = superuser_login(podiumd_env, need_bootstrap, "openformulieren")
    share_cookies(http, page)
    page.goto(podiumd_env.profile.urls["openformulieren"] + path)
    expect(page.get_by_test_id(MARKER)).to_have_count(1)


@pytest.mark.requires("cluster")
@pytest.mark.source(
    "upstream open-formulieren/open-forms bin/report_component_problems.py",
    "Reports form definitions with broken components (null defaults, bad minDate, bad translations) before an upgrade.",
)
@pytest.mark.scenario("""
    Given the active forms in Open Formulieren
    When Open Formulieren's own checks of its forms run
    Then no check finds a broken form definition or form logic
    And the run's report lists what to review before an upgrade of Open Formulieren
""")
@pytest.mark.check_env("configuration", "repair the named form definitions or logic in the Open Formulieren admin")
def test_open_formulieren_finds_no_broken_forms(
    request: pytest.FixtureRequest, podiumd_env: Environment, report_property: Callable[[str, object], None]
) -> None:
    """Open Formulieren's bin/report_*.py checks find no broken live form; their upgrade reviews go to the report."""
    results = cast(
        "dict[str, dict[str, str]]",
        run_snippet(podiumd_env.kube, podiumd_env.deployment_for("openformulieren"), "openformulieren_reports", {}),
    )
    for name, output in results["review"].items():
        report_property("report", f"Review before an upgrade of Open Formulieren ({name}):\n\n```\n{output}\n```")
    expect_environment_issue(request, podiumd_env, "externalspodiumd-7", "a form definition with a blank radio option")
    with symptom():
        assert not results["defects"], results["defects"]
