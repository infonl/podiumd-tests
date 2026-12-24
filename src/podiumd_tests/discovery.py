"""Component URLs found in the cluster, so a profile needs only the URLs that differ from them."""

from __future__ import annotations

import json
import re

from podiumd_tests import gateway
from podiumd_tests import json_data
from podiumd_tests.components import component_for_host
from podiumd_tests.kube import Kube
from podiumd_tests.kube import KubeError

CONFIGURED_HOST = re.compile(r"https?://([a-z0-9-]+(?:\.[a-z0-9-]+){2,})")


def ingress_hosts(kube: Kube) -> list[str]:
    """Hosts of all Ingresses and HTTPRoutes in the cluster; each kind counts only where this user may list it."""
    try:
        ingresses = kube.items("ingresses", all_namespaces=True)
    except KubeError:
        ingresses = []
    rules = [rule for item in ingresses for rule in json_data.entries(json_data.section(item, "spec").get("rules"))]
    routes = gateway.http_routes(kube, all_namespaces=True)
    hosts = json_data.strings([rule.get("host") for rule in rules])
    return sorted({*hosts, *(name for route in routes for name in gateway.route_hostnames(route))})


def configured_hosts(kube: Kube) -> list[str]:
    """Hosts in the URLs that the namespace's Deployments and ConfigMaps configure.

    For clusters whose routes this user may not list (Azure RBAC without Gateway API rights).
    """
    found: set[str] = set()
    for kind in ("deployments", "configmaps"):
        for item in kube.items(kind):
            text = json.dumps([item.get("spec"), item.get("data")])
            found.update(CONFIGURED_HOST.findall(text))
    return sorted(host for host in found if ".svc" not in host)


def cluster_hosts(kube: Kube) -> list[str]:
    """Hosts of the cluster's routes; the configured hosts when no route host names a component."""
    hosts = ingress_hosts(kube)
    if any(component_for_host(host) for host in hosts):
        return hosts
    return configured_hosts(kube)


def component_urls(hosts: list[str], scheme: str = "https") -> dict[str, str]:
    """URL per component: the first of the hosts that names it."""
    urls: dict[str, str] = {}
    for host in hosts:
        component = component_for_host(host)
        if component and component not in urls:
            urls[component] = f"{scheme}://{host}"
    return dict(sorted(urls.items()))


type Urls = dict[str, str]


def gateway_urls(settings: Urls, urls: Urls, deployed: set[str]) -> Urls:
    """Return the URL of the component that setting <component>_gateway names, per deployed component without one.

    podiumd 4.11.0 gives ZaakBrug no host: Frank!Gateway serves its SOAP paths (zaakbrug_gateway: inway).
    """
    found: Urls = {}
    missing = sorted(deployed - urls.keys())
    for component in missing:
        via = settings.get(f"{component}_gateway", "")
        if via in urls:
            found[component] = urls[via]
    return found


type Draft = tuple[dict[str, object], list[str]]


def draft_profile(estate: str, context: str, namespace: str, scheme: str) -> Draft:
    """Draft profile from the cluster's hosts, smoke-only until reviewed; and the hosts that name no component."""
    hosts = cluster_hosts(Kube(context, namespace))
    draft: dict[str, object] = {
        "estate": estate,
        "allowed_tiers": ["smoke"],
        "kube": {"context": context, "namespace": namespace},
        "urls": component_urls(hosts, scheme),
        "secrets": {},
    }
    return draft, [host for host in hosts if component_for_host(host) is None]
