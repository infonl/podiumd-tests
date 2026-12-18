"""Unit tests for capability detection."""

from typing import cast

import pytest

from podiumd_tests.capabilities import detect
from podiumd_tests.capabilities import select_components
from podiumd_tests.capabilities import split_by_component


def test_profile_alone_decides_without_cluster(profile_factory):
    caps = detect(profile_factory(), None)
    assert caps.present == {"openzaak", "keycloak-admin"}
    assert caps.skip_reason("openzaak") is None
    assert caps.skip_reason("zac") == "requires: zac (no URL in profile)"
    assert caps.skip_reason("cluster") == "requires: cluster (kube API of context ctx not reachable from this console)"


def test_configured_but_not_deployed_is_absent(profile_factory):
    caps = detect(profile_factory(), ["keycloak-0"])
    # keycloak-admin has no deployment of its own, so its URL is enough.
    assert caps.present == {"keycloak-admin", "cluster"}
    assert caps.skip_reason("openzaak") == "requires: openzaak (no deployment in namespace podiumd)"


IN_CLUSTER = {"frankgateway": "http://frankgateway-outway.podiumd.svc.cluster.local:9080"}


def test_in_cluster_url_needs_the_cluster(profile_factory):
    caps = detect(profile_factory(urls=IN_CLUSTER), None)
    assert caps.skip_reason("frankgateway") == (
        "requires: frankgateway (in-cluster URL, and the kube API is not reachable)"
    )
    assert "frankgateway" in detect(profile_factory(urls=IN_CLUSTER), ["frankgateway-outway"]).present


def test_without_gives_the_removed_capabilities_their_reason(profile_factory):
    caps = detect(profile_factory(), None).without({"openzaak": "not reachable: TLS error"})
    assert caps.skip_reason("openzaak") == "requires: openzaak (not reachable: TLS error)"


class _Required:
    def __init__(self, *capabilities):
        self.markers: list[pytest.Mark] = [pytest.mark.requires(*capabilities).mark]

    def iter_markers(self, _name):
        return iter(self.markers)


def test_split_by_component_keeps_the_tests_that_require_one_of_them():
    omc, zac, both = _Required("openzaak", "omc"), _Required("zac"), _Required("zac", "omc")
    items = cast("list[pytest.Item]", [omc, zac, both])
    assert split_by_component(items, ["omc"]) == ([omc, both], [zac])


def test_select_components_refuses_an_unknown_component():
    with pytest.raises(pytest.UsageError, match="--component nope: not a component; one of api-proxy"):
        select_components(cast("pytest.Config", None), ["nope"], [])


@pytest.mark.parametrize(("estate", "present"), [("podiumd-infra", True), ("minikube", True), ("externals", False)])
def test_mailpit_counts_only_where_the_estate_keeps_mail_in_the_cluster(profile_factory, estate, present):
    profile = profile_factory(estate=estate, urls={"mailpit": "http://mailpit.podiumd.svc.cluster.local:8025"})
    caps = detect(profile, ["mailpit"])
    assert ("mailpit" in caps.present) is present
    if not present:
        assert caps.skip_reason("mailpit") == "requires: mailpit (estate externals sends mail to real SMTP servers)"
