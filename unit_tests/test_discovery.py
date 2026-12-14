"""Unit tests for the component URLs found in the cluster."""

import json

import pytest

from podiumd_tests import discovery
from podiumd_tests.config import ProfileError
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


def test_urls_of_the_given_file_come_before_the_cluster(env_factory, tmp_path):
    given = tmp_path / "urls.json"
    given.write_text('{"omc": "https://omc.public.test/", "openzaak": "https://oz.public.test"}', encoding="utf-8")
    env = env_factory(environ={"PODIUMD_TESTS_URLS": str(given)})
    env.add_detected_urls()
    assert env.profile.urls["omc"] == "https://omc.public.test"
    assert env.profile.urls["openzaak"] == "https://oz.public.test"
    assert env.detected_urls == {}
    assert "omc" in env.capabilities.present


def test_a_given_file_with_an_unknown_component_is_refused(env_factory, tmp_path):
    given = tmp_path / "urls.yaml"
    given.write_text("wiki: https://wiki.test\n", encoding="utf-8")
    with pytest.raises(ProfileError, match="unknown component 'wiki'"):
        env_factory(environ={"PODIUMD_TESTS_URLS": str(given)}).add_detected_urls()
    with pytest.raises(ProfileError, match="No such file"):
        env_factory(environ={"PODIUMD_TESTS_URLS": str(tmp_path / "missing.json")}).add_detected_urls()
