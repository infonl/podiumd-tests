"""The zgw_consumers Services of the Django apps: their credentials and mTLS certificates, the config fields that
reference them, and the /view-config/ checks.
"""

from __future__ import annotations

import html
import re
import tempfile
import time

from dataclasses import dataclass
from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import cast
from typing import override
from urllib.parse import urlsplit

from podiumd_tests.components import component_for_host
from podiumd_tests.django_snippets import run_snippet
from podiumd_tests.responses import expect_status
from podiumd_tests.security import MIN_CERT_DAYS
from podiumd_tests.security import days_valid
from podiumd_tests.sessions import peer_certificate

if TYPE_CHECKING:
    from collections.abc import Mapping

    import requests

    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject

# A list endpoint per API that answers 2xx only to an authorised client. The API is the path before /api/
# (Open Zaak, Open Klant), else the component of the host. Zaken API: statussen, as its zaken list needs Accept-Crs.
# Referentielijsten: its tabellen are public, so its Service only has to reach the API.
LIST_PATHS = {
    "zaken": "statussen",
    "documenten": "enkelvoudiginformatieobjecten",
    "catalogi": "catalogussen",
    "besluiten": "besluiten",
    "autorisaties": "applicaties",
    "klantinteracties": "partijen",
    "opennotificaties": "kanaal",
    "objecten": "objects",
    "objecttypen": "objecttypes",
    "referentielijsten": "tabellen",
}
# Gateways in the environment to registers outside it: judged as those registers, by their answer alone.
GATEWAYS = ("api-proxy", "frankgateway")
# api-proxy routes only the KvK endpoints below /api/: a GET of /api/ itself is a 404 that nginx logs as an error.
GATEWAY_PATHS = {"/api/": "v2/zoeken"}


@dataclass(frozen=True)
class ServiceReference:
    """A config field that must reference a Service in every row of its model; an FK, so the Service exists.

    An empty field means the rows are Services themselves, selected by where.
    """

    model: str
    field: str = ""
    where: tuple[tuple[str, str], ...] = ()

    @override
    def __str__(self) -> str:
        if self.field:
            return f"{self.model}.{self.field}"
        conditions = " ".join(f"{key}={value}" for key, value in self.where)
        return f"{self.model} {conditions}"


NOTIFICATIONS = ServiceReference("notifications_api_common.NotificationsConfig", "notifications_api_service")
OF_ZGW_GROUP = "zgw_apis.ZGWApiGroupConfig"
OF_OBJECTS_GROUP = "objects_api.ObjectsAPIGroupConfig"
OI_ZGW_GROUP = "openzaak.ZGWApiGroupConfig"

# Per app, the Service references PodiumD configures.
SERVICE_REFERENCES: dict[str, tuple[ServiceReference, ...]] = {
    "openzaak": (NOTIFICATIONS, ServiceReference("selectielijst.ReferentieLijstConfig", "service")),
    "openklant": (NOTIFICATIONS,),
    "openformulieren": (
        ServiceReference(OF_OBJECTS_GROUP, "objects_service"),
        ServiceReference(OF_OBJECTS_GROUP, "objecttypes_service"),
        ServiceReference(OF_ZGW_GROUP, "zrc_service"),
        ServiceReference(OF_ZGW_GROUP, "drc_service"),
        ServiceReference(OF_ZGW_GROUP, "ztc_service"),
    ),
    "openinwoner": (
        ServiceReference(OI_ZGW_GROUP, "zrc_service"),
        ServiceReference(OI_ZGW_GROUP, "drc_service"),
        ServiceReference(OI_ZGW_GROUP, "ztc_service"),
    ),
    "openarchiefbeheer": (ServiceReference("config.APIConfig", "selectielijst_api_service"),),
    "objecten": (NOTIFICATIONS,),
    "opennotificaties": (
        NOTIFICATIONS,
        ServiceReference("authorizations.AuthorizationsConfig", "authorizations_api_service"),
    ),
    "openbeheer": (
        ServiceReference("config.APIConfig", "selectielijst_api_service"),
        ServiceReference("config.APIConfig", "objecttypen_api_service"),
        # Open Beheer offers every Catalogi API Service.
        ServiceReference("zgw_consumers.Service", where=(("api_type", "ztc"),)),
    ),
}


