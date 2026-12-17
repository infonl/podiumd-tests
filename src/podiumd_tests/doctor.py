"""Read-only preflight checks: can a run against this environment work?

Each check gives ok, warn, fail or skip (a check it depends on failed).
Any fail means exit code 2. A run goes on past a failed URL check of a component other than Keycloak:
the tests that require the component skip.
"""

from __future__ import annotations

import re
import shlex
import shutil
import socket
import sys
import threading
import time

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Literal

import requests

from podiumd_tests import vpn_routes
from podiumd_tests.auth.keycloak import TokenError
from podiumd_tests.bootstrap import record
from podiumd_tests.bootstrap import runner
from podiumd_tests.bootstrap.names import ZAC_BASE_ROLES
from podiumd_tests.bootstrap.steps import ADMIN
from podiumd_tests.bootstrap.steps import ZAC_ROLE_USERS
from podiumd_tests.browser import start_problem
from podiumd_tests.cilium import CILIUM
from podiumd_tests.cilium import HUBBLE
from podiumd_tests.cilium import agent_pods
from podiumd_tests.components import deployed_components
from podiumd_tests.credentials import SecretError
from podiumd_tests.kube import KubeError
from podiumd_tests.kube import context_names
from podiumd_tests.kube import refresh_context
from podiumd_tests.lock import lease_holder
from podiumd_tests.mock_server import MockServer
from podiumd_tests.process import ProcessError
from podiumd_tests.process import run_checked
from podiumd_tests.responses import get_root
from podiumd_tests.responses import is_server_error
from podiumd_tests.responses import url_host
from podiumd_tests.workloads import replica_drift
from podiumd_tests.workloads import unhealthy_pods
from podiumd_tests.workloads import unready_workloads
from podiumd_tests.zac import NO_ROLE
from podiumd_tests.zac import has_role
from podiumd_tests.zac import role_fix
from podiumd_tests.zac import zac_session

if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Iterable
    from collections.abc import Sequence

    from podiumd_tests.bootstrap.keycloak import KeycloakUser
    from podiumd_tests.environment import Environment

    Resolver = Callable[[str], object]

Status = Literal["ok", "warn", "fail", "skip"]
# glibc retries an unanswered DNS query after 5 s; leave room for one retry on a cold resolver cache.
DNS_TIMEOUT = 12.0
HTTP_TIMEOUT = (5, 10)  # connect, read
DOWN_HINT = "environment down or DNS removed? (scheduled shutdown)"
URL_CHECK = "url "
LOCK = "lock"
VPN = "vpn routes"
IPV6 = "vpn ipv6"
BOOTSTRAP = "bootstrap"
# Nearly every test logs in through Keycloak.
NEEDED_BY_EVERY_RUN = "keycloak"
SYMBOLS: dict[Status, str] = {"ok": "✔", "warn": "!", "fail": "✘", "skip": "-"}
BROWSER_INSTALL = (sys.executable, "-m", "playwright", "install", "chromium")
# Needs root: the system libraries of Chromium.
BROWSER_LIBRARIES = "playwright install-deps chromium"
INSTALL_LOCATION = re.compile(r"Install location:\s+(\S+)")


@dataclass(frozen=True)
class Check:
    """Result of one preflight check."""

    name: str
    status: Status
    detail: str = ""
    hint: str = ""


def _kubectl(which: Callable[[str], str | None]) -> Check:
    path = which("kubectl")
    return Check("tool kubectl", "ok", path) if path else Check("tool kubectl", "fail", "not on PATH")


def _cluster(env: Environment) -> list[Check]:
    # In direct mode the URLs work without the cluster: no access only skips the cluster tests.
    no_access: Status = "fail" if env.profile.access.mode == "host-header" else "warn"
    context = env.profile.kube.context
    try:
        known = context_names(env.kube.runner)
    except KubeError as exc:
        return [Check("kube context", "fail", str(exc))]
    refreshed = "" if context in known else _refresh(env)
    if context not in known and not refreshed:
        hint = "add it with `az aks get-credentials` or `minikube start`; without it cluster tests skip"
        return [Check("kube context", no_access, f"{context} not in kubeconfig", hint)]
    checks = [Check("kube context", "ok", context)]
    unreachable = _api_error(env)
    # A new cluster (fresh install, minikube restart) has a new API address under the same context name.
    if unreachable and not refreshed:
        refreshed = _refresh(env)
        if refreshed:
            unreachable = _api_error(env)
    if unreachable:
        checks.append(Check("kube API", no_access, unreachable, "cluster stopped or deleted? (scheduled shutdown)"))
        return checks
    checks.extend(
        (
            Check("kube API", "ok", f"readyz; context rewritten by {refreshed}" if refreshed else "readyz"),
            _lock(env),
        )
    )
    checks.extend(check for namespace in env.namespaces for check in _namespace(env, namespace))
    return checks


