"""The edge: Frank!Gateway (APISIX) responses and the Gateway API HTTPRoutes that serve the profile hosts."""

from __future__ import annotations

import re
import shlex

from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import cast
from urllib.parse import urlsplit

from podiumd_tests.components import ZGW_CONSUMER_APPS
from podiumd_tests.json_data import entries
from podiumd_tests.json_data import section
from podiumd_tests.json_data import strings
from podiumd_tests.kube import KubeError

if TYPE_CHECKING:
    from collections.abc import Sequence

    import requests

    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.kube import Kube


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


def http_routes(kube: Kube, *, namespace: str | None = None, all_namespaces: bool = False) -> list[dict[str, object]]:
    """Return the HTTPRoutes; none where the cluster lacks the Gateway API or the user may not list them."""
    try:
        return kube.items("httproutes", namespace=namespace, all_namespaces=all_namespaces)
    except KubeError:
        return []


def route_hostnames(route: JsonObject) -> list[str]:
    """Return the HTTPRoute's hostnames; a route without hostnames takes every host."""
    return strings(section(route, "spec").get("hostnames"))


def _host_precedence(route: JsonObject, host: str) -> tuple[int, int] | None:
    """Return how specifically the HTTPRoute takes the host: exact over the longest wildcard over none; None: not."""
    names = route_hostnames(route)
    if not names:
        return (0, 0)
    if host in names:
        return (2, len(host))
    wildcards = [name[1:] for name in names if name.startswith("*.")]
    suffixes = [len(suffix) for suffix in wildcards if host.endswith(suffix)]
    return (1, max(suffixes)) if suffixes else None


def _prefix_length(match: JsonObject, path: str) -> int | None:
    """Return how much of the path a rule match takes: the path's length for Exact, the prefix's for PathPrefix."""
    path_match = section(match, "path")
    value = str(path_match.get("value", "/"))
    if path_match.get("type") == "Exact":
        return len(path) + 1 if value == path else None
    prefix = value.rstrip("/")
    return len(prefix) if path == prefix or path.startswith(f"{prefix}/") else None


def _rules(routes: Sequence[JsonObject], host: str) -> list[JsonObject]:
    """Return the rules of the routes whose hostnames take the host most specifically, as Gateway API orders them."""
    ranked = [(rank, route) for route in routes if (rank := _host_precedence(route, host)) is not None]
    best = max((rank for rank, _ in ranked), default=None)
    chosen = [route for rank, route in ranked if rank == best]
    return [rule for route in chosen for rule in entries(section(route, "spec").get("rules"))]


def serving_rule(routes: Sequence[JsonObject], host: str, path: str) -> JsonObject | None:
    """Return the HTTPRoute rule the edge picks for the host and path: an Exact match, else the longest PathPrefix.

    Raises ValueError when rules tie on the path: the edge then picks by method, headers or the routes' age.
    """
    taken = [
        (length, rule)
        for rule in _rules(routes, host)
        for match in entries(rule.get("matches")) or [{}]
        if (length := _prefix_length(match, path)) is not None
    ]
    longest = max((length for length, _ in taken), default=None)
    # A rule with several matches of that length is still one rule.
    by_identity = {id(rule): rule for length, rule in taken if length == longest}
    rules = list(by_identity.values())
    if len(rules) > 1:
        msg = f"{len(rules)} HTTPRoute rules match {host}{path} equally"
        raise ValueError(msg)
    return rules[0] if rules else None


def has_snippets_filter(rule: JsonObject, name: str) -> bool:
    """Return True when the rule applies the NGF SnippetsFilter of that name."""
    refs = [section(each, "extensionRef") for each in entries(rule.get("filters"))]
    return ("SnippetsFilter", name) in [(ref.get("kind"), ref.get("name")) for ref in refs]


def status_from_client(kube: Kube, deployment: str, edge: tuple[str, str], url: str, client: str) -> int:
    """Return the status the edge Service (namespace, name) gives url for a request from client.

    curl runs in the deployment's pod and sends client as X-Forwarded-For, which the edge trusts from pods.
    """
    namespace, name = edge
    address = str(section(kube.get_json("service", name, namespace=namespace), "spec").get("clusterIP"))
    parts = urlsplit(url)
    host, port = parts.hostname or "", parts.port or 443
    command = shlex.join(
        [
            "curl",
            "-sk",
            "-o",
            "/dev/null",
            "-w",
            "%{http_code}",
            "--resolve",
            f"{host}:{port}:{address}",
            "-H",
            f"X-Forwarded-For: {client}",
            url,
        ]
    )
    return int(kube.exec(deployment, "sh", "-c", command).strip())
