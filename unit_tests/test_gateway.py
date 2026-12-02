"""Unit tests for the edge: Frank!Gateway responses and HTTPRoutes."""

import pytest

from podiumd_tests import gateway
from podiumd_tests.gateway import is_no_route
from podiumd_tests.json_data import JsonObject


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