def vpn_check(env: Environment, environ: dict[str, str] | None = None) -> list[Check]:
    """Whether the addresses the environment admits only from the VPN go through it; no check where there are none."""
    inside = vpn_routes.inside_network(environ)
    if inside:
        return [Check(VPN, "skip", inside)]
    hint = f"run `podiumd-tests env routes --env {env.profile.name} | sudo sh`"
    try:
        plan = vpn_routes.plan_routes([env.profile], runner=env.kube.runner)
    except ProcessError as exc:
        return [Check(VPN, "fail", str(exc), "connect the VPN")]
    checks = [Check(VPN, "warn", problem) for problem in plan.problems]
    if plan.missing:
        detail = f"not through {plan.device}: {', '.join(sorted(set(plan.missing.values())))}"
        return [*checks, Check(VPN, "fail", detail, hint)]
    if plan.targets:
        checks.append(Check(VPN, "ok", f"{len(plan.targets)} address(es) through {plan.device}"))
    return [*checks, *_ipv6_check(env, environ)]


def _ipv6_check(env: Environment, environ: dict[str, str] | None) -> list[Check]:
    """Switch the run to IPv4 when the admin IP allowlist refuses this machine's IPv6 source."""
    source = vpn_routes.refused_ipv6_source(env.profile, env.kube.runner)
    if not source:
        return []
    vpn_routes.switch_to_ipv4(environ)
    detail = f"source {source} is not on the admin IP allowlist: this run uses IPv4"
    return [Check(IPV6, "warn", detail, "add the VPN's IPv6 network to the allowlist")]


def _namespace(env: Environment, namespace: str) -> list[Check]:
    try:
        env.kube.run("get", "namespace", namespace, "-o", "name")
    except KubeError as exc:
        return [Check(f"namespace {namespace}", "fail", str(exc))]
    return [Check(f"namespace {namespace}", "ok"), _workloads(env, namespace)]


def _refresh(env: Environment) -> str:
    """Rewrite the profile's context from its cluster; the command run, or "" when there is none or it failed."""
    commands = env.profile.context_refresh
    if commands is None:
        return ""
    try:
        refresh_context(commands, env.kube.runner)
    except KubeError:
        return ""
    return " ".join(commands[0][:3])


def _api_error(env: Environment) -> str:
    try:
        env.kube.api_reachable()
    except KubeError as exc:
        return str(exc)
    return ""


def _lock(env: Environment) -> Check:
    if env.profile.is_smoke_only:
        return Check(LOCK, "skip", f"{env.profile.name} is smoke-only: no run takes the lock")
    try:
        current = lease_holder(env.kube)
    except KubeError as exc:
        return Check(LOCK, "warn", f"cannot read the lease: {exc}", "writing runs need RBAC on leases")
    if current:
        return Check(LOCK, "warn", f"held by {current}", "writing runs refuse until it is free")
    return Check(LOCK, "ok", "free")


def _workloads(env: Environment, namespace: str) -> Check:
    items = env.workloads([namespace])
    not_ready = unready_workloads(items)
    if not_ready:
        return Check(f"workloads {namespace}", "warn", f"not ready: {', '.join(not_ready)}")
    try:
        drift = replica_drift(env, [namespace])
    except KubeError as exc:
        return Check(f"workloads {namespace}", "warn", f"{len(items)} ready; Helm releases unreadable: {exc}")
    if drift:
        hint = f"a test left it scaled? `podiumd-tests sweep --env {env.profile.name}`, or redeploy"
        return Check(f"workloads {namespace}", "warn", f"replicas differ from Helm: {', '.join(drift)}", hint)
    return Check(f"workloads {namespace}", "ok", f"{len(items)} ready")


def _getaddrinfo(host: str) -> None:
    socket.getaddrinfo(host, None)


