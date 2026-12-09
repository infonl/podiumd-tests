"""ZAC's handling of productaanvragen: the zaak it starts, its contactgegevens and the Inbox productaanvragen."""

from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import cast

from podiumd_tests.bootstrap.bpmn import INTAKE
from podiumd_tests.json_data import entries
from podiumd_tests.json_data import section
from podiumd_tests.openformulieren import OMSCHRIJVING
from podiumd_tests.openformulieren import complete_submission
from podiumd_tests.openformulieren import logged_in_submission
from podiumd_tests.openformulieren import make_form
from podiumd_tests.openformulieren import productaanvraag_registration
from podiumd_tests.openformulieren import submit
from podiumd_tests.responses import expect_status
from podiumd_tests.seed.objecten import forget_productaanvraag
from podiumd_tests.seed.objecten import productaanvragen
from podiumd_tests.seed.openzaak import ZAKEN
from podiumd_tests.seed.openzaak import delete_zaak
from podiumd_tests.seed.zac_zaaktype import make_zac_zaaktype
from podiumd_tests.seed.zac_zaaktype import zac_as_admin
from podiumd_tests.wait import wait_until
from podiumd_tests.zac import PRODUCTAANVRAAG_TIMEOUT
from podiumd_tests.zac import end_process_at_cleanup
from podiumd_tests.zac import list_page
from podiumd_tests.zac import read_zaak
from podiumd_tests.zac import recent_zaken
from podiumd_tests.zac_taken import open_task

if TYPE_CHECKING:
    from collections.abc import Mapping
    from collections.abc import Sequence

    import requests

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.catalogi import ZaaktypeTypes
    from podiumd_tests.seed.registry import ResourceRegistry


# The roltoelichting of a rol ZAC takes from a productaanvraag.
OVERGENOMEN = "Overgenomen vanuit de product aanvraag"


def productaanvraag_rollen(openzaak: ApiClient, zaak: JsonObject) -> set[tuple[str, str, str]]:
    """(omschrijvingGeneriek, betrokkeneType, BSN or KvK-nummer) of each rol ZAC took from the productaanvraag."""
    rollen = openzaak.list(f"{ZAKEN}/rollen", {"zaak": str(zaak["url"])})
    found: set[tuple[str, str, str]] = set()
    for rol in rollen:
        if rol.get("roltoelichting") == OVERGENOMEN:
            identificatie = section(rol, "betrokkeneIdentificatie")
            nummer = identificatie.get("inpBsn") or identificatie.get("kvkNummer")
            found.add((str(rol["omschrijvingGeneriek"]), str(rol["betrokkeneType"]), str(nummer)))
    return found


def added_rollen(openzaak: ApiClient, zaak: JsonObject) -> set[tuple[str, str, str]]:
    """Return productaanvraag_rollen once ZAC has added one: for a CMMN zaak it does so after starting the case."""
    return wait_until(
        lambda: productaanvraag_rollen(openzaak, zaak) or None,
        timeout=PRODUCTAANVRAAG_TIMEOUT,
        description=f"rollen of zaak {zaak['identificatie']} from its productaanvraag",
    )


def paired_zaak(openzaak: ApiClient, zaak: JsonObject, productaanvraag: JsonObject) -> None:
    """Wait until ZAC has linked the productaanvraag object to the zaak as a zaakobject.

    ZAC writes to the zaak after Open Zaak lists it; a zaak deleted before then makes Open Zaak answer ZAC 500.
    """

    def is_linked() -> bool:
        found = openzaak.list(f"{ZAKEN}/zaakobjecten", {"zaak": str(zaak["url"])})
        return any(item.get("object") == productaanvraag["url"] for item in found)

    wait_until(is_linked, timeout=PRODUCTAANVRAAG_TIMEOUT, description=f"zaakobject of zaak {zaak['identificatie']}")


def productaanvraag_zaken(openzaak: ApiClient, kenmerk: str) -> list[JsonObject]:
    """Return the zaken started since yesterday with the productaanvraag's kenmerk in the toelichting."""
    # ZAC quotes it ("met kenmerk '<kenmerk>'"), so a kenmerk that is a prefix of another one does not match it.
    quoted = f"'{kenmerk}'"  # noqa: B907  # ZAC's quotes, not Python's repr
    return [zaak for zaak in recent_zaken(openzaak) if quoted in str(zaak.get("toelichting") or "")]


