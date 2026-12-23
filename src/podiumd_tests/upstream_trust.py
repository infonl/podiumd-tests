"""Do the gateways to the registers (KvK, BRP, BAG) trust the certificates of their https upstreams?

Each upstream is checked with openssl s_client in the gateway's own pod, with the CA bundle and client
certificate its nginx uses: the same network path and the same trust store as the proxied calls.
"""

from __future__ import annotations

import json
import re

from dataclasses import dataclass
from dataclasses import replace
from posixpath import relpath
from typing import TYPE_CHECKING
from typing import cast
from urllib.parse import urlsplit

from podiumd_tests.json_data import entries
from podiumd_tests.json_data import json_object
from podiumd_tests.json_data import section
from podiumd_tests.wait import WaitTimeoutError
from podiumd_tests.wait import wait_until
from podiumd_tests.workloads import pod_containers
from podiumd_tests.workloads import pod_spec

if TYPE_CHECKING:
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.kube import Kube
    from podiumd_tests.wait import Clock

API_PROXY = "api-proxy"
OUTWAY = "frankgateway-outway"
# The nginx.conf each gateway runs: the podiumd chart mounts the api-proxy's; APISIX generates the outway's.
CONFIG_FILES = {API_PROXY: "/etc/nginx/nginx.conf", OUTWAY: "/usr/local/apisix/conf/nginx.conf"}
HANDSHAKE_TIMEOUT = 10
# An upstream outside the platform answers no connection for minutes at a time (api.kvk.nl, 2026-12-14: 3 of 14
# runs, on two environments in the same minutes), so the attempts are a minute apart: three in two minutes.
HANDSHAKE_WINDOW = 100
HANDSHAKE_PAUSE = 50
HTTPS_PORT = 443
LOCATION = re.compile(r"^\s*location\s+(\S+)\s*\{(.*?)^\s*\}", re.MULTILINE | re.DOTALL)
VERIFY_RESULT = re.compile(r"^\s*Verify return code: (\d+) \((.*)\)$", re.MULTILINE)
ISSUER = re.compile(r"^\s+i:\s*(.*)$", re.MULTILINE)
COMMON_NAME = re.compile(r"CN\s*=\s*([^,/]+)")
# OpenSSL verify errors of a chain that ends at a certificate the bundle lacks: unable to get issuer certificate,
# self-signed certificate (in the chain), unable to get local issuer certificate, unable to verify the first one.
NO_TRUST_ANCHOR = frozenset((2, 18, 19, 20, 21))


@dataclass(frozen=True)
class Upstream:
    """An https upstream of a gateway, with the trust store and client certificate the gateway uses for it."""

    gateway: str
    host: str
    port: int
    routes: tuple[str, ...]
    verify: bool
    bundle: str
    # openssl's -cert and -key arguments of the gateway's client certificate (nginx proxy_ssl_certificate).
    client: tuple[str, ...] = ()

    @property
    def name(self) -> str:
        """Return the upstream and the gateway routes that lead to it."""
        return f"{self.host}:{self.port} ({self.gateway} {', '.join(self.routes)})"


def _directive(text: str, name: str) -> str:
    """Return the value of the first nginx directive name in text; "" when absent."""
    found = re.search(rf"^\s*{name}\s+([^;]+);", text, re.MULTILINE)
    return found[1].strip() if found else ""


def _merged(upstreams: list[Upstream]) -> list[Upstream]:
    """Return one Upstream per gateway, host, port and TLS settings, with the routes of all."""
    routes: dict[Upstream, tuple[str, ...]] = {}
    for upstream in upstreams:
        key = replace(upstream, routes=())
        routes[key] = (*routes.get(key, ()), *upstream.routes)
    return [replace(key, routes=found) for key, found in routes.items()]


def api_proxy_upstreams(conf: str) -> list[Upstream]:
    """Return the https upstreams of the api-proxy's nginx locations; a location inherits a directive of its server."""
    outer = LOCATION.sub("", conf)
    found = [_location(path, block, outer) for path, block in LOCATION.findall(conf)]
    return _merged([upstream for upstream in found if upstream])


def _location(path: str, block: str, outer: str) -> Upstream | None:
    target = urlsplit(_directive(block, "proxy_pass"))
    if target.scheme != "https":
        return None

    def value(name: str) -> str:
        return _directive(block, name) or _directive(outer, name)

    certificate = value("proxy_ssl_certificate")
    client = ("-cert", certificate, "-key", value("proxy_ssl_certificate_key")) if certificate else ()
    verify, bundle = value("proxy_ssl_verify") == "on", value("proxy_ssl_trusted_certificate")
    return Upstream(API_PROXY, target.hostname or "", target.port or HTTPS_PORT, (path,), verify, bundle, client)


def outway_upstreams(conf: str, routes: dict[str, JsonObject]) -> list[Upstream]:
    """Return the https upstreams of the outway's routes (by id); APISIX verifies them all one way."""
    verify, bundle = _directive(conf, "proxy_ssl_verify") == "on", _directive(conf, "proxy_ssl_trusted_certificate")
    found = [
        Upstream(OUTWAY, host, port, (route_id,), verify, bundle)
        for route_id, route in sorted(routes.items())
        for host, port in _https_nodes(section(route, "upstream"))
    ]
    return _merged(found)


