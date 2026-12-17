"""Unit tests for the preflight checks."""

import json
import socket
import subprocess
import time

import pytest
import requests

from podiumd_tests import doctor
from podiumd_tests import vpn_routes
from podiumd_tests.auth.keycloak import TokenError
from podiumd_tests.bootstrap import record
from podiumd_tests.bootstrap import runner
from podiumd_tests.bootstrap.runner import Outcome
from podiumd_tests.bootstrap.steps import ADMIN
from podiumd_tests.credentials import env_var_name
from podiumd_tests.kube import KubeError
from podiumd_tests.process import ProcessError
from podiumd_tests.zac import NO_ROLE


def which_all(tool):
    return f"/usr/bin/{tool}"


def workload(kind, name, wanted, ready):
    return {"kind": kind, "metadata": {"name": name}, "spec": {"replicas": wanted}, "status": {"readyReplicas": ready}}


def statuses(checks):
    return {c.name: c.status for c in checks}


@pytest.fixture(autouse=True)
def installed_browser(fake_runner, tmp_path):
    """playwright's dry run names a browser directory that exists, unless a test answers otherwise."""
    fake_runner.answers["install --dry-run chromium"] = (0, f"Chrome\n  Install location:    {tmp_path}\n")


def test_missing_context_fails_in_host_header_mode(profile_factory, fake_runner, env_factory):
    fake_runner.answers["config get-contexts"] = (0, "other\n")
    access = {"mode": "host-header", "ingress_service": {"namespace": "traefik", "name": "traefik"}}
    profile = profile_factory(urls={}, access=access, secrets={"pw": {"k8s_secret": {"name": "s", "key": "k"}}})
    checks = doctor.run_checks(env_factory(profile), which=which_all)
    result = statuses(checks)
    assert result["kube context"] == "fail"
    assert result["secret pw"] == "skip"
    assert doctor.has_failure(checks)


def test_missing_context_only_warns_in_direct_mode(profile_factory, fake_runner, env_factory):
    fake_runner.answers["config get-contexts"] = (0, "other\n")
    checks = doctor.run_checks(env_factory(profile_factory(urls={})), which=which_all)
    result = statuses(checks)
    assert result["kube context"] == "warn"
    assert result["capabilities"] == "ok"
    assert not doctor.has_failure(checks)


def test_missing_kubectl_stops_early(env_factory):
    checks = doctor.run_checks(env_factory(), which=lambda _tool: None)
    assert statuses(checks) == {"profile": "ok", "tool kubectl": "fail", "cluster": "skip"}


def test_healthy_cluster_without_urls(profile_factory, fake_runner, env_factory):
    fake_runner.answers.update(
        {
            "config get-contexts": (0, "ctx\n"),
            "get --raw /readyz": (0, "ok"),
            "get lease podiumd-tests-lock": (0, ""),
            "get namespace podiumd": (0, "namespace/podiumd"),
            "get deployments": (0, json.dumps({"items": [workload("Deployment", "openzaak", 1, 1)]})),
            "get statefulsets": (0, json.dumps({"items": [workload("StatefulSet", "redis", 2, 1)]})),
        }
    )
    checks = doctor.run_checks(env_factory(profile_factory(urls={}, allowed_tiers=["smoke", "core"])), which=which_all)
    result = statuses(checks)
    assert result["kube API"] == "ok"
    assert result["lock"] == "ok"
    assert result["workloads podiumd"] == "warn"
    assert "StatefulSet/redis 1/2" in next(c.detail for c in checks if c.name == "workloads podiumd")
    assert not doctor.has_failure(checks)


def test_smoke_only_profile_skips_the_lock(profile_factory, fake_runner, env_factory):
    fake_runner.answers.update({"config get-contexts": (0, "ctx\n"), "get --raw /readyz": (0, "ok")})
    checks = doctor.run_checks(env_factory(profile_factory(urls={})), which=which_all)
    assert statuses(checks)["lock"] == "skip"
    assert not any("lease" in call for call in fake_runner.calls)


def test_format_shows_hints_for_failures_only():
    text = doctor.checklist(
        [
            doctor.Check("kube API", "fail", "unreachable", "cluster stopped?"),
            doctor.Check("profile", "ok", "envs/x.yaml", "unused hint"),
        ]
    )
    assert "hint: cluster stopped?" in text
    assert "unused hint" not in text