def productaanvraag_zaak(
    openzaak: ApiClient, registry: ResourceRegistry, kenmerk: str, timeout: float = PRODUCTAANVRAAG_TIMEOUT
) -> JsonObject:
    """Return the zaak ZAC starts for a productaanvraag, with its kenmerk in the toelichting; cleanup deletes it.

    openzaak: a client that may read and delete zaken of the zaaktype (bootstrap openzaak-client-productaanvraag).
    """

    def started() -> JsonObject | None:
        return next(iter(productaanvraag_zaken(openzaak, kenmerk)), None)

    def delete() -> None:
        zaak = started()
        if zaak:
            delete_zaak(openzaak, str(zaak["url"]), with_documents=True)

    # Registered before the wait, so a zaak started after a timeout goes too.
    registry.add(f"zaak for productaanvraag {kenmerk}", delete)
    return wait_until(started, timeout=timeout, interval=3, description=f"zaak for productaanvraag {kenmerk}")


def handled_zaak(
    zac: requests.Session, zac_url: str, openzaak: ApiClient, registry: ResourceRegistry, kenmerk: str
) -> JsonObject:
    """Return the BPMN zaak ZAC starts for the productaanvraag, once ZAC has handled it (its process started)."""
    zaak = productaanvraag_zaak(openzaak, registry, kenmerk)
    end_process_at_cleanup(zac, zac_url, registry, zaak)
    open_task(zac, zac_url, str(zaak["uuid"]), INTAKE)
    return zaak


def zaak_with_contactgegevens(zac: requests.Session, zac_url: str, uuid: str) -> JsonObject:
    """Return the zaak as ZAC shows it, once ZAC has linked the aanvraag's contactgegevens to it.

    ZAC links them after it assigned the zaak and added the betrokkenen, right before it sends the
    ontvangstbevestiging.
    """

    def shown() -> JsonObject | None:
        found = read_zaak(zac, zac_url, uuid)
        return found if found.get("zaakSpecificContactDetails") else None

    return wait_until(shown, timeout=PRODUCTAANVRAAG_TIMEOUT, description=f"contactgegevens on zaak {uuid}")


def inbox_productaanvragen(http: requests.Session, zac_url: str, productaanvraagtype: str) -> list[JsonObject]:
    """Return the entries of ZAC's Inbox productaanvragen of the productaanvraagtype."""
    return entries(inbox_productaanvragen_page(http, zac_url, productaanvraagtype, 0, 100).get("resultaten"))


def inbox_productaanvragen_page(
    http: requests.Session, zac_url: str, productaanvraagtype: str, page: int, max_results: int
) -> JsonObject:
    """Return one page of ZAC's Inbox productaanvragen of the productaanvraagtype, with its totaal."""
    return list_page(http, f"{zac_url}/rest/inbox-productaanvragen", {"type": productaanvraagtype}, page, max_results)


def inbox_productaanvraag(http: requests.Session, zac_url: str, productaanvraagtype: str) -> JsonObject:
    """Return the first entry of ZAC's Inbox productaanvragen of the productaanvraagtype, once ZAC lists one."""
    return wait_until(
        lambda: next(iter(inbox_productaanvragen(http, zac_url, productaanvraagtype)), None),
        timeout=PRODUCTAANVRAAG_TIMEOUT,
        description=f"productaanvraag {productaanvraagtype} in the Inbox productaanvragen",
    )


def clean_up_inbox_entries(
    http: requests.Session, zac_url: str, registry: ResourceRegistry, productaanvraagtype: str
) -> None:
    """Delete, at cleanup, the entries of ZAC's Inbox productaanvragen of the productaanvraagtype."""

    def delete() -> None:
        for entry in inbox_productaanvragen(http, zac_url, productaanvraagtype):
            expect_status(http.delete(f"{zac_url}/rest/inbox-productaanvragen/{entry['id']}"), HTTPStatus.NO_CONTENT)

    registry.add(f"Inbox productaanvragen of type {productaanvraagtype}", delete)