def resolve_all(hosts: Iterable[str], resolve: Resolver = _getaddrinfo, timeout: float = DNS_TIMEOUT) -> dict[str, str]:
    """Look up all hosts in parallel; the error per host, "" when it resolved.

    The system resolver has no timeout and can take 10-20 s per unknown host;
    daemon threads let doctor stop at the deadline without keeping the process alive.
    """
    results: dict[str, str] = {}

    def lookup(host: str) -> None:
        try:
            resolve(host)
        except OSError as exc:
            results[host] = f"DNS lookup failed: {exc}"
        else:
            results[host] = ""

    unique = set(hosts)
    threads = [threading.Thread(target=lookup, args=(host,), daemon=True) for host in unique]
    for thread in threads:
        thread.start()
    deadline = time.monotonic() + timeout
    for thread in threads:
        thread.join(max(0, deadline - time.monotonic()))
    done = dict(results)
    return {host: done.get(host, f"DNS lookup gave no answer within {timeout:g}s") for host in unique}


def _url_name(component: str) -> str:
    return f"{URL_CHECK}{component}"


def _url_check(session: requests.Session, component: str, url: str, target: str) -> Check:
    name = _url_name(component)
    try:
        response = get_root(session, target, HTTP_TIMEOUT)
    except requests.exceptions.SSLError as exc:
        return Check(name, "fail", f"{url}: TLS error: {exc}")
    except requests.exceptions.ConnectTimeout:
        return Check(name, "fail", f"{url}: no connection within {HTTP_TIMEOUT[0]}s", DOWN_HINT)
    except requests.exceptions.RequestException as exc:
        return Check(name, "fail", f"{url}: {type(exc).__name__}")
    status: Status = "fail" if is_server_error(response) else "ok"
    return Check(name, status, f"{url}: HTTP {response.status_code}")


def _urls(env: Environment, resolve: Resolver) -> list[Check]:
    try:
        session = env.session()
    except KubeError as exc:
        return [Check("ingress IP", "fail", str(exc))]
    try:
        with env.console_urls() as console:
            return _url_checks(env, session, console, resolve)
    except KubeError as exc:
        return [Check("port-forward", "fail", str(exc))]


def _url_checks(env: Environment, session: requests.Session, console: dict[str, str], resolve: Resolver) -> list[Check]:
    urls = sorted(env.profile.urls.items())
    # In host-header mode the requests go to the ingress IP; the hosts need not resolve.
    dns_errors: dict[str, str] = {}
    if env.profile.access.mode == "direct":
        dns_errors = resolve_all((url_host(console[component]) for component, _ in urls), resolve)
    checks: dict[str, Check] = {}
    reachable: list[tuple[str, str]] = []
    absent = _not_deployed(env)
    for component, url in urls:
        error = dns_errors.get(url_host(console[component]), "")
        if component in absent:
            checks[component] = Check(_url_name(component), "skip", absent[component])
        elif error:
            checks[component] = Check(_url_name(component), "fail", f"{url}: {error}", DOWN_HINT)
        else:
            reachable.append((component, url))
    if reachable:
        with ThreadPoolExecutor(max_workers=min(len(reachable), 16)) as pool:
            futures = {
                component: pool.submit(_url_check, session, component, url, console[component])
                for component, url in reachable
            }
            checks.update({component: future.result() for component, future in futures.items()})
    return [checks[component] for component, _ in urls]


def _not_deployed(env: Environment) -> dict[str, str]:
    """Components with a URL in the profile but no deployment: their checks skip, as their tests do."""
    reasons = env.capabilities.reasons
    return {
        component: reasons[component]
        for component in env.profile.urls
        if component in reasons and component not in env.capabilities.present
    }


def _secrets(env: Environment, *, cluster_ok: bool) -> list[Check]:
    absent = _not_deployed(env) if cluster_ok else {}
    return [_secret(env, name, absent, cluster_ok=cluster_ok) for name in env.credentials.names]


def _secret(env: Environment, name: str, absent: dict[str, str], *, cluster_ok: bool) -> Check:
    spec = env.profile.secrets[name]
    if not cluster_ok and spec.is_in_cluster:
        return Check(f"secret {name}", "skip", "no cluster")
    # The deployment or Secret it is read from names its component (contact-web: kiss, omc: omc).
    owners = deployed_components([spec.options.get("deployment") or spec.options.get("name") or ""])
    if owners & absent.keys():
        return Check(f"secret {name}", "skip", absent[min(owners & absent.keys())])
    try:
        env.credentials.get(name)
    except SecretError as exc:
        return Check(f"secret {name}", "fail", str(exc))
    return Check(f"secret {name}", "ok", env.profile.secrets[name].source)


