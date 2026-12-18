"""Find and delete what test runs left behind: objects carrying a run tag older than a cutoff.

Tests clean up after themselves; this catches what an interrupted run or a failed cleanup
left. Bootstrap objects (ptest-bootstrap-*) are never touched. Workloads a test left scaled
are restored first, so the components the finders call answer. Finders run in
order: objects that refer to others go first.
"""

from __future__ import annotations

import json

from collections import Counter
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING

from podiumd_tests.bootstrap.names import TEST_CATALOGUS_RSIN
from podiumd_tests.bootstrap.names import ZGW_CLIENT_ID
from podiumd_tests.bootstrap.names import ZGW_PRODUCTAANVRAAG_CLIENT_ID
from podiumd_tests.bootstrap.names import ZGW_PRODUCTAANVRAAG_STORE_KEY
from podiumd_tests.bootstrap.names import ZGW_STORE_KEY
from podiumd_tests.bootstrap.runner import check
from podiumd_tests.bootstrap.steps import STEPS
from podiumd_tests.clients.platform import mailpit_client
from podiumd_tests.clients.platform import objecten_client
from podiumd_tests.clients.platform import openklant_client
from podiumd_tests.clients.platform import opennotificaties_client
from podiumd_tests.clients.platform import openzaak_client
from podiumd_tests.json_data import entries
from podiumd_tests.mailpit import delete_message
from podiumd_tests.oab import DESTRUCTION_LISTS
from podiumd_tests.openformulieren import remove_form
from podiumd_tests.openformulieren import tagged_forms
from podiumd_tests.process import ProcessError
from podiumd_tests.results import RUN_TAG
from podiumd_tests.results import run_started
from podiumd_tests.seed.catalogi import CATALOGUS_TYPES
from podiumd_tests.seed.objecten import OBJECTTYPES
from podiumd_tests.seed.opennotificaties import delete_abonnement
from podiumd_tests.seed.openzaak import BESLUITEN
from podiumd_tests.seed.openzaak import CATALOGI
from podiumd_tests.seed.openzaak import DOCUMENTEN
from podiumd_tests.seed.openzaak import ZAKEN
from podiumd_tests.seed.openzaak import delete_besluit
from podiumd_tests.seed.openzaak import delete_zaak
from podiumd_tests.workloads import restore
from podiumd_tests.workloads import restore_solo
from podiumd_tests.workloads import scaled_leftovers
from podiumd_tests.workloads import solo_leftovers

if TYPE_CHECKING:
    from collections.abc import Callable
    from datetime import datetime

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject

# The audit trail names sweep as the actor of its deletions.
SWEEP_TAG = "podiumd-tests-sweep"
# Fields that name a swept object, first present one wins.
_NAME_KEYS = ("url", "name", "Subject", "ID")


def _line(entry: Swept) -> str:
    return f"{entry.action:<8} {entry.kind:<20} {entry.name} {entry.detail}".rstrip()


def sweep_report(swept: list[Swept]) -> str:
    """One line per leftover or skipped kind, and one count of the kept objects, for the terminal."""
    shown = [entry for entry in swept if entry.action != "kept"]
    lines = [_line(entry) for entry in shown]
    kept = Counter(entry.kind for entry in swept if entry.action == "kept")
    if kept:
        kinds = ", ".join(f"{kind} {count}" for kind, count in kept.items())
        lines.append(
            f"kept     {kept.total()} run-tagged objects of runs after the cutoff ({kinds}): lower --older-than"
        )
    return "\n".join(lines) or "nothing to sweep"


def is_stale(item: object, cutoff: datetime) -> bool:
    """Return whether the item carries a run tag of a run that started before cutoff (a legacy tag always counts)."""
    for tag in RUN_TAG.findall(json.dumps(item)):
        started = run_started(tag)
        if started is None or started < cutoff:
            return True
    return False


def _delete(client: ApiClient) -> Callable[[JsonObject], None]:
    return lambda item: client.delete(str(item["url"]))


@dataclass(frozen=True)
class Finder:  # pylint: disable=too-many-instance-attributes  # a record of one kind
    """One kind of leftover: where to list it and how to delete one."""

    kind: str
    component: str
    step: str
    client: Callable[[Environment], ApiClient]
    path: str
    params: dict[str, str]
    delete: Callable[[ApiClient], Callable[[JsonObject], None]] = _delete
    # Adds what tells whether an item is stale, from outside the item.
    with_context: Callable[[Environment, ApiClient, list[JsonObject]], list[JsonObject]] | None = None
    # A profile setting without which the bootstrap client has no rights to list this kind.
    setting: str = ""

    def items(self, env: Environment, client: ApiClient) -> list[JsonObject]:
        """Everything the list returns; Mailpit's search answers with "messages"."""
        if self.component == "mailpit":
            return entries(client.get(self.path, self.params).get("messages"))
        found = client.list(self.path, self.params)
        return self.with_context(env, client, found) if self.with_context else found