def test_resolve_hosts_stops_waiting_at_the_deadline():
    def resolve(host):
        if host == "slow.test":
            time.sleep(2)
        elif host == "unknown.test":
            raise socket.gaierror(-2, "Name or service not known")

    start = time.monotonic()
    result = doctor.resolve_all(["ok.test", "unknown.test", "slow.test"], resolve, timeout=0.2)
    assert time.monotonic() - start < 1
    assert result["ok.test"] == ""
    assert "Name or service not known" in result["unknown.test"]
    assert "no answer within 0.2s" in result["slow.test"]


def test_unresolvable_hosts_fail_without_http(profile_factory, fake_runner, env_factory):
    fake_runner.answers["config get-contexts"] = (0, "other\n")

    def resolve(_host):
        raise socket.gaierror(-2, "Name or service not known")

    profile = profile_factory(access={"mode": "direct"})
    checks = doctor.run_checks(env_factory(profile), which=which_all, resolve=resolve)
    result = statuses(checks)
    assert result["url openzaak"] == "fail"
    assert result["url keycloak-admin"] == "fail"
    assert all("DNS lookup failed" in c.detail for c in checks if c.name.startswith("url ")), checks


def test_checks_of_a_component_that_is_not_deployed_skip(profile_factory, fake_runner, env_factory):
    fake_runner.answers.update(
        {
            "config get-contexts": (0, "ctx\n"),
            "get --raw /readyz": (0, "ok"),
            "get namespace podiumd": (0, "namespace/podiumd"),
            "get deployments": (0, json.dumps({"items": [workload("Deployment", "openzaak", 1, 1)]})),
            "get statefulsets": (0, json.dumps({"items": []})),
        }
    )
    profile = profile_factory(
        urls={"omc": "https://omc.example.test"},
        secrets={"omc_jwt_secret": {"k8s_secret": {"name": "omc", "key": "k"}}},
    )
    result = statuses(doctor.run_checks(env_factory(profile), which=which_all, resolve=lambda _host: None))
    assert {result["url omc"], result["secret omc_jwt_secret"]} == {"skip"}


AKS = {"subscription": "sub", "resource_group": "rg", "name": "aks"}


def test_moved_aks_api_is_found_by_rewriting_the_context(profile_factory, fake_runner, env_factory):
    fake_runner.answers.update(
        {
            "config get-contexts": (0, "ctx\n"),
            "config current-context": (0, "other\n"),
            "az aks get-credentials": (0, ""),
            "kubelogin convert-kubeconfig": (0, ""),
            "config use-context other": (0, ""),
        }
    )
    fake_runner.answers["get --raw /readyz"] = (0, "ok")

    def runner(args, timeout, stdin=None):
        if "/readyz" in args and not any(c[:2] == ["az", "aks"] for c in fake_runner.calls):
            return subprocess.CompletedProcess(list(args), 1, "", "dial tcp: lookup old.azmk8s.io: no such host")
        return fake_runner(args, timeout, stdin)

    profile = profile_factory(urls={}, kube={"context": "ctx", "namespace": "podiumd", "aks": AKS})
    checks = doctor.run_checks(env_factory(profile, runner=runner), which=which_all)
    api = next(c for c in checks if c.name == "kube API")
    assert (api.status, api.detail) == ("ok", "readyz; context rewritten by az aks get-credentials")
    az = next(c for c in fake_runner.calls if c[:2] == ["az", "aks"])
    assert az[3:] == [
        "--subscription",
        "sub",
        "--resource-group",
        "rg",
        "--name",
        "aks",
        "--context",
        "ctx",
        "--overwrite-existing",
    ]
    assert ["kubectl", "config", "use-context", "other"] in fake_runner.calls


def test_unreachable_api_without_a_refresh_command_only_reports(profile_factory, fake_runner, env_factory):
    fake_runner.answers["config get-contexts"] = (0, "ctx\n")
    checks = doctor.run_checks(env_factory(profile_factory(urls={})), which=which_all)
    assert statuses(checks)["kube API"] == "warn"
    assert not any(c[0] in {"az", "minikube"} for c in fake_runner.calls)


