"""Routes through the VPN for the addresses an environment admits only from the VPN.

ExternalsPodiumD's kube API servers admit only the VPN. An environment with an admin IP allowlist
(profile setting admin_allowlist_filter) admits its admin pages only from the VPN; minikube is local.
"""

from __future__ import annotations

import ipaddress
import itertools
import os
import platform
import socket

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from podiumd_tests import ci
from podiumd_tests.json_data import entries
from podiumd_tests.json_data import section
from podiumd_tests.kube import Kube
from podiumd_tests.kube import KubeError
from podiumd_tests.kube import cluster_service
from podiumd_tests.process import ProcessError
from podiumd_tests.process import run_checked
from podiumd_tests.process import run_process

if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Mapping
    from collections.abc import MutableMapping

    from podiumd_tests.config import Profile
    from podiumd_tests.process import Runner

KUBECONFIG_TIMEOUT = 30
# Set when the edge refuses this machine's IPv6 source; the run's processes (xdist workers, Chromium) then use IPv4.
IPV4_ONLY = "PODIUMD_TESTS_IPV4_ONLY"
type Resolver = Callable[[str], list[str]]
type Network = ipaddress.IPv4Network | ipaddress.IPv6Network


def _addresses(host: str, family: socket.AddressFamily) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, None, family)
    except OSError:
        return []
    return sorted({str(info[4][0]) for info in infos})


def ipv4_addresses(host: str) -> list[str]:
    """IPv4 addresses of a host; none when it does not resolve."""
    return _addresses(host, socket.AF_INET)


def ipv6_addresses(host: str) -> list[str]:
    """IPv6 addresses of a host; none when it does not resolve."""
    return _addresses(host, socket.AF_INET6)


def _api_server(profile: Profile, runner: Runner) -> set[str]:
    """Return the AKS API server of an ExternalsPodiumD profile, from its kubeconfig context; none for other estates.

    The kubeconfig, not `az aks show`: a pipeline agent has the context but no az login.
    """
    if profile.estate != "externals" or profile.kube.aks is None:
        return set()
    command = ["kubectl", "config", "view", "--minify", "--context", profile.kube.context]
    server = run_checked(runner, [*command, "-o", "jsonpath={.clusters[0].cluster.server}"], KUBECONFIG_TIMEOUT)
    return {urlsplit(server.strip()).hostname or ""}


def _edge(profile: Profile) -> set[str]:
    """Return the hosts of the profile's URLs when it has an admin IP allowlist; minikube is local."""
    if profile.estate == "minikube" or not profile.settings.get("admin_allowlist_filter"):
        return set()
    public = [url for url in profile.urls.values() if not cluster_service(url)]
    return {urlsplit(url).hostname or "" for url in public}


def inside_network(environ: dict[str, str] | None = None) -> str:
    """Return why this machine needs no VPN: the Azure DevOps agent runs inside the network; "" elsewhere."""
    return "the Azure DevOps agent runs inside the network: no VPN" if ci.runner(environ) == "azure" else ""


def vpn_hosts(profile: Profile, runner: Runner) -> list[str]:
    """Hosts of the environment that admit only the VPN."""
    return sorted(host for host in _api_server(profile, runner) | _edge(profile) if host)


def _hosts_or_error(profile: Profile, runner: Runner) -> list[str] | str:
    try:
        return vpn_hosts(profile, runner)
    except ProcessError as exc:
        return str(exc)


def route_targets(
    profiles: list[Profile], runner: Runner = run_process, resolve: Resolver = ipv4_addresses
) -> tuple[dict[str, str], list[str]]:
    """Address to route per VPN host of the profiles, labelled with the host; and the profiles that failed, with why."""
    with ThreadPoolExecutor(max_workers=8) as pool:
        found = list(pool.map(_hosts_or_error, profiles, itertools.repeat(runner)))
    targets: dict[str, str] = {}
    problems: list[str] = []
    for profile, hosts in zip(profiles, found, strict=True):
        if isinstance(hosts, str):
            problems.append(f"{profile.name}: {hosts}")
            continue
        for host in hosts:
            addresses = resolve(host)
            problems.extend([] if addresses else [f"{profile.name}: {host} does not resolve"])
            targets.update({address: f"{profile.name} {host}" for address in addresses if address not in targets})
    ordered = sorted(targets, key=ipaddress.ip_address)
    return {address: targets[address] for address in ordered}, problems