def list_path(api_root: str) -> str | None:
    """Return the LIST_PATHS endpoint of the API at api_root, or None for an API not in it."""
    url = urlsplit(api_root)
    before_api, has_api, _ = url.path.partition("/api/")
    name = before_api.strip("/") if has_api else ""
    return LIST_PATHS.get(name or component_for_host(url.hostname or "") or "")


def probe_path(api_root: str) -> str:
    """Return the path to GET below api_root: its list endpoint, a gateway's routed path, or ""."""
    url = urlsplit(api_root)
    if component_for_host(url.hostname or "") in GATEWAYS:
        return GATEWAY_PATHS.get(url.path, "")
    return list_path(api_root) or ""


def _services(env: Environment, component: str, probes: dict[str, str]) -> list[dict[str, object]]:
    used = [dict(reference.where) for reference in SERVICE_REFERENCES.get(component, ()) if not reference.field]
    found = run_snippet(env.kube, env.deployment_for(component), "zgw_services", {"probes": probes, "used": used})
    return cast("list[dict[str, object]]", found)


def service_problem(service: Mapping[str, object], path: str | None) -> str | None:
    """Why the probed Service fails, or None.

    An API in LIST_PATHS must list with the Service's credentials. An API outside the environment and
    LIST_PATHS (a public register, or one behind GATEWAYS) only has to answer its api_root without a server error.
    """
    status, api_root = service["status"], str(service["api_root"])
    url = f"{api_root}{probe_path(api_root)}"
    described = f"{service['name']} {url} ({service['auth_type']}): {status}"
    if path is not None:
        ok = isinstance(status, int) and HTTPStatus.OK <= status < HTTPStatus.MULTIPLE_CHOICES
        return None if ok else f"{described}, expected 2xx with its credentials"
    if component_for_host(urlsplit(api_root).hostname or "") not in {None, *GATEWAYS}:
        return f"{described}: no list endpoint for this API in LIST_PATHS"
    ok = isinstance(status, int) and status < HTTPStatus.INTERNAL_SERVER_ERROR
    return None if ok else f"{described}, expected an answer below 500"


def service_problems(env: Environment, component: str) -> list[str]:
    """Why the component's referenced Services fail service_problem; [] when all pass.

    A Service that no config field references is never called, so its credentials are not asserted.
    """
    referenced = [service for service in _services(env, component, {}) if service["referenced"]]
    paths = {str(service["uuid"]): list_path(str(service["api_root"])) for service in referenced}
    probes = {str(service["uuid"]): probe_path(str(service["api_root"])) for service in referenced}
    probed = _services(env, component, probes)
    checked = [service for service in probed if str(service["uuid"]) in paths]
    return [problem for service in checked if (problem := service_problem(service, paths[str(service["uuid"])]))]


def certificate_problems(env: Environment, component: str) -> list[str]:
    """Why the mTLS certificates of the component's referenced Services are wrong; [] when none is.

    A client certificate needs its matching private key, a server certificate holds none and verifies the
    api_root's host as the only trusted chain, and both stay valid for MIN_CERT_DAYS.
    """
    now = time.time()
    referenced = [service for service in _services(env, component, {}) if service["referenced"]]
    return [problem for service in referenced for problem in _certificate_problems(service, now)]


def _certificate_problems(service: Mapping[str, object], now: float) -> list[str]:
    api_root = str(service["api_root"])
    problems: list[str] = []
    # The private key each role needs (key_pair of the snippet), and the api_root a server certificate verifies.
    for role, key_pair, verified_root in (("client", True, None), ("server", None, api_root)):
        certificate = cast("JsonObject | None", service[f"{role}_certificate"])
        if certificate is not None:
            described = f"{service['name']} {api_root}: {role} certificate {certificate['label']}"
            found = _problems(certificate, now, verified_root, key_pair=key_pair)
            problems += [f"{described} {problem}" for problem in found]
    return problems


