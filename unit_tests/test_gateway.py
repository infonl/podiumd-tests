"""Unit tests for the edge: Frank!Gateway responses and HTTPRoutes."""

import json

import pytest

from podiumd_tests import gateway
from podiumd_tests.gateway import is_no_route
from podiumd_tests.json_data import JsonObject
from podiumd_tests.kube import Kube


@pytest.mark.parametrize(
    ("status", "json_body", "body", "expected"),
    [
        (404, {"error_msg": "404 Route Not Found"}, b"", True),
        (404, {"error_msg": "kvk number unknown"}, b"", False),
        (404, None, b"<html>not found</html>", False),
        (404, ["route"], b"", False),
        (405, {"error_msg": "route"}, b"", False),
    ],
)
def test_is_no_route(response_factory, status, json_body, body, expected):
    assert is_no_route(response_factory(status=status, json_body=json_body, body=body)) is expected


ALLOWLIST: JsonObject = {
    "type": "ExtensionRef",
    "extensionRef": {"group": "gateway.nginx.org", "kind": "SnippetsFilter", "name": "allow"},
}
ROUTES: list[JsonObject] = [
    {
        "spec": {
            "hostnames": ["openzaak.example.test"],
            "rules": [
                {"matches": [{"path": {"type": "PathPrefix", "value": "/"}}], "filters": []},
                {"matches": [{"path": {"type": "PathPrefix", "value": "/admin"}}], "filters": [ALLOWLIST]},
            ],
        }
    },
    {"spec": {"hostnames": ["*.example.test"], "rules": [{"filters": []}]}},
]


def test_serving_rule_is_the_longest_prefix_of_the_host():
    admin = gateway.serving_rule(ROUTES, "openzaak.example.test", "/admin/")
    assert admin
    assert gateway.has_snippets_filter(admin, "allow")
    root = gateway.serving_rule(ROUTES, "openzaak.example.test", "/")
    assert root
    assert not gateway.has_snippets_filter(root, "allow")
    # /administratie is not under /admin; a wildcard hostname takes any subdomain.
    assert gateway.serving_rule(ROUTES, "openzaak.example.test", "/administratie") is root
    assert gateway.serving_rule(ROUTES, "grafana.example.test", "/") == {"filters": []}
    assert gateway.serving_rule(ROUTES, "other.test", "/") is None


def test_serving_rule_takes_the_most_specific_hostname_before_the_path():
    wildcard_admin: JsonObject = {"matches": [{"path": {"type": "PathPrefix", "value": "/admin"}}]}
    routes = [*ROUTES[:1], {"spec": {"hostnames": ["*.example.test"], "rules": [wildcard_admin]}}]
    # The exact hostname's /admin rule, not the wildcard route's equally long one.
    admin = gateway.serving_rule(routes, "openzaak.example.test", "/admin/")
    assert admin
    assert gateway.has_snippets_filter(admin, "allow")
    # The exact hostname's routes take the host also where only the wildcard route has the longer prefix.
    narrow: list[JsonObject] = [{"spec": {"hostnames": ["openzaak.example.test"], "rules": [{}]}}, routes[1]]
    assert gateway.serving_rule(narrow, "openzaak.example.test", "/admin/") == {}
    longer: list[JsonObject] = [{"spec": {"hostnames": ["*.a.example.test"], "rules": [{"filters": [ALLOWLIST]}]}}]
    assert gateway.serving_rule([ROUTES[1], *longer], "x.a.example.test", "/") == {"filters": [ALLOWLIST]}


def test_serving_rule_takes_the_first_of_rules_that_tie_on_the_path():
    route: JsonObject = {"spec": {"hostnames": ["openzaak.example.test"], "rules": [{"filters": [ALLOWLIST]}, {}]}}
    assert gateway.serving_rule([route], "openzaak.example.test", "/") == {"filters": [ALLOWLIST]}


def test_serving_rule_takes_the_oldest_route_of_routes_that_tie_on_the_path():
    def route(created: str, name: str, rule: JsonObject) -> JsonObject:
        meta = {"creationTimestamp": created, "namespace": "edge", "name": name}
        return {"metadata": meta, "spec": {"hostnames": ["openzaak.example.test"], "rules": [rule]}}

    newer, older = route("2026-12-02T00:00:00Z", "a", {}), route("2026-12-01T00:00:00Z", "b", {"filters": []})
    assert gateway.serving_rule([newer, older], "openzaak.example.test", "/") == {"filters": []}
    same_age = route("2026-12-01T00:00:00Z", "a", {})
    assert gateway.serving_rule([older, same_age], "openzaak.example.test", "/") == {}


def test_serving_rule_refuses_tied_rules_that_the_request_decides():
    header: JsonObject = {"matches": [{"path": {"type": "PathPrefix", "value": "/"}, "headers": [{"name": "x"}]}]}
    route: JsonObject = {"spec": {"hostnames": ["openzaak.example.test"], "rules": [header, {}]}}
    with pytest.raises(ValueError, match=r"2 HTTPRoute rules match openzaak\.example\.test/ equally"):
        gateway.serving_rule([route], "openzaak.example.test", "/")


def test_http_routes_are_none_without_the_gateway_api(fake_runner):
    fake_runner.answers["get httproutes"] = (1, 'error: the server doesn\'t have a resource type "httproutes"')
    assert gateway.http_routes(Kube("ctx", "ns", fake_runner), namespace="ingress-basic") == []


def test_status_from_client_sends_the_client_to_the_edge_service(fake_runner):
    fake_runner.answers["get service public-gateway-nginx"] = (0, json.dumps({"spec": {"clusterIP": "10.0.0.7"}}))
    fake_runner.answers["exec deploy/zac"] = (0, "403")
    kube = Kube("ctx", "podiumd", fake_runner)
    edge = ("ingress-basic", "public-gateway-nginx")
    status = gateway.status_from_client(kube, "zac", edge, "https://openzaak.local/admin/", "145.100.0.1")
    assert status == 403
    command = fake_runner.calls[-1][-1]
    assert "--resolve openzaak.local:443:10.0.0.7" in command
    assert "'X-Forwarded-For: 145.100.0.1'" in command