def _allowed_networks(filter_object: dict[str, object]) -> list[Network]:
    """Return the public networks of the `allow` lines of an NGF SnippetsFilter."""
    snippets = entries(section(filter_object, "spec").get("snippets"))
    lines = [line.split() for snippet in snippets for line in str(snippet.get("value", "")).splitlines()]
    allowed = [row[1].rstrip(";") for row in lines if row[:1] == ["allow"]]
    networks = [ipaddress.ip_network(network, strict=False) for network in allowed]
    return [network for network in networks if network.is_global]


def _snippets_filters(profile: Profile, runner: Runner) -> list[dict[str, object]]:
    """Return the cluster's NGF SnippetsFilters; none where the cluster cannot be read."""
    try:
        return Kube(profile.kube.context, profile.kube.namespace, runner).items(
            "snippetsfilters.gateway.nginx.org", all_namespaces=True
        )
    except KubeError:
        return []


def _allowlist(profile: Profile, runner: Runner) -> list[Network]:
    """Return the public networks of the profile's admin IP allowlist; none where it has none or it is unreadable."""
    name = profile.settings.get("admin_allowlist_filter")
    if profile.estate == "minikube" or not name:
        return []
    found = [each for each in _snippets_filters(profile, runner) if section(each, "metadata").get("name") == name]
    return [network for each in found for network in _allowed_networks(each)]


def admitted_addresses(profiles: list[Profile], runner: Runner = run_process) -> list[str]:
    """Return one IPv4 address per public network on the profiles' admin IP allowlists; none where unreadable."""
    networks = {
        network
        for profile in profiles
        for network in _allowlist(profile, runner)
        if isinstance(network, ipaddress.IPv4Network)
    }
    return [str(network.network_address) for network in sorted(networks)]


def refused_ipv6_source(profile: Profile, runner: Runner = run_process, resolve: Resolver = ipv6_addresses) -> str:
    """Return this machine's IPv6 source to the edge when the admin IP allowlist does not admit it; "" otherwise.

    Linux only (`ip -6 route get`). Clients try IPv6 first, so the edge would refuse the admin pages.
    """
    edge = sorted(_edge(profile))
    address = next((each for host in edge for each in resolve(host)), "")
    if not address or platform.system() != "Linux":
        return ""
    try:
        route = run_checked(runner, ["ip", "-6", "route", "get", address], 10).split()
    except ProcessError:
        return ""
    networks = _allowlist(profile, runner)
    if "src" not in route[:-1] or not networks:
        return ""
    source = ipaddress.ip_address(route[route.index("src") + 1])
    return "" if any(source in network for network in networks) else str(source)


_GETADDRINFO = socket.getaddrinfo
type AddressInfo = tuple[socket.AddressFamily, socket.SocketKind, int, str, tuple[str, int] | tuple[str, int, int, int]]  # pylint: disable=no-member


def ipv4_getaddrinfo(  # noqa: PLR0913, PLR0917  # socket.getaddrinfo's signature
    host: bytes | str | None,
    port: bytes | str | int | None,
    family: int = 0,
    type: int = 0,  # noqa: A002  # pylint: disable=redefined-builtin
    proto: int = 0,
    flags: int = 0,
) -> list[AddressInfo]:
    """socket.getaddrinfo, IPv4 only when no family is given."""
    return _GETADDRINFO(host, port, family or socket.AF_INET, type, proto, flags)  # pyright: ignore[reportReturnType]


def is_ipv4_only(environ: Mapping[str, str] | None = None) -> bool:
    """Whether the run uses IPv4 only (IPV4_ONLY in the environment)."""
    values = os.environ if environ is None else environ
    return bool(values.get(IPV4_ONLY))


def use_ipv4(environ: Mapping[str, str] | None = None) -> None:
    """Resolve hosts to IPv4 only in this process when the run uses IPv4 only."""
    if is_ipv4_only(environ):
        socket.getaddrinfo = ipv4_getaddrinfo


def switch_to_ipv4(environ: MutableMapping[str, str] | None = None) -> None:
    """Make this run IPv4 only: this process, and the processes it starts (xdist workers, Chromium)."""
    values = os.environ if environ is None else environ
    values[IPV4_ONLY] = "1"
    use_ipv4(values)


def _linux_devices(output: str) -> list[str]:
    """Return the devices of `ip -o -4 addr show`: each line is one IPv4 address of a device."""
    return [row[1] for row in map(str.split, output.splitlines()) if len(row) > 1]