def test_missing_minikube_context_is_rewritten_by_minikube(profile_factory, fake_runner, env_factory):
    fake_runner.answers.update(
        {"config get-contexts": (0, "other\n"), "minikube update-context": (0, ""), "get --raw /readyz": (0, "ok")}
    )
    profile = profile_factory(urls={}, estate="minikube", kube={"context": "minikube", "namespace": "podiumd"})
    checks = doctor.run_checks(env_factory(profile), which=which_all)
    assert statuses(checks)["kube context"] == "ok"
    assert ["minikube", "update-context", "--profile", "minikube"] in fake_runner.calls


HEALTHY = {
    "config get-contexts": (0, "ctx\n"),
    "get --raw /readyz": (0, "ok"),
    "get namespace podiumd": (0, "namespace/podiumd"),
    "get deployments": (0, json.dumps({"items": [workload("Deployment", "openzaak", 1, 1)]})),
    "get statefulsets": (0, json.dumps({"items": []})),
}


def test_unreadable_kubeconfig_fails(env_factory, fake_http):
    fake_http()
    checks = doctor.run_checks(env_factory(), which=which_all, resolve=lambda _host: None)
    assert statuses(checks)["kube context"] == "fail"


def test_failed_context_refresh_reports_the_missing_context(profile_factory, fake_runner, env_factory):
    fake_runner.answers["config get-contexts"] = (0, "other\n")
    profile = profile_factory(urls={}, estate="minikube", kube={"context": "minikube", "namespace": "podiumd"})
    checks = doctor.run_checks(env_factory(profile), which=which_all)
    context = next(c for c in checks if c.name == "kube context")
    assert (context.status, context.detail) == ("warn", "minikube not in kubeconfig")


@pytest.mark.parametrize(
    ("lease", "status", "detail"),
    [
        (None, "warn", "cannot read the lease"),
        (
            (0, json.dumps({"spec": {"holderIdentity": "kees", "acquireTime": "2999-01-01T00:00:00+00:00"}})),
            "warn",
            "held by kees since 2999-01-01 00:00Z",
        ),
    ],
    ids=["unreadable", "held"],
)
def test_lock_warns_when_held_or_unreadable(profile_factory, fake_runner, env_factory, lease, status, detail):
    fake_runner.answers.update(HEALTHY)
    if lease:
        fake_runner.answers["get lease podiumd-tests-lock"] = lease
    profile = profile_factory(urls={}, allowed_tiers=["smoke", "core"])
    lock = next(c for c in doctor.run_checks(env_factory(profile), which=which_all) if c.name == "lock")
    assert lock.status == status
    assert lock.detail.startswith(detail)


def test_url_checks_report_status_and_server_errors(profile_factory, fake_runner, env_factory, fake_http):
    fake_runner.answers.update(HEALTHY)
    urls = {"openzaak": "https://openzaak.example.test", "objecten": "https://objecten.example.test"}
    fake_http({"/": (200, {})})
    checks = doctor.run_checks(env_factory(profile_factory(urls=urls)), which=which_all, resolve=lambda _host: None)
    found = {c.name: (c.status, c.detail) for c in checks if c.name.startswith("url ")}
    assert found["url openzaak"] == ("ok", "https://openzaak.example.test: HTTP 200")
    assert found["url objecten"][0] == "skip"


OZ = "https://openzaak.example.test"
REFUSED = requests.exceptions.ConnectionError()


@pytest.mark.parametrize(
    ("answer", "status", "detail"),
    [
        (requests.exceptions.SSLError("bad cert"), "fail", f"{OZ}: TLS error: bad cert"),
        (requests.exceptions.ConnectTimeout(), "fail", f"{OZ}: no connection within {doctor.HTTP_TIMEOUT[0]}s"),
        (REFUSED, "fail", f"{OZ}: ConnectionError"),
        (502, "fail", f"{OZ}: HTTP 502"),
    ],
    ids=["tls", "timeout", "refused", "server-error"],
)
def test_url_check_names_the_failure(
    profile_factory, fake_runner, env_factory, monkeypatch, response_factory, answer, status, detail
):
    fake_runner.answers.update(HEALTHY)

    def get_root(*_args):
        if isinstance(answer, Exception):
            raise answer
        return response_factory(status=answer)

    monkeypatch.setattr(doctor, "get_root", get_root)
    env = env_factory(profile_factory(urls={"openzaak": OZ}))
    checks = doctor.run_checks(env, which=which_all, resolve=lambda _host: None)
    url = next(c for c in checks if c.name == "url openzaak")
    assert (url.status, url.detail) == (status, detail)


