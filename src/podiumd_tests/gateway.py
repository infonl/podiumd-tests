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


# Gateway API's order of rules that match equally: the oldest route, then namespace/name, then the rule's place.
TieBreak = tuple[str, str, int]


def _route_order(route: JsonObject) -> tuple[str, str]:
    """Return the route's place in Gateway API's tie-break: its creation time, then namespace/name."""
    meta = section(route, "metadata")
    name = f"{meta.get('namespace', '')}/{meta.get('name', '')}"
    return str(meta.get("creationTimestamp", "")), name


def _rules(routes: Sequence[JsonObject], host: str) -> list[tuple[TieBreak, JsonObject]]:
    """Return the rules of the routes that take the host most specifically, each with its tie-break key."""
    ranked = [(rank, route) for route in routes if (rank := _host_precedence(route, host)) is not None]
    best = max((rank for rank, _ in ranked), default=None)
    chosen = [route for rank, route in ranked if rank == best]
    rules: list[tuple[TieBreak, JsonObject]] = []
    for route in chosen:
        created, name = _route_order(route)
        in_route = entries(section(route, "spec").get("rules"))
        rules.extend(((created, name, index), rule) for index, rule in enumerate(in_route))
    return rules


def _is_conditional(rule: JsonObject) -> bool:
    """Return True when a match of the rule also tests the method, headers or query: the request then decides."""
    keys = ("method", "headers", "queryParams")
    return any(match.get(key) for match in entries(rule.get("matches")) for key in keys)


def serving_rule(routes: Sequence[JsonObject], host: str, path: str) -> JsonObject | None:
    """Return the HTTPRoute rule the edge picks for the host and path: an Exact match, else the longest PathPrefix.

    Rules that tie on the path go by Gateway API order (oldest route, namespace/name, first rule). Raises ValueError
    when a tied rule also matches on method, headers or query: then the request decides.
    """
    taken = [
        (length, key, rule)
        for key, rule in _rules(routes, host)
        for match in entries(rule.get("matches")) or [{}]
        if (length := _prefix_length(match, path)) is not None
    ]
    longest = max((length for length, _, _ in taken), default=None)
    # A rule with several matches of that length is still one rule.
    by_identity = {id(rule): (key, rule) for length, key, rule in taken if length == longest}
    tied = sorted(by_identity.values(), key=lambda pair: pair[0])
    if len(tied) > 1 and any(_is_conditional(rule) for _, rule in tied):
        msg = f"{len(tied)} HTTPRoute rules match {host}{path} equally"
        raise ValueError(msg)
    return tied[0][1] if tied else None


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