def _openzaak(env: Environment) -> ApiClient:
    return openzaak_client(env, ZGW_CLIENT_ID, ZGW_STORE_KEY, SWEEP_TAG)


def _openzaak_productaanvraag(env: Environment) -> ApiClient:
    return openzaak_client(env, ZGW_PRODUCTAANVRAAG_CLIENT_ID, ZGW_PRODUCTAANVRAAG_STORE_KEY, SWEEP_TAG)


def with_productaanvraag(env: Environment, openzaak: ApiClient, zaken: list[JsonObject]) -> list[JsonObject]:
    """Return the zaken, each started for a run-tagged productaanvraag with that object under "productaanvraag".

    The kenmerk of a productaanvraag that Open Formulieren registers is its public reference, without a run tag.
    """
    by_url = {str(zaak["url"]): zaak for zaak in zaken}
    for item in objecten_client(env).list("objects", {}):
        if not RUN_TAG.search(json.dumps(item)):
            continue
        for link in openzaak.list(f"{ZAKEN}/zaakobjecten", {"object": str(item["url"])}):
            zaak = str(link["zaak"])
            if zaak in by_url:
                by_url[zaak] = {**by_url[zaak], "productaanvraag": item}
    return list(by_url.values())


def _besluit(client: ApiClient) -> Callable[[JsonObject], None]:
    return lambda item: delete_besluit(client, str(item["url"]))


def _zaak(client: ApiClient) -> Callable[[JsonObject], None]:
    return lambda item: delete_zaak(client, str(item["url"]))


def _abonnement(client: ApiClient) -> Callable[[JsonObject], None]:
    return lambda item: delete_abonnement(client, str(item["url"]))


def _message(client: ApiClient) -> Callable[[JsonObject], None]:
    return lambda item: delete_message(client, str(item["ID"]))


RSIN = {"bronorganisatie": TEST_CATALOGUS_RSIN}
FINDERS: tuple[Finder, ...] = (
    Finder(
        "besluit",
        "openzaak",
        "openzaak-client",
        _openzaak,
        f"{BESLUITEN}/besluiten",
        {"verantwoordelijkeOrganisatie": TEST_CATALOGUS_RSIN},
        _besluit,
    ),
    Finder("zaak", "openzaak", "openzaak-client", _openzaak, f"{ZAKEN}/zaken", RSIN, _zaak),
    Finder(
        "productaanvraag zaak",
        "zac",
        "openzaak-client-productaanvraag",
        _openzaak_productaanvraag,
        f"{ZAKEN}/zaken",
        {},
        _zaak,
        with_productaanvraag,
        "productaanvraag_zaaktype",
    ),
    Finder("document", "openzaak", "openzaak-client", _openzaak, f"{DOCUMENTEN}/enkelvoudiginformatieobjecten", RSIN),
    Finder(
        "concept zaaktype", "openzaak", "openzaak-client", _openzaak, f"{CATALOGI}/zaaktypen", {"status": "concept"}
    ),
    Finder("internetaak", "openklant", "openklant-token", openklant_client, "internetaken", {}),
    Finder("klantcontact", "openklant", "openklant-token", openklant_client, "klantcontacten", {}),
    Finder("digitaal adres", "openklant", "openklant-token", openklant_client, "digitaleadressen", {}),
    Finder("partij", "openklant", "openklant-token", openklant_client, "partijen", {}),
    Finder("actor", "openklant", "openklant-token", openklant_client, "actoren", {}),
    Finder(
        "abonnement",
        "opennotificaties",
        "opennotificaties-client",
        opennotificaties_client,
        "abonnement",
        {},
        _abonnement,
    ),
    Finder("object", "objecten", "objecten-token", objecten_client, "objects", {}),
    Finder("mail", "mailpit", "", mailpit_client, "search", {"query": 'subject:"ptest-"'}, _message),
    Finder("mail", "mailpit", "", mailpit_client, "search", {"query": 'to:"ptest-"'}, _message),
)


@dataclass(frozen=True)
class Swept:
    """One leftover, or one kind that could not be searched."""

    kind: str
    name: str
    # "deleted", "restored" (a scaled workload), "found" (dry run), "failed", "skipped" or "kept" (run after the cutoff)
    action: str
    detail: str = ""


def _name(item: JsonObject) -> str:
    return str(next((item[key] for key in _NAME_KEYS if item.get(key)), "?"))


_DELETE_ERRORS = (AssertionError, OSError, ValueError, ProcessError)


def _sweep_items(  # noqa: PLR0913  # the objects and what to do with them
    kind: str,
    items: list[JsonObject],
    delete: Callable[[JsonObject], None],
    cutoff: datetime,
    *,
    dry_run: bool,
    done: str = "deleted",
) -> list[Swept]:
    swept = [_swept(kind, item, delete, cutoff, dry_run=dry_run, done=done) for item in items]
    return [entry for entry in swept if entry is not None]