def productaanvraag_zaaktype(  # noqa: PLR0913  # the zaaktype's parts
    env: Environment,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    template: JsonObject,
    *,
    aanvraagtype: str,
    types: ZaaktypeTypes,
    kvk: bool = True,
) -> requests.Session:
    """Configure a throwaway zaaktype in ZAC for productaanvragen of aanvraagtype; a ZAC admin session that may use it.

    The BRP koppeling is on: without it ZAC adds no initiator from the productaanvraag. kvk: the KvK koppeling.
    """
    koppelingen = {"brpKoppelen": True, "kvkKoppelen": kvk}
    chosen = {"productaanvraagtype": aanvraagtype, "betrokkeneKoppelingen": koppelingen}
    make_zac_zaaktype(env, openzaak, registry, template, types=types, zaakafhandelparameters=chosen)
    # A login after make_zac_zaaktype: ZAC reads the rights on the zaaktype at login.
    return zac_as_admin(env)


def submit_digid_aanvraag(  # noqa: PLR0913  # the form's parts
    env: Environment,
    objecten: ApiClient,
    registry: ResourceRegistry,
    *,
    objecttype: str,
    aanvraagtype: str,
    bsn: str,
) -> JsonObject:
    """Submit a new DigiD form as an inwoner with this BSN; the data of the productaanvraag it registered in Objecten.

    The form registers the logged-in BSN as initiator (productaanvraag_registration). Cleanup deletes form and object.
    """
    slug = registry.tagged("digid-aanvraag")
    registration = productaanvraag_registration(env, objecttype, aanvraagtype, login="digid_oidc")
    make_form(env, registry, slug, [OMSCHRIJVING], registration, ("digid_oidc",))
    http, submission, headers = logged_in_submission(env, registry, slug, "digid_oidc", {"bsn": [bsn]})
    data = {"omschrijving": slug}
    status = complete_submission(env, http, submission, headers, data, timeout=PRODUCTAANVRAAG_TIMEOUT)
    return registered_productaanvraag(objecten, registry, str(status["publicReference"]))


def submit_form_aanvraag(  # noqa: PLR0913, PLR0917  # the form's parts
    env: Environment,
    http: requests.Session,
    objecten: ApiClient,
    registry: ResourceRegistry,
    registration: Mapping[str, object],
    components: Sequence[Mapping[str, object]],
    data: Mapping[str, object],
    *,
    registers: bool = True,
) -> JsonObject:
    """Make a form with slug data["omschrijving"] and the registration, and submit it anonymously; its status (submit).

    The status's publicReference is the productaanvraag's kenmerk. Cleanup deletes form, submission and object.
    """
    slug = str(data["omschrijving"])
    make_form(env, registry, slug, components, registration)
    status = submit(env, http, registry, slug, data, timeout=PRODUCTAANVRAAG_TIMEOUT, registers=registers)
    forget_productaanvraag(objecten, registry, str(status["publicReference"]))
    return status


def zaakgeometrie(geometry: JsonObject) -> JsonObject:
    """Return the zaakgeometrie ZAC makes of a productaanvraag's geometry: each pair turned to longitude first."""

    def turned(coordinates: list[object]) -> list[object]:
        if all(isinstance(number, float) for number in coordinates):
            return list(reversed(coordinates))
        return [turned(cast("list[object]", nested)) for nested in coordinates]

    return {"type": geometry["type"], "coordinates": turned(cast("list[object]", geometry["coordinates"]))}


def registered_productaanvraag(objecten: ApiClient, registry: ResourceRegistry, kenmerk: str) -> JsonObject:
    """Return the data of the one productaanvraag Open Formulieren registered in Objecten; cleanup deletes it."""
    forget_productaanvraag(objecten, registry, kenmerk)
    found = productaanvragen(objecten, kenmerk)
    if len(found) != 1:
        msg = f"{len(found)} productaanvraag objects with kenmerk {kenmerk}"
        raise AssertionError(msg)
    return section(section(found[0], "record"), "data")
