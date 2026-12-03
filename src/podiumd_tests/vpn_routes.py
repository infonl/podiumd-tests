"""Routes through the VPN for the addresses an environment admits only from the VPN.

ExternalsPodiumD's kube API servers admit only the VPN. An environment with an admin IP allowlist
(profile setting admin_allowlist_filter) admits its admin pages only from the VPN; minikube is local.
"""

from __future__ import annotations

import ipaddress
import itertools
import platform
import socket

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from podiumd_tests.kube import cluster_service
from podiumd_tests.process import ProcessError
from podiumd_tests.process import run_checked
from podiumd_tests.process import run_process

if TYPE_CHECKING:
    from collections.abc import Callable

    from podiumd_tests.config import Profile
    from podiumd_tests.process import Runner

AZ_TIMEOUT = 60
type Resolver = Callable[[str], list[str]]


def ipv4_addresses(host: str) -> list[str]:
    """IPv4 addresses of a host; none when it does not resolve."""
    try:
        infos = socket.getaddrinfo(host, None, socket.AF_INET)
    except OSError:
        return []
    return sorted({str(info[4][0]) for info in infos})


def _api_server(profile: Profile, runner: Runner) -> set[str]:
    """Return the AKS API server of an ExternalsPodiumD profile; none for other estates."""
    aks = profile.kube.aks
    if profile.estate != "externals" or aks is None:
        return set()
    cluster = ["--subscription", aks.subscription, "--resource-group", aks.resource_group, "--name", aks.name]
    return {run_checked(runner, ["az", "aks", "show", *cluster, "--query", "fqdn", "-o", "tsv"], AZ_TIMEOUT).strip()}


def _edge(profile: Profile) -> set[str]:
    """Return the hosts of the profile's URLs when it has an admin IP allowlist; minikube is local."""
    if profile.estate == "minikube" or not profile.settings.get("admin_allowlist_filter"):
        return set()
    public = [url for url in profile.urls.values() if not cluster_service(url)]
    return {urlsplit(url).hostname or "" for url in public}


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


def tun_device(runner: Runner = run_process, tool: RouteTool = LINUX) -> str:
    """Return the VPN's device: the only tun device with an IPv4 address."""
    command = list(tool.addresses)
    names = tool.devices(run_checked(runner, command, 10))
    devices = sorted({name for name in names if name.startswith(tool.prefix)})
    if len(devices) != 1:
        found = ", ".join(devices) or "none"
        msg = f"expected one {tool.prefix} device with an IPv4 address, found {found}: is the VPN up?"
        raise ProcessError(command, msg)
    return devices[0]


def is_routed(runner: Runner, address: str, device: str, tool: RouteTool = LINUX) -> bool:
    """Whether the address already goes through the device."""
    route = run_checked(runner, [*tool.route_get, address], 10).split()
    return tool.device_word in route and route[route.index(tool.device_word) + 1] == device


def route_commands(
    targets: dict[str, str], device: str, runner: Runner = run_process, tool: RouteTool = LINUX
) -> list[str]:
    """Route command per address that does not go through the device yet, with its host as comment."""
    return [
        f"{tool.add.format(address=address, device=device)}  # {label}"
        for address, label in targets.items()
        if not is_routed(runner, address, device, tool)
    ]