def _swept(  # noqa: PLR0913  # the object and what to do with it
    kind: str,
    item: JsonObject,
    delete: Callable[[JsonObject], None],
    cutoff: datetime,
    *,
    dry_run: bool,
    done: str,
) -> Swept | None:
    """Return what happened to one object; None for a fresh one without the run tag."""
    if not is_stale(item, cutoff):
        return Swept(kind, _name(item), "kept") if RUN_TAG.search(json.dumps(item)) else None
    if dry_run:
        return Swept(kind, _name(item), "found")
    try:
        delete(item)
    except _DELETE_ERRORS as exc:
        return Swept(kind, _name(item), "failed", f"{type(exc).__name__}: {exc}")
    return Swept(kind, _name(item), done)


# A restored StatefulSet starts all its pods, e.g. three Solr nodes.
RESTORE_TIMEOUT = 600


def _sweep_scaled(env: Environment, cutoff: datetime, *, dry_run: bool) -> list[Swept]:
    """Give each workload a test left scaled its replicas back."""
    leftovers = scaled_leftovers(env)
    items: list[JsonObject] = [{"name": workload, "tag": tag} for workload, tag, _ in leftovers]
    replicas = {workload: count for workload, _, count in leftovers}

    def restore_one(item: JsonObject) -> None:
        # An operator's readiness gate keeps its StatefulSet's pods unready until the operator is restored after it.
        workload = str(item["name"])
        ready = not workload.startswith("statefulset/")
        restore(env.kube, workload, replicas[workload], RESTORE_TIMEOUT, ready=ready)

    return _sweep_items("scaled workload", items, restore_one, cutoff, dry_run=dry_run, done="restored")


def _sweep_solo(env: Environment, cutoff: datetime, *, dry_run: bool) -> list[Swept]:
    """Set back the configuration fields a test left changed."""
    leftovers = {f"{change.deployment} {change.model}": change for change in solo_leftovers(env)}
    items: list[JsonObject] = [{"name": name, "tag": change.tag} for name, change in leftovers.items()]

    def restore_one(item: JsonObject) -> None:
        change = leftovers[str(item["name"])]
        restore_solo(env.kube, change.deployment, change.model, change.record)

    return _sweep_items("changed configuration", items, restore_one, cutoff, dry_run=dry_run, done="restored")


def _skip_reason(env: Environment, finder: Finder, present: set[str]) -> str | None:
    """Why the finder cannot run: its component, bootstrap step or profile setting is missing; else None."""
    reason = env.capabilities.skip_reason(finder.component)
    if reason is None and finder.step and finder.step not in present:
        reason = f"bootstrap step {finder.step} missing"
    if reason is None and finder.setting and not env.profile.settings.get(finder.setting):
        reason = f"profile {env.profile.name} has no settings.{finder.setting}"
    return reason


TAGGED_TYPES = {types.kind: types for types in (DESTRUCTION_LISTS, CATALOGUS_TYPES, OBJECTTYPES)}
# Kinds the APIs cannot list or delete, with their component: listed and deleted with a Django snippet.
SNIPPET_KINDS = (("form", "openformulieren"), *((types.kind, types.component) for types in TAGGED_TYPES.values()))


def _sweep_by_snippet(env: Environment, kind: str, cutoff: datetime, *, dry_run: bool) -> list[Swept]:
    if kind == "form":
        names, remove = tagged_forms(env), partial(remove_form, env)
    else:
        names, remove = TAGGED_TYPES[kind].tagged(env), partial(TAGGED_TYPES[kind].remove, env)
    items: list[JsonObject] = [{"name": name} for name in names]
    return _sweep_items(kind, items, lambda item: remove(str(item["name"])), cutoff, dry_run=dry_run)


def sweep(env: Environment, cutoff: datetime, *, dry_run: bool) -> list[Swept]:
    """Restore (or with dry_run, list) stale scaled workloads and configuration, then delete stale tagged objects.

    The objects of every finder, then the snippet kinds.
    """
    reason = env.capabilities.skip_reason("cluster")
    if reason:
        swept = [Swept(kind, "", "skipped", reason) for kind in ("scaled workload", "changed configuration")]
    else:
        swept = [*_sweep_scaled(env, cutoff, dry_run=dry_run), *_sweep_solo(env, cutoff, dry_run=dry_run)]
    present = {outcome.step for outcome in check(env, STEPS) if outcome.action == "present"}
    for finder in FINDERS:
        reason = _skip_reason(env, finder, present)
        if reason:
            swept.append(Swept(finder.kind, "", "skipped", reason))
            continue
        client = finder.client(env)
        swept += _sweep_items(finder.kind, finder.items(env, client), finder.delete(client), cutoff, dry_run=dry_run)
    for kind, component in SNIPPET_KINDS:
        reason = env.capabilities.skip_reason(component, "cluster")
        swept += (
            [Swept(kind, "", "skipped", reason)] if reason else _sweep_by_snippet(env, kind, cutoff, dry_run=dry_run)
        )
    return swept
