"""The edge: Frank!Gateway (APISIX) responses and the Gateway API HTTPRoutes that serve the profile hosts."""

from __future__ import annotations

import re

from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import cast

from podiumd_tests.components import ZGW_CONSUMER_APPS
from podiumd_tests.json_data import entries
from podiumd_tests.json_data import section
from podiumd_tests.json_data import strings

if TYPE_CHECKING:
    from collections.abc import Sequence

    import requests

    from podiumd_tests.json_data import JsonObject


def is_no_route(response: requests.Response) -> bool:
    """Return True for APISIX's own 404 about a missing route: the request reached no upstream.

    A 404 from the upstream itself (e.g. an unknown KVK number) is not "no route".
    """
    if response.status_code != HTTPStatus.NOT_FOUND:
        return False
    try:
        body: object = response.json()
    except ValueError:
        return False
    message = cast("dict[str, object]", body).get("error_msg") if isinstance(body, dict) else None
    return isinstance(message, str) and re.search(r"route", message, re.IGNORECASE) is not None


# The paths of an admin that the edge's IP allowlist guards, per component: Django's and Keycloak's /admin/, and all of
# keycloak-admin and Grafana.
ADMIN_PATHS = {
    **dict.fromkeys(ZGW_CONSUMER_APPS, "/admin/"),
    "keycloak": "/admin/",
    "keycloak-admin": "/",
    "grafana": "/",
}


def _is_for_host(route: JsonObject, host: str) -> bool:
    """Return True when the HTTPRoute's hostnames take the host; a route without hostnames takes every host."""
    names = strings(section(route, "spec").get("hostnames"))
    wildcards = [name[1:] for name in names if name.startswith("*.")]
    return not names or host in names or any(host.endswith(suffix) for suffix in wildcards)


def _prefix_length(match: JsonObject, path: str) -> int | None:
    """Return how much of the path a rule match takes: the path's length for Exact, the prefix's for PathPrefix."""
    path_match = section(match, "path")
    value = str(path_match.get("value", "/"))
    if path_match.get("type") == "Exact":
        return len(path) + 1 if value == path else None
    prefix = value.rstrip("/")
    return len(prefix) if path == prefix or path.startswith(f"{prefix}/") else None


def _rules(routes: Sequence[JsonObject], host: str) -> list[JsonObject]:
    """Return the rules of the routes for the host."""
    return [
        rule for route in routes if _is_for_host(route, host) for rule in entries(section(route, "spec").get("rules"))
    ]


def serving_rule(routes: Sequence[JsonObject], host: str, path: str) -> JsonObject | None:
    """Return the HTTPRoute rule the edge picks for the host and path: an Exact match, else the longest PathPrefix."""
    taken = [
        (length, rule)
        for rule in _rules(routes, host)
        for match in entries(rule.get("matches")) or [{}]
        if (length := _prefix_length(match, path)) is not None
    ]
    return max(taken, key=lambda pair: pair[0])[1] if taken else None


def has_snippets_filter(rule: JsonObject, name: str) -> bool:
    """Return True when the rule applies the NGF SnippetsFilter of that name."""
    refs = [section(each, "extensionRef") for each in entries(rule.get("filters"))]
    return ("SnippetsFilter", name) in [(ref.get("kind"), ref.get("name")) for ref in refs]