def test_missing_ingress_ip_fails_the_urls(profile_factory, fake_runner, env_factory):
    fake_runner.answers.update(HEALTHY)
    fake_runner.answers["get svc traefik"] = (0, "")
    access = {"mode": "host-header", "ingress_service": {"namespace": "traefik", "name": "traefik"}}
    checks = doctor.run_checks(env_factory(profile_factory(access=access)), which=which_all)
    ingress = next(c for c in checks if c.name == "ingress IP")
    assert (ingress.status, "minikube tunnel" in ingress.detail) == ("fail", True)


def test_failed_port_forward_fails_the_urls(profile_factory, fake_runner, env_factory, monkeypatch):
    fake_runner.answers.update(HEALTHY)
    env = env_factory(profile_factory())

    def console_urls():
        raise KubeError(["kubectl", "port-forward"], "no pods")

    monkeypatch.setattr(env, "console_urls", console_urls)
    assert statuses(doctor.run_checks(env, which=which_all))["port-forward"] == "fail"


def test_secrets_resolve_or_fail_with_the_cluster(profile_factory, fake_runner, env_factory):
    fake_runner.answers.update(HEALTHY)
    secrets = {"pw": {"k8s_secret": {"name": "s", "key": "k"}}, "gone": {"k8s_secret": {"name": "t", "key": "k"}}}
    env = env_factory(profile_factory(urls={}, secrets=secrets), environ={env_var_name("pw"): "s3cret"})
    checks = {c.name: c for c in doctor.run_checks(env, which=which_all)}
    assert (checks["secret pw"].status, checks["secret pw"].detail) == ("ok", "k8s_secret")
    assert checks["secret gone"].status == "fail"


def test_a_browser_build_missing_from_disk_fails_with_the_install_command(fake_runner, env_factory, tmp_path):
    (tmp_path / "chromium-1254").mkdir()
    shell = tmp_path / "chromium_headless_shell-1254"
    fake_runner.answers["install --dry-run chromium"] = (
        0,
        f"Install location: {tmp_path / 'chromium-1254'}\nInstall location: {shell}\n",
    )
    checks = doctor.run_checks(env_factory(), which=which_all)
    browser = next(c for c in checks if c.name == "browser")
    assert (browser.status, browser.detail) == ("fail", "not installed: chromium_headless_shell-1254")
    assert "-m playwright install chromium" in browser.hint


def _healthy(fake_runner):
    fake_runner.answers.update(
        {
            "config get-contexts": (0, "ctx\n"),
            "get --raw /readyz": (0, "ok"),
            "get lease podiumd-tests-lock": (0, ""),
            "get namespace podiumd": (0, "namespace/podiumd"),
            "get deployments": (0, json.dumps({"items": []})),
            "get statefulsets": (0, json.dumps({"items": []})),
        }
    )


@pytest.mark.parametrize(
    ("action", "status"), [("present", "ok"), ("missing", "fail"), ("skipped", "skip"), ("failed", "warn")]
)
def test_the_infra_check_reports_the_mock_server_step(
    action, status, profile_factory, fake_runner, env_factory, monkeypatch
):
    _healthy(fake_runner)
    monkeypatch.setattr(runner, "check", lambda _env, steps: [Outcome(steps[0].name, action, "why")])
    profile = profile_factory(urls={}, allowed_tiers=["smoke", "core"])
    checks = doctor.run_checks(env_factory(profile), which=which_all, infra=True)
    check = next(c for c in checks if c.name == "bootstrap infra-mock-server")
    assert check.status == status
    if status == "fail":
        assert check.hint == "run `podiumd-tests bootstrap --env test-env --step infra-mock-server`"
    assert doctor.has_failure(checks) is (status == "fail")


def test_the_infra_check_skips_a_smoke_only_environment_and_runs_only_when_asked(fake_runner, env_factory, monkeypatch):
    _healthy(fake_runner)
    monkeypatch.setattr(runner, "check", lambda _env, _steps: pytest.fail("a smoke-only environment is not checked"))
    checks = doctor.run_checks(env_factory(), which=which_all, infra=True)
    assert statuses(checks)["bootstrap infra-mock-server"] == "skip"
    assert "bootstrap infra-mock-server" not in statuses(doctor.run_checks(env_factory(), which=which_all))


