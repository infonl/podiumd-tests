"""Unit tests for the routes through the VPN."""

import json
import platform
import socket

import pytest

from podiumd_tests import cli
from podiumd_tests import vpn_routes
from podiumd_tests.process import ProcessError

AKS = {"subscription": "s", "resource_group": "rg", "name": "aks-blue-ontw-x"}
ADDRESSES = {"api.x.azmk8s.io": ["20.0.0.2"], "zac.kees.test": ["10.0.0.9"], "kc-admin.kees.test": ["10.0.0.9"]}


def _resolve(host):
    return ADDRESSES.get(host, [])


def test_an_externals_profile_routes_its_api_server(profile_factory, fake_runner):
    fake_runner.answers["config view"] = (0, "https://api.x.azmk8s.io:443")
    profile = profile_factory(estate="externals", kube={"context": "c", "namespace": "podiumd", "aks": AKS})
    assert vpn_routes.vpn_hosts(profile, fake_runner) == ["api.x.azmk8s.io"]
    assert fake_runner.calls[0][:6] == ["kubectl", "config", "view", "--minify", "--context", "c"]


def test_an_admin_allowlist_routes_the_edge_but_not_in_cluster_urls(profile_factory, fake_runner):
    urls = {"zac": "https://zac.kees.test", "frankgateway": "http://frankgateway-outway.podiumd.svc.cluster.local:9080"}
    profile = profile_factory(urls=urls, settings={"admin_allowlist_filter": "f"})
    assert vpn_routes.vpn_hosts(profile, fake_runner) == ["zac.kees.test"]


@pytest.mark.parametrize("estate", ["minikube", "podiumd-infra"])
def test_no_vpn_hosts_without_a_reason(profile_factory, fake_runner, estate):
    settings = {"admin_allowlist_filter": "f"} if estate == "minikube" else {}
    assert vpn_routes.vpn_hosts(profile_factory(estate=estate, settings=settings), fake_runner) == []


def test_targets_share_an_address_and_report_what_fails(profile_factory, fake_runner):
    fake_runner.answers["config view"] = (1, "error: context c not found")
    edge = profile_factory(
        urls={"zac": "https://zac.kees.test", "keycloak-admin": "https://kc-admin.kees.test"},
        settings={"admin_allowlist_filter": "f"},
    )
    gone = profile_factory(estate="externals", kube={"context": "c", "namespace": "podiumd", "aks": AKS})
    unresolved = profile_factory(urls={"zac": "https://zac.gone.test"}, settings={"admin_allowlist_filter": "f"})
    targets, problems = vpn_routes.route_targets([edge, gone, unresolved], fake_runner, _resolve)
    assert targets == {"10.0.0.9": "test-env kc-admin.kees.test"}
    assert problems[1] == "test-env: zac.gone.test does not resolve"
    assert "context c not found" in problems[0]


def test_tun_device_is_the_only_tun_with_an_address(fake_runner):
    fake_runner.answers["addr show"] = (0, "1: lo inet 127.0.0.1/8\n9: tun0 inet 10.101.33.3/25\n")
    assert vpn_routes.tun_device(fake_runner) == "tun0"


def test_tun_device_reads_no_allowlist_with_one_tun(fake_runner):
    fake_runner.answers["addr show"] = (0, "9: tun0 inet 10.101.33.3/25\n")

    read = []
    assert vpn_routes.tun_device(fake_runner, admitted=lambda: read.append(1) or []) == "tun0"
    assert read == []


def test_tun_device_refuses_none(fake_runner):
    fake_runner.answers["addr show"] = (0, "1: lo inet 127.0.0.1/8\n")
    with pytest.raises(ProcessError, match="found none: is the VPN up"):
        vpn_routes.tun_device(fake_runner)


TWO_TUNS = "9: tun0 inet 172.28.10.66/26\n10: tun1 inet 10.101.33.4/25\n"


def test_tun_device_of_several_is_the_one_routing_the_admitted_addresses(fake_runner):
    fake_runner.answers["addr show"] = (0, TWO_TUNS)
    fake_runner.answers["route get 80.0.0.0"] = (0, "80.0.0.0 via 10.101.33.1 dev tun1 src 10.101.33.4\n")
    assert vpn_routes.tun_device(fake_runner, admitted=lambda: ["80.0.0.0"]) == "tun1"


def test_tun_device_refuses_several_that_no_admitted_address_tells_apart(fake_runner):
    fake_runner.answers["addr show"] = (0, TWO_TUNS)
    fake_runner.answers["route get 80.0.0.0"] = (0, "80.0.0.0 via 192.168.0.1 dev wlp1s0 src 192.168.0.143\n")
    with pytest.raises(ProcessError, match="found tun0, tun1: pass --device"):
        vpn_routes.tun_device(fake_runner, admitted=lambda: ["80.0.0.0"])


