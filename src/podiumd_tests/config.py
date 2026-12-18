"""Environment profiles: one YAML file per environment under envs/.

A profile holds everything non-secret about an environment: the kube
context and namespace, the base URL per component, where each secret comes
from, and which tiers may run there.
"""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field
from pathlib import Path
from typing import Literal
from typing import cast

import yaml

from podiumd_tests.components import COMPONENTS
from podiumd_tests.tiers import TIERS

ESTATES = ("minikube", "podiumd-infra", "externals")
# ExternalsPodiumD environments get wiring only when their owner agrees (bootstrap.wiring: true).
WIRING_BY_ESTATE = {"minikube": True, "podiumd-infra": True, "externals": False}
# Profile setting: "false" where the environment gets no mock server.
MOCK_SERVER_SETTING = "mock_server"
# Estates whose apps may send mail only to SMTP servers inside the cluster (a sink such as
# Mailpit), never to a real one: minikube and QA must not mail real people.
MAIL_STAYS_INTERNAL_BY_ESTATE = {"minikube": True, "podiumd-infra": True, "externals": False}
# The repository: src/podiumd_tests/ is two levels below it.
REPO_ROOT = Path(__file__).resolve().parents[2]


def main_checkout(root: Path) -> Path:
    """Return the main checkout of the repository at root: for a git worktree, the one that holds its .git."""
    marker = root / ".git"
    if marker.is_file():
        gitdir = marker.read_text(encoding="utf-8").removeprefix("gitdir:").strip()
        # <main>/.git/worktrees/<name>
        return Path(gitdir).parents[2]
    return root


# The directory that holds podiumd-tests; a worktree's runs share their lock file and ledger with the main checkout.
SHARED_ROOT = main_checkout(REPO_ROOT).parent
# Secret sources that read the cluster; without kube access they cannot resolve.
CLUSTER_SECRET_SOURCES = ("k8s_secret", "pod_env", "zgw_jwt_secret")
# keyvault: an Azure Key Vault secret ({vault, name, subscription}), read with the console's az login;
# the optional subscription selects the vault's tenant.
SECRET_SOURCES = (*CLUSTER_SECRET_SOURCES, "keyvault")

AccessMode = Literal["direct", "host-header"]


class ProfileError(Exception):
    """A profile is missing or invalid."""


@dataclass(frozen=True)
class AksCluster:
    """The Azure AKS cluster behind a kube context."""

    subscription: str
    resource_group: str
    name: str


@dataclass(frozen=True)
class KubeSettings:
    """kubectl context and namespaces of an environment."""

    context: str
    namespace: str
    monitoring_namespace: str | None = None
    aks: AksCluster | None = None


@dataclass(frozen=True)
class ServiceRef:
    """A Kubernetes service by namespace and name."""

    namespace: str
    name: str


@dataclass(frozen=True)
class ConfigMapKey:
    """One key of a ConfigMap in the environment's namespace."""

    configmap: str
    key: str


@dataclass(frozen=True)
class Access:
    """How the console reaches the component URLs.

    "direct": real DNS and TLS. "host-header": connect to the IP of the ingress
    service and send the URL's host as Host header (minikube, no /etc/hosts edits).
    """

    mode: AccessMode = "direct"
    ingress_service: ServiceRef | None = None
    # CA bundle that verifies the environment's https URLs; None: the system's CAs.
    ca_bundle: ConfigMapKey | None = None


@dataclass(frozen=True)
class SecretSpec:
    """Where one secret comes from. An env var PODIUMD_TESTS_SECRET_<NAME> always wins."""

    name: str
    source: str
    options: dict[str, str] = field(default_factory=dict[str, str])

    @property
    def is_in_cluster(self) -> bool:
        """True when resolving it reads the cluster."""
        return self.source in CLUSTER_SECRET_SOURCES