def _capabilities(env: Environment) -> Check:
    caps = env.capabilities
    absent = sorted(set(caps.reasons))
    present = ", ".join(sorted(caps.present)) or "none"
    detail = f"present: {present}"
    if absent:
        detail = f"{detail}; absent: {', '.join(absent)}"
    return Check("capabilities", "ok", detail)


def _cilium(env: Environment) -> Check:
    caps = env.capabilities
    if CILIUM not in caps.present:
        return Check("cilium", "skip", caps.reasons.get(CILIUM, ""))
    agents = agent_pods(env.kube)
    problems = unhealthy_pods(agents)
    if problems:
        return Check("cilium", "warn", "; ".join(problems), "pod traffic on those nodes may fail")
    hubble = "Hubble relay present" if HUBBLE in caps.present else "no Hubble"
    return Check("cilium", "ok", f"{len(agents)} agents ready; {hubble}")


def _browser(env: Environment) -> Check:
    """Check that the browser builds the installed playwright needs are on disk; a new playwright needs new ones."""
    dry_run = [*BROWSER_INSTALL[:-1], "--dry-run", BROWSER_INSTALL[-1]]
    hint = f"run `{shlex.join(BROWSER_INSTALL)}`"
    try:
        planned = run_checked(env.kube.runner, dry_run, 60)
    except ProcessError as exc:
        return Check("browser", "fail", str(exc), hint)
    locations = [Path(found) for found in INSTALL_LOCATION.findall(planned)]
    missing = [location.name for location in locations if not location.is_dir()]
    if missing:
        return Check("browser", "fail", f"not installed: {', '.join(missing)}", hint)
    return Check("browser", "ok", ", ".join(location.name for location in locations))


def _infra(env: Environment) -> Check:
    """Check that the mock server runs this checkout's code; a change in infra/ needs its bootstrap step again."""
    step = MockServer()
    name = f"bootstrap {step.name}"
    if env.profile.is_smoke_only:
        return Check(name, "skip", f"{env.profile.name} is smoke-only: never bootstrapped")
    outcome = runner.check(env, [step])[0]
    if outcome.action == "present":
        return Check(name, "ok", "current")
    if outcome.action == "missing":
        hint = f"run `podiumd-tests bootstrap --env {env.profile.name} --step {step.name}`"
        return Check(name, "fail", "missing, or older than infra/ in this checkout", hint)
    return Check(name, "skip" if outcome.action == "skipped" else "warn", outcome.detail)


def zac_users(env: Environment) -> Check:
    """Check that ZAC gives each bootstrapped test user of the ZAC tests a role; without one, those tests skip."""
    name = "zac users"
    if "zac" not in env.capabilities.present:
        return Check(name, "skip", env.capabilities.reasons.get("zac", ""))
    # A plus role alone (brp_zoeken) gives no access.
    wanted = (ADMIN, *(ZAC_ROLE_USERS[role] for role in ZAC_BASE_ROLES))
    users = [user for user in wanted if env.credentials.is_configured(user.store_key)]
    if not users:
        return Check(name, "skip", f"none bootstrapped; run `podiumd-tests bootstrap --env {env.profile.name}`")
    zac_url = env.profile.urls["zac"]

    def login_error(user: KeycloakUser) -> str | None:
        """Return the login's error; None when ZAC refuses the user, "" when it gives a role."""
        try:
            http = zac_session(env, user.username, env.credentials.get(user.store_key))
        except (requests.RequestException, TokenError) as exc:
            return f"{user.username}: {exc}"
        return "" if has_role(http, zac_url) else None

    with ThreadPoolExecutor(max_workers=len(users)) as pool:
        errors = list(pool.map(login_error, users))
    no_role = [user.username for user, error in zip(users, errors, strict=True) if error is None]
    problems = [error for error in errors if error]
    if no_role:
        problems.insert(0, f"{NO_ROLE}: {', '.join(no_role)}")
    if problems:
        return Check(name, "warn", "; ".join(problems), role_fix(env.profile) if no_role else "")
    return Check(name, "ok", f"{len(users)} with a ZAC role")