ALLOWLIST = {
    "metadata": {"name": "keycloak-admin-allowlist"},
    "spec": {
        "snippets": [{"value": "# office:\nallow 80.0.0.7/32;\nallow 10.244.0.0/16;\nallow ::1/128;\ndeny all;\n"}]
    },
}


def test_admitted_addresses_are_the_public_ipv4_networks_of_the_allowlist(profile_factory, fake_runner):
    fake_runner.answers["get snippetsfilters"] = (0, json.dumps({"items": [ALLOWLIST, {"metadata": {"name": "x"}}]}))
    edge = profile_factory(settings={"admin_allowlist_filter": "keycloak-admin-allowlist"})
    local = profile_factory(estate="minikube", settings={"admin_allowlist_filter": "keycloak-admin-allowlist"})
    assert vpn_routes.admitted_addresses([edge, local, profile_factory()], fake_runner) == ["80.0.0.7"]
    assert len(fake_runner.calls) == 1


V6_ALLOWLIST = {
    "metadata": {"name": "f"},
    "spec": {"snippets": [{"value": "allow 80.0.0.7/32;\nallow 2a02:1d8:0:103b::1001/128;\ndeny all;\n"}]},
}


@pytest.mark.parametrize(
    ("source", "refused"),
    [("2a02:1d8:0:103a::1000", "2a02:1d8:0:103a::1000"), ("2a02:1d8:0:103b::1001", "")],
)
def test_an_ipv6_source_off_the_allowlist_is_refused(profile_factory, fake_runner, monkeypatch, source, refused):
    monkeypatch.setattr(platform, "system", lambda: "Linux")
    fake_runner.answers["get snippetsfilters"] = (0, json.dumps({"items": [V6_ALLOWLIST]}))
    fake_runner.answers["route get 2603::1"] = (0, f"2603::1 from :: dev tun0 proto static src {source} metric 50\n")
    edge = profile_factory(urls={"zac": "https://zac.x.test"}, settings={"admin_allowlist_filter": "f"})
    assert vpn_routes.refused_ipv6_source(edge, fake_runner, lambda _host: ["2603::1"]) == refused


def test_no_ipv6_source_without_an_ipv6_route_or_allowlist(profile_factory, fake_runner, monkeypatch):
    monkeypatch.setattr(platform, "system", lambda: "Linux")
    edge = profile_factory(urls={"zac": "https://zac.x.test"}, settings={"admin_allowlist_filter": "f"})
    assert vpn_routes.refused_ipv6_source(edge, fake_runner, lambda _host: []) == ""
    fake_runner.answers["route get 2603::1"] = (2, "RTNETLINK answers: Network is unreachable")
    assert vpn_routes.refused_ipv6_source(edge, fake_runner, lambda _host: ["2603::1"]) == ""
    assert vpn_routes.refused_ipv6_source(profile_factory(), fake_runner, lambda _host: ["2603::1"]) == ""


def test_switch_to_ipv4_resolves_unspecified_families_to_ipv4(monkeypatch):
    calls = []
    monkeypatch.setattr(vpn_routes, "_GETADDRINFO", lambda *args: calls.append(args[2]) or [])
    monkeypatch.setattr(socket, "getaddrinfo", socket.getaddrinfo)
    vpn_routes.use_ipv4({})
    assert socket.getaddrinfo is not vpn_routes.ipv4_getaddrinfo
    environ = {}
    vpn_routes.switch_to_ipv4(environ)
    assert environ == {vpn_routes.IPV4_ONLY: "1"}
    socket.getaddrinfo("x.test", 443)
    socket.getaddrinfo("x.test", 443, socket.AF_INET6)
    assert calls == [socket.AF_INET, socket.AF_INET6]


def test_admitted_addresses_skip_an_unreadable_cluster(profile_factory, fake_runner):
    fake_runner.answers["get snippetsfilters"] = (1, "Unable to connect to the server")
    edge = profile_factory(settings={"admin_allowlist_filter": "f"})
    assert vpn_routes.admitted_addresses([edge], fake_runner) == []


TARGETS = {"10.0.0.9": "kees00 zac.kees.test", "20.0.0.2": "ontw-x api.x.azmk8s.io"}


def _plan(monkeypatch, fake_runner, device, tool=vpn_routes.LINUX):
    monkeypatch.setattr(vpn_routes, "route_targets", lambda *_: (TARGETS, []))
    return vpn_routes.plan_routes([], device, fake_runner, tool)