@dataclass(frozen=True)
class Profile:  # pylint: disable=too-many-instance-attributes  # mirrors the YAML schema
    """One environment, as read from envs/**/<name>.yaml."""

    name: str
    estate: str
    kube: KubeSettings
    urls: dict[str, str]
    allowed_tiers: tuple[str, ...]
    secrets: dict[str, SecretSpec]
    access: Access = Access()
    # Non-secret per-environment values, e.g. zgw_client_id (Open Formulieren's Open Zaak client).
    settings: dict[str, str] = field(default_factory=dict[str, str])
    # May bootstrap apply platform wiring? Default per estate: WIRING_BY_ESTATE.
    wiring: bool = False
    bootstrap_allowed: bool = False
    path: Path | None = None

    @property
    def has_mock_server(self) -> bool:
        """Whether bootstrap deploys the mock server here; without it the tests that need it skip."""
        return self.settings.get(MOCK_SERVER_SETTING, "").lower() != "false"

    @property
    def pipeline_facts(self) -> dict[str, object]:
        """What a pipeline reads to plan its stages: name, estate, allowed tiers, whether bootstrap may run, wiring."""
        return {
            "name": self.name,
            "estate": self.estate,
            "allowed_tiers": list(self.allowed_tiers),
            "bootstrap_allowed": self.bootstrap_allowed,
            "wiring": self.wiring,
        }

    @property
    def summary(self) -> str:
        """What the profile allows, in one line: tiers, mock server, wiring, bootstrap."""
        mock = "mock server" if self.has_mock_server else "no mock server"
        wiring = "on" if self.wiring else "off"
        bootstrap = "allowed" if self.bootstrap_allowed else "off"
        return f"{', '.join(self.allowed_tiers)}; {mock}; wiring {wiring}; bootstrap {bootstrap}"

    @property
    def is_smoke_only(self) -> bool:
        """Only smoke runs are allowed: nothing writes to the environment, so nothing takes its lock."""
        return set(self.allowed_tiers) <= {"smoke"}

    @property
    def context_refresh(self) -> list[list[str]] | None:
        """The commands that write kube.context into the kubeconfig from the cluster, if known."""
        context = self.kube.context
        aks = self.kube.aks
        if aks:
            cluster = ["--subscription", aks.subscription, "--resource-group", aks.resource_group, "--name", aks.name]
            credentials = ["az", "aks", "get-credentials", *cluster, "--context", context, "--overwrite-existing"]
            # get-credentials writes an Entra login by device code; azurecli uses the console's az login instead.
            return [credentials, ["kubelogin", "convert-kubeconfig", "--login", "azurecli", "--context", context]]
        if self.estate == "minikube":
            return [["minikube", "update-context", "--profile", context]]
        return None

    def setting_path(self, name: str) -> Path | None:
        """Return a path setting, relative to the directory that holds podiumd-tests; None when unset."""
        value = self.settings.get(name)
        return SHARED_ROOT / value if value else None

    def setting_list(self, name: str) -> tuple[str, ...]:
        """Return a comma-separated setting as its items; empty when unset."""
        return comma_list(self.settings.get(name, ""))

    def is_allowed(self, setting: str) -> bool:
        """Whether an opt-in setting that changes the owner's configuration is "true"."""
        return self.settings.get(setting, "").lower() == "true"  # settings are strings


def comma_list(text: str) -> tuple[str, ...]:
    """Return the items of a comma-separated text, stripped, without empty ones."""
    items = (item.strip() for item in text.split(","))
    return tuple(item for item in items if item)


def default_envs_dir() -> Path:
    """envs/ in the repository root."""
    return REPO_ROOT / "envs"


def list_profiles(envs_dir: Path) -> dict[str, Path]:
    """Profile name -> file, for every *.yaml under envs_dir."""
    profiles: dict[str, Path] = {}
    for path in sorted(envs_dir.rglob("*.yaml")):
        if path.stem in profiles:
            msg = f"duplicate profile name {path.stem!r}: {profiles[path.stem]} and {path}"
            raise ProfileError(msg)
        profiles[path.stem] = path
    return profiles


def load_profile(name: str, envs_dir: Path) -> Profile:
    """Load a profile by name from envs_dir."""
    profiles = list_profiles(envs_dir)
    if name not in profiles:
        known = ", ".join(profiles) or "none"
        msg = f"no profile {name!r} under {envs_dir} (known: {known})"
        raise ProfileError(msg)
    path = profiles[name]
    raw: object = yaml.safe_load(path.read_text(encoding="utf-8"))
    return parse_profile(raw, name=name, path=path)


def mapping(value: object, where: str) -> dict[str, object]:
    """Return a YAML mapping with string keys; ProfileError for anything else."""
    if not isinstance(value, dict):
        msg = f"{where}: expected a mapping"
        raise ProfileError(msg)
    return {str(key): item for key, item in cast("dict[object, object]", value).items()}


def _optional_text(data: dict[str, object], key: str, where: str) -> str | None:
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, str | int | float):
        msg = f"{where}.{key}: expected a string"
        raise ProfileError(msg)
    return str(value)


def required_text(data: dict[str, object], key: str, where: str) -> str:
    """Return data[key] as text; ProfileError when it is missing or no scalar."""
    value = _optional_text(data, key, where)
    if value is None:
        msg = f"{where}: missing {key}"
        raise ProfileError(msg)
    return value


def _parse_aks(value: object, where: str) -> AksCluster | None:
    if value is None:
        return None
    data = mapping(value, where)
    return AksCluster(*(required_text(data, key, where) for key in ("subscription", "resource_group", "name")))


def load_urls(path: Path) -> dict[str, str]:
    """Return the component URLs of a YAML or JSON file mapping component to URL, as a profile's urls."""
    try:
        data: object = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as error:
        msg = f"{path}: {error}"
        raise ProfileError(msg) from error
    return _parse_urls(data, str(path))