def run_checks(
    env: Environment,
    which: Callable[[str], str | None] = shutil.which,
    resolve: Resolver = _getaddrinfo,
    *,
    infra: bool = False,
) -> list[Check]:
    """Run all preflight checks; dependent checks are skipped after a failure.

    infra: also check what bootstrap creates and tiers beyond smoke need: the mock server, the ZAC test users' roles.
    """
    checks = [Check("profile", "ok", str(env.profile.path or env.profile.name))]
    if env.detected_urls:
        checks.append(Check("urls from the cluster", "ok", ", ".join(sorted(env.detected_urls))))
    checks.append(_kubectl(which))
    if any(check.status == "fail" and check.name == "tool kubectl" for check in checks):
        return [*checks, Check("cluster", "skip", "kubectl missing")]
    checks += vpn_check(env)
    cluster = _cluster(env)
    checks += cluster
    cluster_ok = all(check.status == "ok" for check in cluster if check.name in {"kube context", "kube API"})
    checks += (
        _urls(env, resolve)
        if cluster_ok or env.profile.access.mode == "direct"
        else [Check("urls", "skip", "no cluster")]
    )
    checks += _secrets(env, cluster_ok=cluster_ok)
    # Without cluster access the capabilities come from the profile alone (and "cluster" is absent).
    checks.append(_capabilities(env))
    checks.append(_browser(env))
    if cluster_ok:
        checks.append(_cilium(env))
        if infra:
            checks.extend((_infra(env), zac_users(env)))
    return [Check(check.name, check.status, env.redactor.redact(check.detail), check.hint) for check in checks]


def for_writing_tier(env: Environment, checks: list[Check], steps: Sequence[runner.Step]) -> list[Check]:
    """Return the checks as a run that changes the environment needs them.

    A lock that is not free fails, and so does a browser that does not start: bootstrap's checks and the UI tests
    need it. Check "bootstrap" fails when a step is missing: the tests that need it fail at setup.
    """
    strict = [
        replace(check, status="fail") if check.name == LOCK and check.status == "warn" else check for check in checks
    ]
    problem = "" if has_failure(strict) else start_problem(env)
    if problem:
        hint = f"install Chromium's system libraries: `{BROWSER_LIBRARIES}`"
        strict.append(Check("browser start", "fail", problem, hint))
    if has_failure(strict):
        return [*strict, Check(BOOTSTRAP, "skip", "after the failed checks")]
    outcomes = runner.check(env, steps)
    actions = {outcome.step: outcome.action for outcome in outcomes}
    missing = sorted(
        f"{outcome.step} ({outcome.detail})" if outcome.detail else outcome.step
        for outcome in outcomes
        if outcome.action == "missing"
    )
    hint = f"run `podiumd-tests bootstrap --env {env.profile.name}`"
    if set(actions.values()) <= {"skipped"}:
        return [*strict, Check(BOOTSTRAP, "skip", outcomes[0].detail if outcomes else "no steps")]
    if "present" not in actions.values():
        return [*strict, Check(BOOTSTRAP, "fail", "no step is in place", hint)]
    since = record.describe(env.kube)
    if missing:
        return [*strict, Check(BOOTSTRAP, "fail", f"missing: {', '.join(missing)}; {since}", hint)]
    return [*strict, Check(BOOTSTRAP, "ok", f"{len(actions)} steps checked; {since}")]


def has_failure(checks: list[Check]) -> bool:
    """Return True when any check failed."""
    return any(check.status == "fail" for check in checks)


def unreachable_components(checks: list[Check]) -> dict[str, str]:
    """Return the reason per component whose URL check failed."""
    return {
        check.name.removeprefix(URL_CHECK): f"not reachable: {check.detail}"
        for check in checks
        if check.status == "fail" and check.name.startswith(URL_CHECK)
    }


def is_run_blocked(checks: list[Check]) -> bool:
    """Return True when a check failed that a run cannot go on past: any but a URL check, and Keycloak's."""
    failed = sum(check.status == "fail" for check in checks)
    unreachable = unreachable_components(checks)
    return failed > len(unreachable) or NEEDED_BY_EVERY_RUN in unreachable


def checklist(checks: list[Check]) -> str:
    """Checklist text for the terminal, with hints for failures and warnings."""
    width = max((len(check.name) for check in checks), default=0)
    lines: list[str] = []
    for check in checks:
        name = check.name.ljust(width)
        line = f"{SYMBOLS[check.status]} {name}  {check.detail}".rstrip()
        if check.hint and check.status in {"fail", "warn"}:
            line = f"{line}\n  {' ' * width}  hint: {check.hint}"
        lines.append(line)
    return "\n".join(lines)