def _zac_env(profile_factory, fake_runner, env_factory, **profile):
    _healthy(fake_runner)
    fake_runner.answers["get deployments"] = (0, json.dumps({"items": [workload("Deployment", "zac", 1, 1)]}))
    profile = profile_factory(urls={"zac": "https://zac.example.test"}, allowed_tiers=["smoke", "core"], **profile)
    return env_factory(profile, environ={env_var_name(ADMIN.store_key): "pw"})


@pytest.mark.parametrize(
    ("bootstrap", "hint"),
    [
        ({"wiring": True}, "run `podiumd-tests bootstrap --env test-env`"),
        ({"wiring": False}, "PABC maps none of its realm roles to a ZAC role"),
    ],
)
def test_zac_users_warns_with_the_fix_for_a_user_zac_refuses(
    bootstrap, hint, profile_factory, fake_runner, env_factory, fake_http, monkeypatch
):
    monkeypatch.setattr(runner, "check", lambda _env, steps: [Outcome(step.name, "present") for step in steps])
    monkeypatch.setattr(doctor, "zac_session", lambda *_args: requests.Session())
    fake_http({"/rest/identity/loggedInUser": (403, {})})
    env = _zac_env(profile_factory, fake_runner, env_factory, bootstrap=bootstrap)
    check = next(c for c in doctor.run_checks(env, which=which_all, infra=True) if c.name == "zac users")
    assert (check.status, check.detail) == ("warn", f"{NO_ROLE}: ptest-bootstrap-admin")
    assert check.hint.startswith(hint)


def test_zac_users_reports_a_failed_login_and_passes_users_with_a_role(
    profile_factory, fake_runner, env_factory, fake_http, monkeypatch
):
    fake_http({"/rest/identity/loggedInUser": (200, {"id": "ptest-bootstrap-admin"})})
    env = _zac_env(profile_factory, fake_runner, env_factory)
    monkeypatch.setattr(doctor, "zac_session", lambda *_args: requests.Session())
    assert doctor.zac_users(env) == doctor.Check("zac users", "ok", "1 with a ZAC role")

    def refused_login(*_args):
        msg = "no login form"
        raise TokenError(msg)

    monkeypatch.setattr(doctor, "zac_session", refused_login)
    assert doctor.zac_users(env) == doctor.Check("zac users", "warn", "ptest-bootstrap-admin: no login form")


def test_zac_users_skips_without_zac_or_bootstrapped_users(profile_factory, fake_runner, env_factory):
    _healthy(fake_runner)
    assert doctor.zac_users(env_factory(profile_factory(urls={}))).status == "skip"
    fake_runner.answers["get deployments"] = (0, json.dumps({"items": [workload("Deployment", "zac", 1, 1)]}))
    check = doctor.zac_users(env_factory(profile_factory(urls={"zac": "https://zac.example.test"})))
    assert (check.status, check.detail) == ("skip", "none bootstrapped; run `podiumd-tests bootstrap --env test-env`")


@pytest.mark.parametrize(
    ("failed", "unreachable", "stops"),
    [
        (["url openbao"], ["openbao"], False),
        (["url openbao", "url keycloak"], ["openbao", "keycloak"], True),
        (["url openbao", "secret zac_admin"], ["openbao"], True),
        ([], [], False),
    ],
)
def test_a_run_goes_on_past_failed_url_checks_of_components_other_than_keycloak(failed, unreachable, stops):
    checks = [doctor.Check("url openzaak", "ok"), *(doctor.Check(name, "fail", "why") for name in failed)]
    assert doctor.unreachable_components(checks) == dict.fromkeys(unreachable, "not reachable: why")
    assert doctor.is_run_blocked(checks) is stops


FREE = doctor.Check("lock", "ok", "free")


def test_a_writing_tier_fails_on_a_browser_that_does_not_start(monkeypatch, env_factory):
    monkeypatch.setattr(doctor, "start_problem", lambda _env: "libatk-1.0.so.0: cannot open shared object file")
    found = doctor.for_writing_tier(env_factory(), [doctor.Check("lock", "ok", "free")], ())
    assert statuses(found) == {"lock": "ok", "browser start": "fail", "bootstrap": "skip"}
    assert "playwright install-deps chromium" in found[1].hint