def _https_nodes(upstream: JsonObject) -> list[tuple[str, int]]:
    """Return the host to verify and the port of each node of an https APISIX upstream, in its map or list form."""
    if upstream.get("scheme") != "https":
        return []
    nodes = upstream.get("nodes")
    if isinstance(nodes, dict):
        found = [_host_port(str(address)) for address in cast("dict[str, object]", nodes)]
    else:
        listed = entries(nodes)
        hosts = [str(node.get("host")) for node in listed]
        ports = [int(str(node.get("port") or HTTPS_PORT)) for node in listed]
        found = list(zip(hosts, ports, strict=True))
    # APISIX verifies upstream_host (proxy_ssl_name $upstream_host) when pass_host rewrites the Host header.
    renamed = str(upstream.get("upstream_host") or "") if upstream.get("pass_host") == "rewrite" else ""
    return [(renamed or host, port) for host, port in found]


def _host_port(address: str) -> tuple[str, int]:
    host, _, port = address.rpartition(":")
    return (host, int(port)) if host else (address, HTTPS_PORT)


def gateway_upstreams(kube: Kube, gateway: str) -> list[Upstream]:
    """Return the https upstreams of a gateway, read from its running configuration."""
    conf = kube.exec(gateway, "cat", CONFIG_FILES[gateway])
    if gateway == API_PROXY:
        return api_proxy_upstreams(conf)
    return outway_upstreams(conf, gateway_routes(kube, gateway))


def gateway_routes(kube: Kube, gateway: str) -> dict[str, JsonObject]:
    """Return a Frank!Gateway's routes by id, from the ConfigMap the chart renders them in.

    <gateway>-config (apisix.json) without etcd (helm-charts #884); else the seed Job's route-<id>.json files in
    <gateway>-seed-script or, before 4.11.0, <gateway>-seed.
    """
    config = kube.get_optional("configmap", f"{gateway}-config")
    if config is not None:
        apisix = json.loads(str(section(config, "data").get("apisix.json") or "{}"))
        return {str(route.get("id")): route for route in entries(json_object(apisix).get("routes"))}
    for name in (f"{gateway}-seed-script", f"{gateway}-seed"):
        seed = kube.get_optional("configmap", name)
        if seed is not None:
            files = section(seed, "data")
            return {
                key.removeprefix("route-").removesuffix(".json"): json_object(json.loads(str(body)))
                for key, body in files.items()
                if key.startswith("route-")
            }
    msg = f"no ConfigMap {gateway}-config, {gateway}-seed-script or {gateway}-seed in namespace {kube.namespace}"
    raise LookupError(msg)


def _mount(deployment: JsonObject, path: str) -> tuple[JsonObject, str] | None:
    """Return the volume the deployment's containers read path from, and the path's key in it; None for the image's."""
    mounts = [
        mount
        for container in pod_containers(deployment, with_init=False)
        for mount in entries(container.get("volumeMounts"))
    ]
    mounts.sort(key=lambda mount: len(str(mount.get("mountPath"))), reverse=True)
    volumes = {volume.get("name"): volume for volume in entries(pod_spec(deployment).get("volumes"))}
    for mount in mounts:
        where = str(mount.get("mountPath")).rstrip("/")
        if path == where or path.startswith(f"{where}/"):
            key = mount.get("subPath") or relpath(path, where)
            return volumes.get(mount.get("name"), {}), str(key)
    return None


def bundle_source(deployment: JsonObject, path: str) -> str:
    """Return where the gateway's container reads the file at path: a Secret or ConfigMap key, or its image."""
    found = _mount(deployment, path)
    if found:
        volume, key = found
        secret, config_map = section(volume, "secret"), section(volume, "configMap")
        if secret:
            return f"Secret {secret.get('secretName')} key {key}"
        if config_map:
            return f"ConfigMap {config_map.get('name')} key {key}"
    return f"{path} of the image"


def chain_problem(output: str) -> str:
    """Return why openssl s_client's verification failed, naming the issuer the bundle lacks; "" when it passed."""
    result = VERIFY_RESULT.search(output)
    if not result:
        return "openssl s_client printed no verify result"
    code, message = int(result[1]), result[2]
    if code == 0:
        return ""
    issuers = ISSUER.findall(output)
    if code not in NO_TRUST_ANCHOR or not issuers:
        return message
    issuer = COMMON_NAME.search(issuers[-1])
    return f"{message}; the bundle lacks {issuer[1].strip() if issuer else issuers[-1]}"


class NoHandshakeError(Exception):
    """The upstream completed no TLS handshake with the gateway's pod, so its certificate chain was not seen."""


def untrusted(kube: Kube, upstream: Upstream, deployment: JsonObject, clock: Clock | None = None) -> str:
    """Return why the gateway (its Deployment) does not trust the upstream's certificate chain; "" when it does.

    NoHandshakeError when no attempt within HANDSHAKE_WINDOW completes a handshake.
    """
    command = ["timeout", str(HANDSHAKE_TIMEOUT), "openssl", "s_client", "-connect", f"{upstream.host}:{upstream.port}"]
    command += ["-servername", upstream.host, "-verify_hostname", upstream.host, "-CAfile", upstream.bundle]
    command += upstream.client
    try:
        output = wait_until(
            lambda: kube.exec(upstream.gateway, *command, timeout=HANDSHAKE_TIMEOUT + 20),
            timeout=HANDSHAKE_WINDOW,
            interval=HANDSHAKE_PAUSE,
            description=f"a TLS handshake of {upstream.name} from the gateway's pod",
            clock=clock,
        )
    except WaitTimeoutError as exc:
        raise NoHandshakeError(str(exc)) from exc
    problem = chain_problem(output)
    if not problem:
        return ""
    return f"{upstream.name}: {problem} (CA bundle: {bundle_source(deployment, upstream.bundle)})"