def _problems(certificate: JsonObject, now: float, verified_root: str | None, *, key_pair: bool | None) -> list[str]:
    key = cast("bool | None", certificate["key_pair"])
    keys = {True: "a private key", False: "a private key that does not match it", None: "no private key"}
    problems = [] if key is key_pair else [f"has {keys[key]}"]
    days = days_valid(certificate, now)
    if days < MIN_CERT_DAYS:
        problems.append(f"expires in {days:.0f} days")
    unverified = _unverified(verified_root, str(certificate["pem"])) if verified_root else None
    if unverified:
        problems.append(unverified)
    return problems


def _unverified(api_root: str, pem: str) -> str | None:
    """Why the host of api_root does not verify with the PEM as the only trusted chain; None when it does."""
    if urlsplit(api_root).scheme != "https":
        return "is set on a non-https api_root"
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".pem") as chain:
        chain.write(pem)
        chain.flush()
        try:
            peer_certificate(api_root, ca_file=chain.name)
        except OSError as error:  # ssl.SSLCertVerificationError included
            return f"does not verify the host: {type(error).__name__} {error}"
    return None


def _referenced(
    env: Environment, component: str, references: tuple[ServiceReference, ...], *, key: bool = False
) -> list[list[str | None]]:
    """Run snippet zgw_service_references: per reference, per row, the Service's name or, with key, its API key."""
    params: dict[str, object] = {
        "references": [
            {"model": reference.model, "field": reference.field, "where": dict(reference.where)}
            for reference in references
        ],
        "key": key,
    }
    return cast(
        "list[list[str | None]]",
        run_snippet(env.kube, env.deployment_for(component), "zgw_service_references", params),
    )


def service_key(env: Environment, component: str, reference: ServiceReference) -> str:
    """Return the API key of the Service the reference's first row selects; "" when it has none."""
    rows = _referenced(env, component, (reference,), key=True)[0]
    return str(rows[0] or "") if rows else ""


def reference_problems(env: Environment, component: str) -> list[str]:
    """Return the component's SERVICE_REFERENCES without rows or with an unset field; [] when all are set."""
    references = SERVICE_REFERENCES[component]
    found = _referenced(env, component, references)
    problems: list[str] = []
    for reference, rows in zip(references, found, strict=True):
        if not rows:
            problems.append(f"{reference}: no rows")
        elif None in rows:
            problems.append(f"{reference}: unset in {rows.count(None)} of {len(rows)} rows")
    return problems


# Apps with vng_api_common's /view-config/ page: a row per check of the site domain, Notificaties API and
# Autorisaties API, marked with the icon fa-check (ok), fa-times (failed) or fa-minus (information).
VIEW_CONFIG_APPS = ("openzaak", "opennotificaties")
VIEW_CONFIG_ROW = re.compile(
    r"<td><strong>(?P<parameter>.*?)</strong></td>\s*<td>(?P<value>.*?)</td>\s*<td><i class=\"fas fa-(?P<icon>\w+)\"",
    re.DOTALL,
)
TAG = re.compile(r"<[^>]+>")


def view_config_problems(session: requests.Session, base_url: str) -> list[str]:
    """Return "parameter: value" of each check the app's /view-config/ page marks failed; [] when all pass."""
    page = expect_status(session.get(f"{base_url}/view-config/"), HTTPStatus.OK)
    rows = list(VIEW_CONFIG_ROW.finditer(page.text))
    if not rows:
        return [f"{page.url}: no configuration checks on the page"]
    return [_check_text(row) for row in rows if row["icon"] == "times"]


def _check_text(row: re.Match[str]) -> str:
    value = TAG.sub("", row["value"]).strip()
    return html.unescape(f"{row['parameter']}: {value}")