def _parse_urls(value: object, where: str) -> dict[str, str]:
    urls: dict[str, str] = {}
    for component, url in mapping(value, where).items():
        if component not in COMPONENTS:
            msg = f"{where}: unknown component {component!r}"
            raise ProfileError(msg)
        if not isinstance(url, str) or not url.startswith(("http://", "https://")):
            msg = f"{where}.{component}: expected an http(s) URL"
            raise ProfileError(msg)
        urls[component] = url.rstrip("/")
    return urls


def _parse_secrets(value: object, where: str) -> dict[str, SecretSpec]:
    secrets: dict[str, SecretSpec] = {}
    for name, spec in mapping(value, where).items():
        spec_map = mapping(spec, f"{where}.{name}")
        if len(spec_map) != 1:
            msg = f"{where}.{name}: expected exactly one source ({', '.join(SECRET_SOURCES)})"
            raise ProfileError(msg)
        source, options = next(iter(spec_map.items()))
        if source not in SECRET_SOURCES:
            msg = f"{where}.{name}: unknown source {source!r}"
            raise ProfileError(msg)
        option_map = mapping(options, f"{where}.{name}")
        options = {key: str(option) for key, option in option_map.items()}
        secrets[name] = SecretSpec(name, source, options)
    return secrets


def _parse_access(value: object, where: str) -> Access:
    if value is None:
        return Access()
    data = mapping(value, where)
    ca_bundle = None
    if data.get("ca_bundle") is not None:
        ca = mapping(data["ca_bundle"], f"{where}.ca_bundle")
        ca_bundle = ConfigMapKey(
            required_text(ca, "configmap", f"{where}.ca_bundle"), required_text(ca, "key", f"{where}.ca_bundle")
        )
    mode = _optional_text(data, "mode", where) or "direct"
    if mode == "direct":
        return Access(ca_bundle=ca_bundle)
    if mode != "host-header":
        msg = f"{where}.mode: expected direct or host-header"
        raise ProfileError(msg)
    service = mapping(data.get("ingress_service"), f"{where}.ingress_service")
    ref = ServiceRef(
        required_text(service, "namespace", f"{where}.ingress_service"),
        required_text(service, "name", f"{where}.ingress_service"),
    )
    return Access("host-header", ref, ca_bundle)


def _is_set(value: object, key: str, where: str, *, default: bool) -> bool:
    """Return the true-or-false key of a bootstrap block, or default when absent."""
    found = mapping(value or {}, where).get(key, default)
    if not isinstance(found, bool):
        msg = f"{where}.{key}: expected true or false"
        raise ProfileError(msg)
    return found


def _parse_tiers(value: object, where: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not value:
        msg = f"{where}: allowed_tiers must be a non-empty list"
        raise ProfileError(msg)
    tiers = tuple(str(tier) for tier in cast("list[object]", value))
    unknown = [tier for tier in tiers if tier not in TIERS]
    if unknown:
        msg = f"{where}.allowed_tiers: unknown tier(s) {', '.join(unknown)}"
        raise ProfileError(msg)
    return tiers


def choice(value: object, allowed: tuple[str, ...], where: str) -> str:
    """Return value when it is one of allowed; ProfileError otherwise."""
    if value not in allowed:
        msg = f"{where}: {value!r}, expected one of {', '.join(allowed)}"
        raise ProfileError(msg)
    return str(value)


def parse_profile(raw: object, *, name: str, path: Path | None = None) -> Profile:
    """Validate raw YAML data and turn it into a Profile."""
    where = str(path or name)
    data = mapping(raw, where)
    estate = choice(required_text(data, "estate", where), ESTATES, f"{where}.estate")
    kube_map = mapping(data.get("kube"), f"{where}.kube")
    kube = KubeSettings(
        context=required_text(kube_map, "context", f"{where}.kube"),
        namespace=required_text(kube_map, "namespace", f"{where}.kube"),
        monitoring_namespace=_optional_text(kube_map, "monitoring_namespace", f"{where}.kube"),
        aks=_parse_aks(kube_map.get("aks"), f"{where}.kube.aks"),
    )
    tiers = _parse_tiers(data.get("allowed_tiers"), where)
    secrets = _parse_secrets(data.get("secrets") or {}, f"{where}.secrets")
    settings = mapping(data.get("settings") or {}, f"{where}.settings")
    return Profile(
        name=name,
        estate=estate,
        kube=kube,
        urls=_parse_urls(data.get("urls"), f"{where}.urls"),
        allowed_tiers=tiers,
        secrets=secrets,
        access=_parse_access(data.get("access"), f"{where}.access"),
        settings={key: str(setting) for key, setting in settings.items()},
        wiring=_is_set(data.get("bootstrap"), "wiring", f"{where}.bootstrap", default=WIRING_BY_ESTATE[estate]),
        bootstrap_allowed=_is_set(data.get("bootstrap"), "allowed", f"{where}.bootstrap", default=False),
        path=path,
    )