def _macos_devices(output: str) -> list[str]:
    """Return the devices of `ifconfig` that have an IPv4 address (an indented `inet` line)."""
    devices: list[str] = []
    device = ""
    for line in output.splitlines():
        if line and not line[0].isspace():
            device = line.split(":", 1)[0]
        elif line.split()[:1] == ["inet"]:
            devices.append(device)
    return devices


@dataclass(frozen=True)
class RouteTool:
    """How one operating system lists IPv4 devices and gets and adds a host route."""

    addresses: tuple[str, ...]
    devices: Callable[[str], list[str]]
    prefix: str
    route_get: tuple[str, ...]
    device_word: str
    add: str


LINUX = RouteTool(
    ("ip", "-o", "-4", "addr", "show"),
    _linux_devices,
    "tun",
    ("ip", "-4", "route", "get"),
    "dev",
    "ip route replace {address}/32 dev {device}",
)
# macOS has utun devices of its own (iCloud, Back to My Mac); only the VPN's has an IPv4 address.
MACOS = RouteTool(
    ("ifconfig",),
    _macos_devices,
    "utun",
    ("route", "-n", "get"),
    "interface:",
    "route -n add -host {address} -interface {device} || route -n change -host {address} -interface {device}",
)


def route_tool(system: str | None = None) -> RouteTool:
    """Return the route commands of this operating system (platform.system())."""
    return MACOS if (system or platform.system()) == "Darwin" else LINUX


def route_device(runner: Runner, address: str, tool: RouteTool = LINUX) -> str:
    """Return the device the address goes through; empty when the route names none."""
    route = run_checked(runner, [*tool.route_get, address], 10).split()
    if tool.device_word not in route[:-1]:
        return ""
    return route[route.index(tool.device_word) + 1]


def tun_device(
    runner: Runner = run_process, tool: RouteTool = LINUX, admitted: Callable[[], list[str]] | None = None
) -> str:
    """Return the VPN's device: the tun device with an IPv4 address; of several, the one routing the admitted addresses.

    The allowlists admit the VPN's egress, and a VPN pushes the routes to its own networks (the AKS API servers).
    admitted is called only when there are several devices: it reads every cluster.
    """
    command = list(tool.addresses)
    names = tool.devices(run_checked(runner, command, 10))
    devices = sorted({name for name in names if name.startswith(tool.prefix)})
    addresses = admitted() if len(devices) > 1 and admitted else []
    if addresses:
        routing = {route_device(runner, address, tool) for address in addresses}
        devices = [device for device in devices if device in routing] or devices
    if len(devices) != 1:
        fix = "pass --device" if devices else "is the VPN up?"
        msg = f"expected one {tool.prefix} device with an IPv4 address, found {', '.join(devices) or 'none'}: {fix}"
        raise ProcessError(command, msg)
    return devices[0]


def is_routed(runner: Runner, address: str, device: str, tool: RouteTool = LINUX) -> bool:
    """Whether the address already goes through the device."""
    return route_device(runner, address, tool) == device


@dataclass(frozen=True)
class RoutePlan:
    """The VPN device, the VPN-only addresses with their hosts, those not through the device yet, and what failed."""

    device: str
    targets: dict[str, str]
    missing: dict[str, str]
    problems: list[str]
    tool: RouteTool = LINUX

    @property
    def commands(self) -> list[str]:
        """Route command per missing address, with its host as comment."""
        return [
            f"{self.tool.add.format(address=address, device=self.device)}  # {label}"
            for address, label in self.missing.items()
        ]


def plan_routes(
    profiles: list[Profile],
    device: str = "",
    runner: Runner = run_process,
    tool: RouteTool | None = None,
    resolve: Resolver = ipv4_addresses,
) -> RoutePlan:
    """Return the route plan of the profiles; without VPN-only addresses it needs no VPN device.

    Raises ProcessError when the VPN device cannot be determined.
    """
    tool = tool or route_tool()
    targets, problems = route_targets(profiles, runner, resolve)
    if not targets:
        return RoutePlan(device, targets, {}, problems, tool)
    # Of several VPN devices, the one routing the allowlist's addresses, else the one routing a target already.
    device = device or tun_device(runner, tool, lambda: admitted_addresses(profiles, runner) or list(targets))
    missing = {address: label for address, label in targets.items() if not is_routed(runner, address, device, tool)}
    return RoutePlan(device, targets, missing, problems, tool)
