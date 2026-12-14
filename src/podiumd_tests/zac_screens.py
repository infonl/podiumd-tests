"""ZAC in a browser: the test admin's login."""

from __future__ import annotations

from typing import TYPE_CHECKING

from podiumd_tests.bootstrap.steps import ADMIN
from podiumd_tests.browser import redirect_login

if TYPE_CHECKING:
    import requests

    from playwright.sync_api import Page

    from podiumd_tests.environment import Environment


def admin_login(page: Page, env: Environment) -> requests.Session:
    """Log the test admin in to ZAC through Keycloak; returns browser_session(page, env)."""
    return redirect_login(page, env, env.profile.urls["zac"], ADMIN.username, env.credentials.get(ADMIN.store_key))
