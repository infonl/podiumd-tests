"""Unit tests for the component URLs found in the cluster."""

import json

from podiumd_tests import discovery
from podiumd_tests.kube import Kube


def _deployments(*names):
    return 0, json.dumps({"items": [{"metadata": {"name": name}} for name in names]})


def _routes(*hostnames):
    return 0, json.dumps({"items": [{"spec": {"hostnames": list(hostnames)}}]})


def test_ingress_hosts_from_ingress_rules_and_httproute_hostnames(fake_runner):
    ingresses = {"items": [{"spec": {"rules": [{"host": "zac.example.test"}, {"http": {}}]}}, {"spec": None}]}
    fake_runner.answers["get ingresses"] = (0, json.dumps(ingresses))
    fake_runner.answers["get httproutes"] = _routes("mijn.example.test", "zac.example.test")
    assert discovery.ingress_hosts(Kube("ctx", "ns", fake_runner)) == ["mijn.example.test", "zac.example.test"]


def test_ingress_hosts_skip_a_missing_gateway_api(fake_runner):
    fake_runner.answers["get ingresses"] = (0, json.dumps({"items": [{"spec": {"rules": [{"host": "zac.local"}]}}]}))
    fake_runner.answers["get httproutes"] = (1, 'error: the server doesn\'t have a resource type "httproutes"')
    assert discovery.ingress_hosts(Kube("ctx", "ns", fake_runner)) == ["zac.local"]


def test_ingress_hosts_skip_ingresses_the_user_may_not_list(fake_runner):
    fake_runner.answers["get ingresses"] = (1, "Error from server (Forbidden): ingresses is forbidden")
    fake_runner.answers["get httproutes"] = _routes("zac.local")
    assert discovery.ingress_hosts(Kube("ctx", "ns", fake_runner)) == ["zac.local"]


def test_configured_hosts_from_deployments_and_config_maps(fake_runner):
    env = [{"name": "ALLOWED_HOSTS", "value": "openzaak.podiumd"}, {"name": "URL", "value": "https://test-zac.x.nl/"}]
    deployments = {"items": [{"spec": {"template": {"spec": {"containers": [{"env": env}]}}}}]}
    config_maps = {
        "items": [{"data": {"a": "http://openzaak.podiumd.svc.cluster.local", "b": "https://test-mijn.x.nl"}}]
    }
    fake_runner.answers["get deployments"] = (0, json.dumps(deployments))
    fake_runner.answers["get configmaps"] = (0, json.dumps(config_maps))
    assert discovery.configured_hosts(Kube("ctx", "ns", fake_runner)) == ["test-mijn.x.nl", "test-zac.x.nl"]


def test_cluster_hosts_fall_back_to_configured_hosts_when_no_route_names_a_component(fake_runner):
    fake_runner.answers["get ingresses"] = (0, json.dumps({"items": []}))
    fake_runner.answers["get httproutes"] = _routes("wiki.x.nl")
    fake_runner.answers["get deployments"] = (0, json.dumps({"items": []}))
    fake_runner.answers["get configmaps"] = (0, json.dumps({"items": [{"data": {"u": "https://test-zac.x.nl"}}]}))
    assert discovery.cluster_hosts(Kube("ctx", "ns", fake_runner)) == ["test-zac.x.nl"]


def test_component_urls_keep_the_first_host_per_component():
    hosts = ["ontw-contact.x.nl", "ontw-kiss.x.nl", "ontw-zac.x.nl", "wiki.x.nl"]
    assert discovery.component_urls(hosts) == {"kiss": "https://ontw-contact.x.nl", "zac": "https://ontw-zac.x.nl"}


def test_detected_urls_add_deployed_components_and_keep_the_profile_urls(env_factory, fake_runner):
    fake_runner.answers["get ingresses"] = (0, json.dumps({"items": []}))
    fake_runner.answers["get httproutes"] = _routes("omc.x.nl", "openbao.x.nl", "openzaak.x.nl", "keycloak-admin.x.nl")
    fake_runner.answers["get deployments"] = _deployments("omc", "openzaak")
    fake_runner.answers["get statefulsets"] = (0, json.dumps({"items": []}))
    env = env_factory()
    assert "omc" not in env.capabilities.present
    env.add_detected_urls()
    # openbao has no workload; keycloak-admin and openzaak keep the profile's URL.
    assert env.detected_urls == {"omc": "https://omc.x.nl"}
    assert env.profile.urls["omc"] == "https://omc.x.nl"
    assert env.profile.urls["openzaak"] == "https://openzaak.example.test"
    assert "omc" in env.capabilities.present


def test_detected_urls_leave_the_profile_alone_without_a_cluster(env_factory):
    env = env_factory()
    urls = dict(env.profile.urls)
    env.add_detected_urls()
    assert env.detected_urls == {}
    assert env.profile.urls == urls


def test_gateway_urls_give_a_component_without_a_host_its_gateway_url():
    urls = {"inway": "https://inway.x.nl", "zac": "https://zac.x.nl"}
    settings = {"zaakbrug_gateway": "inway", "omc_gateway": "outway"}
    deployed = {"zaakbrug", "omc", "zac"}
    # omc's gateway has no URL; zac has its own.
    assert discovery.gateway_urls(settings, urls, deployed) == {"zaakbrug": "https://inway.x.nl"}
    assert discovery.gateway_urls(settings, {**urls, "zaakbrug": "https://zaakbrug.x.nl"}, deployed) == {}