def test_of_several_vpn_devices_the_one_routing_a_target_is_chosen(monkeypatch, fake_runner):
    monkeypatch.setattr(vpn_routes, "admitted_addresses", lambda *_: [])
    fake_runner.answers["addr show"] = (0, TWO_TUNS)
    fake_runner.answers["route get 10.0.0.9"] = (0, "10.0.0.9 via 192.168.0.1 dev wlp1s0 src 192.168.0.143\n")
    fake_runner.answers["route get 20.0.0.2"] = (0, "20.0.0.2 dev tun0 src 172.28.10.66 uid 1004\n")
    plan = _plan(monkeypatch, fake_runner, "")
    assert plan.device == "tun0"
    assert plan.missing == {"10.0.0.9": "kees00 zac.kees.test"}


def test_route_commands_skip_addresses_already_through_the_device(monkeypatch, fake_runner):
    fake_runner.answers["route get 10.0.0.9"] = (0, "10.0.0.9 dev tun0 src 10.101.33.3 uid 1004\n")
    fake_runner.answers["route get 20.0.0.2"] = (0, "20.0.0.2 via 192.168.1.1 dev eth0 src 192.168.1.5\n")
    plan = _plan(monkeypatch, fake_runner, "tun0")
    assert plan.missing == {"20.0.0.2": "ontw-x api.x.azmk8s.io"}
    assert plan.commands == ["ip route replace 20.0.0.2/32 dev tun0  # ontw-x api.x.azmk8s.io"]


def test_a_plan_without_vpn_only_addresses_needs_no_vpn(monkeypatch, fake_runner):
    monkeypatch.setattr(vpn_routes, "route_targets", lambda *_: ({}, []))
    assert vpn_routes.plan_routes([], runner=fake_runner).commands == []
    assert not fake_runner.calls


def test_env_routes_prints_the_commands(monkeypatch, capsys):
    plan = vpn_routes.RoutePlan("tun7", {"20.0.0.2": "ontw-x api"}, {"20.0.0.2": "ontw-x api"}, ["e: gone"])
    monkeypatch.setattr(vpn_routes, "plan_routes", lambda _profiles, _device: plan)
    assert cli.main(["env", "routes", "--env", "minikube", "--device", "tun7"]) == cli.EXIT_OK
    out, err = capsys.readouterr()
    assert out == "ip route replace 20.0.0.2/32 dev tun7  # ontw-x api\n"
    assert "1 missing, 0 already through tun7; nothing changed yet: pipe this output to `sudo sh`" in err
    assert "skipped e: gone" in err


def test_env_routes_stops_without_a_vpn(monkeypatch, capsys):
    def no_tun(*_):
        raise ProcessError(["ip"], "found none")

    monkeypatch.setattr(vpn_routes, "plan_routes", no_tun)
    assert cli.main(["env", "routes", "--env", "minikube"]) == cli.EXIT_CONFIG
    assert "found none" in capsys.readouterr().err


IFCONFIG = """lo0: flags=8049<UP,LOOPBACK,RUNNING,MULTICAST> mtu 16384
\tinet 127.0.0.1 netmask 0xff000000
utun0: flags=8051<UP,POINTOPOINT,RUNNING,MULTICAST> mtu 1380
\tinet6 fe80::1%utun0 prefixlen 64 scopeid 0xb
utun4: flags=8051<UP,POINTOPOINT,RUNNING,MULTICAST> mtu 1400
\tinet 10.101.33.3 --> 10.101.33.3 netmask 0xffffff80
"""


@pytest.mark.parametrize(("platform_name", "expected"), [("Darwin", vpn_routes.MACOS), ("Linux", vpn_routes.LINUX)])
def test_route_tool_follows_the_operating_system(platform_name, expected):
    assert vpn_routes.route_tool(platform_name) is expected


def test_macos_device_is_the_utun_with_an_ipv4_address(fake_runner):
    fake_runner.answers["ifconfig"] = (0, IFCONFIG)
    assert vpn_routes.tun_device(fake_runner, vpn_routes.MACOS) == "utun4"


def test_macos_route_commands_skip_addresses_already_through_the_device(monkeypatch, fake_runner):
    fake_runner.answers["get 10.0.0.9"] = (0, "   route to: 10.0.0.9\n  interface: utun4\n")
    fake_runner.answers["get 20.0.0.2"] = (0, "   route to: default\n  interface: en0\n")
    assert _plan(monkeypatch, fake_runner, "utun4", vpn_routes.MACOS).commands == [
        (
            "route -n add -host 20.0.0.2 -interface utun4 || route -n change -host 20.0.0.2 -interface utun4"
            "  # ontw-x api.x.azmk8s.io"
        )
    ]