@pytest.mark.parametrize(
    ("checks", "actions", "expected"),
    [
        ([doctor.Check("lock", "warn", "held by kees")], [], {"lock": "fail", "bootstrap": "skip"}),
        ([FREE], ["missing", "skipped"], {"lock": "ok", "bootstrap": "fail"}),
        ([FREE], ["present", "missing"], {"lock": "ok", "bootstrap": "fail"}),
        ([FREE], ["present", "skipped"], {"lock": "ok", "bootstrap": "ok"}),
        ([FREE], ["skipped", "skipped"], {"lock": "ok", "bootstrap": "skip"}),
    ],
    ids=["lock held", "never bootstrapped", "steps missing", "in place", "not allowed"],
)
def test_a_writing_tier_needs_a_free_lock_and_a_bootstrapped_environment(
    monkeypatch, env_factory, checks, actions, expected
):
    outcomes = [Outcome(f"step-{number}", action) for number, action in enumerate(actions)]
    monkeypatch.setattr(runner, "check", lambda _env, _steps: outcomes)
    monkeypatch.setattr(record, "describe", lambda _kube: "RECORD")
    found = doctor.for_writing_tier(env_factory(), checks, ())
    assert found[-1].detail.endswith("; RECORD") == ("present" in actions)
    assert statuses(found) == expected
    bootstrap = found[-1]
    assert (bootstrap.status == "fail") == (bootstrap.hint == "run `podiumd-tests bootstrap --env test-env`")


def _vpn_plan(monkeypatch, plan):
    monkeypatch.setattr(vpn_routes, "plan_routes", lambda *_args, **_kwargs: plan)


def test_vpn_routes_fail_when_an_address_bypasses_the_vpn(monkeypatch, env_factory):
    targets = {"10.0.0.9": "kees00 zac.kees.test"}
    _vpn_plan(monkeypatch, vpn_routes.RoutePlan("tun0", targets, targets, []))
    check = doctor.vpn_check(env_factory())[0]
    assert (check.status, check.detail) == ("fail", "not through tun0: kees00 zac.kees.test")
    assert "env routes --env test-env | sudo sh" in check.hint


def test_vpn_routes_pass_or_stay_silent(monkeypatch, env_factory):
    targets = {"10.0.0.9": "kees00 zac.kees.test"}
    _vpn_plan(monkeypatch, vpn_routes.RoutePlan("tun0", targets, {}, ["kees00: x.test does not resolve"]))
    assert [check.status for check in doctor.vpn_check(env_factory())] == ["warn", "ok"]
    _vpn_plan(monkeypatch, vpn_routes.RoutePlan("", {}, {}, []))
    assert doctor.vpn_check(env_factory()) == []


def test_a_refused_ipv6_source_switches_the_run_to_ipv4(monkeypatch, env_factory):
    targets = {"10.0.0.9": "ontw-x zac.x.test"}
    _vpn_plan(monkeypatch, vpn_routes.RoutePlan("tun0", targets, {}, []))
    monkeypatch.setattr(vpn_routes, "refused_ipv6_source", lambda *_: "2a02:1d8:0:103a::1000")
    monkeypatch.setattr(socket, "getaddrinfo", socket.getaddrinfo)
    environ = {}
    check = doctor.vpn_check(env_factory(), environ)[-1]
    assert (check.name, check.status) == ("vpn ipv6", "warn")
    assert check.detail == "source 2a02:1d8:0:103a::1000 is not on the admin IP allowlist: this run uses IPv4"
    assert environ == {vpn_routes.IPV4_ONLY: "1"}
    assert socket.getaddrinfo is vpn_routes.ipv4_getaddrinfo


def test_vpn_routes_skip_on_an_azure_devops_agent(monkeypatch, env_factory):
    _vpn_plan(monkeypatch, None)
    check = doctor.vpn_check(env_factory(), {"TF_BUILD": "True"})[0]
    assert (check.status, check.detail) == ("skip", "the Azure DevOps agent runs inside the network: no VPN")


def test_vpn_routes_fail_without_a_vpn(monkeypatch, env_factory):
    def no_tun(*_args, **_kwargs):
        raise ProcessError(["ip"], "found none: is the VPN up?")

    monkeypatch.setattr(vpn_routes, "plan_routes", no_tun)
    assert doctor.vpn_check(env_factory())[0].hint == "connect the VPN"
