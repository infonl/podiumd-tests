"""Open Zaak test data through the ZGW APIs; every factory registers its deleter."""

from __future__ import annotations

import base64
import calendar
import functools
import re
import secrets
import tempfile

from dataclasses import dataclass
from datetime import UTC
from datetime import date
from datetime import datetime
from datetime import timedelta
from http import HTTPStatus
from pathlib import Path
from typing import TYPE_CHECKING
from typing import cast

import pytest

from podiumd_tests.bootstrap.names import TEST_CATALOGUS_RSIN
from podiumd_tests.bootstrap.names import ZGW_CLIENT_ID
from podiumd_tests.bootstrap.names import ZGW_STORE_KEY
from podiumd_tests.clients.api import per_thread
from podiumd_tests.clients.platform import openzaak_client
from podiumd_tests.django_snippets import run_snippet
from podiumd_tests.json_data import entries
from podiumd_tests.json_data import section
from podiumd_tests.json_data import strings
from podiumd_tests.lock import file_lock
from podiumd_tests.responses import expect_status
from podiumd_tests.wait import wait_until

if TYPE_CHECKING:
    from collections.abc import Callable

    import requests

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.registry import ResourceRegistry

ZAKEN = "zaken/api/v1"
DELETE_TIMEOUT = 30
# Open Zaak answers 204 to the DELETE of a zaak with a resultaat from this release on (open-zaak-1).
DELETE_WITH_RESULTAAT_FIXED = (1, 31, 0)
# django-loose-fk 2.0.0 turns a deleted local object in a list filter into "not found" instead of a 500.
DELETED_OBJECT_FILTER_FIXED = (1, 31, 0)
# Held by every create of a besluit without identificatie, across test workers: Open Zaak 1.29.3 gives besluiten
# created at the same time the same identificatie and answers 500 (open-zaak-8).
BESLUIT_CREATE_LOCK = Path(tempfile.gettempdir()) / "podiumd-tests-besluit-create.lock"
CATALOGI = "catalogi/api/v1"


OPEN_ZAAK_UTC_DATE = (
    "[open-zaak-18] Open Zaak 1.29.3 checks and derives dates with the UTC date and ZAC dates in Europe/Amsterdam: "
    "from 00:00 to 01:00 CET a besluit of today is refused, the archiefactiedatum a day early; "
    "not yet reported upstream"
)


def today() -> str:
    """Today's date as the ZGW APIs expect it."""
    return datetime.now(tz=UTC).date().isoformat()


def expect_utc_date_defect(reason: str = OPEN_ZAAK_UTC_DATE) -> None:
    """Mark the test as a known defect (open-zaak-18 by default) while the local date is ahead of the UTC date."""
    if date.today() != datetime.now(tz=UTC).date():  # noqa: DTZ011  # the apps' local date
        pytest.xfail(reason)


# An ISO 8601 period as Open Zaak's archiefactietermijn holds it.
_PERIOD = re.compile(r"P(?:(?P<Y>\d+)Y)?(?:(?P<M>\d+)M)?(?:(?P<W>\d+)W)?(?:(?P<D>\d+)D)?")
MONTHS_PER_YEAR = 12


def after_period(day: str, period: str) -> str:
    """Return the date the period after day, as Open Zaak adds archiefactietermijn: a day past a month's end clamps."""
    found = _PERIOD.fullmatch(period)
    if not found:
        msg = f"not a period of years, months, weeks and days: {period}"
        raise ValueError(msg)
    units = found.groupdict(default="0")
    start = date.fromisoformat(day)
    months = start.year * MONTHS_PER_YEAR + start.month - 1
    months += int(units["Y"]) * MONTHS_PER_YEAR + int(units["M"])
    year, month = divmod(months, MONTHS_PER_YEAR)
    month_end = calendar.monthrange(year, month + 1)[1]
    clamped = date(year, month + 1, min(start.day, month_end))
    shift = timedelta(weeks=int(units["W"]), days=int(units["D"]))
    return (clamped + shift).isoformat()


def _create(openzaak: ApiClient, registry: ResourceRegistry, path: str, body: dict[str, object]) -> JsonObject:
    created = openzaak.post(path, body)
    url = str(created["url"])
    registry.add(f"{path} {url}", lambda: openzaak.delete(url))
    return created


def make_applicatie(openzaak_autorisaties: ApiClient, registry: ResourceRegistry) -> JsonObject:
    """Create a run-tagged applicatie that may read catalogi, through the Autorisaties API."""
    client_id = registry.tagged(f"applicatie-{secrets.token_hex(4)}")
    body: dict[str, object] = {
        "clientIds": [client_id],
        "label": client_id,
        "heeftAlleAutorisaties": False,
        "autorisaties": [{"component": "ztc", "scopes": ["catalogi.lezen"]}],
    }
    return _create(openzaak_autorisaties, registry, "autorisaties/api/v1/applicaties", body)


def delete_zaak(
    openzaak: ApiClient, url: str, *, with_documents: bool = False, timeout: float = DELETE_TIMEOUT
) -> None:
    """DELETE a zaak, retrying until it is gone; with_documents also its documents, which Open Zaak keeps.

    Open Zaak 1.29.3 answers 500 on deleting a zaak with a resultaat although it deletes it
    (the ETag of the deleted resultaat is recalculated; test_closed_zaak_delete_answers_204
    tracks it). It also answers 500 and keeps the zaak when another client (ZAC) adds a rol
    during the delete. A 500 counts as deleted only when the zaak is gone.
    """

    def is_deleted() -> bool:
        response = openzaak.request(
            "DELETE", url, HTTPStatus.NO_CONTENT, HTTPStatus.NOT_FOUND, HTTPStatus.INTERNAL_SERVER_ERROR
        )
        if response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR:
            openzaak.request("GET", url, HTTPStatus.NOT_FOUND)
        return True

    documents = (
        [str(link["informatieobject"]) for link in openzaak.list(f"{ZAKEN}/zaakinformatieobjecten", {"zaak": url})]
        if with_documents
        else []
    )
    wait_until(is_deleted, timeout=timeout, description=f"DELETE {url}")
    for document in documents:
        openzaak.delete(document)


def audittrail(env: Environment, url: str) -> list[tuple[str, ...]]:
    """Return (resource, actie, gebruikersId, gebruikersWeergave, toelichting) per audittrail entry of a hoofdobject.

    Oldest first; the gebruiker is the user_id and user_representation in the token of the client that made the change.
    """
    found = run_snippet(env.kube, env.deployment_for("openzaak"), "openzaak_audittrail", {"url": url})
    return [tuple(str(value) for value in entry) for entry in cast("list[list[object]]", found)]


def zaak_body(registry: ResourceRegistry, zaaktype: str, **fields: object) -> dict[str, object]:
    """Return a zaak's body with the run tag in its omschrijving; fields override defaults, None drops one."""
    body: dict[str, object] = {
        "bronorganisatie": TEST_CATALOGUS_RSIN,
        "verantwoordelijkeOrganisatie": TEST_CATALOGUS_RSIN,
        "zaaktype": zaaktype,
        "startdatum": today(),
        "omschrijving": registry.tagged("zaak"),
        "vertrouwelijkheidaanduiding": "openbaar",
        **fields,
    }
    return {field: value for field, value in body.items() if value is not None}


def make_zaak(openzaak: ApiClient, registry: ResourceRegistry, zaaktype: str, **fields: object) -> JsonObject:
    """Create a zaak as zaak_body describes it."""
    zaak = openzaak.post(f"{ZAKEN}/zaken", zaak_body(registry, zaaktype, **fields))
    delete_zaak_at_cleanup(openzaak, registry, str(zaak["url"]))
    return zaak


def zaak_maker(
    env: Environment, run_tag: str, registry: ResourceRegistry, zaaktype: str, **fields: object
) -> Callable[[], JsonObject]:
    """Return a call that makes a zaak as make_zaak does, with an Open Zaak client per thread."""
    openzaak = per_thread(lambda: openzaak_client(env, ZGW_CLIENT_ID, ZGW_STORE_KEY, run_tag))
    return lambda: make_zaak(openzaak(), registry, zaaktype, **fields)


def delete_zaak_at_cleanup(
    openzaak: ApiClient,
    registry: ResourceRegistry,
    url: str,
    *,
    with_documents: bool = False,
    timeout: float = DELETE_TIMEOUT,
) -> None:
    """Register delete_zaak of a zaak for cleanup."""
    registry.add(f"zaak {url}", lambda: delete_zaak(openzaak, url, with_documents=with_documents, timeout=timeout))


DOCUMENTEN = "documenten/api/v1"
# The vertrouwelijkheidaanduidingen of the ZGW APIs, lowest first; ZAC offers these eight.
VERTROUWELIJKHEIDAANDUIDINGEN = (
    "openbaar",
    "beperkt_openbaar",
    "intern",
    "zaakvertrouwelijk",
    "vertrouwelijk",
    "confidentieel",
    "geheim",
    "zeer_geheim",
)
BESLUITEN = "besluiten/api/v1"


@dataclass(frozen=True)
class ZaaktypeParts:
    """The types configured on a zaaktype, looked up once."""

    zaaktype: str
    statustypen: list[JsonObject]  # by volgnummer; the last is the eindstatus
    roltypen: dict[str, str]  # omschrijvingGeneriek -> url
    informatieobjecttype: str
    eigenschappen: dict[str, str]  # naam -> url
    besluittype: str  # "" when the zaaktype has none
    resultaattypen: list[str]


def published_zaaktype(openzaak: ApiClient, identificatie: str, step: str) -> JsonObject:
    """Return the published zaaktype with this identificatie that bootstrap step `step` creates."""
    zaaktypen = openzaak.list(f"{CATALOGI}/zaaktypen", {"identificatie": identificatie})
    found = [zaaktype for zaaktype in zaaktypen if not zaaktype.get("concept")]
    if not found:
        msg = f"zaaktype {identificatie} missing: bootstrap step {step}"
        raise LookupError(msg)
    return found[0]


def zaaktype_parts(openzaak: ApiClient, zaaktype: JsonObject) -> ZaaktypeParts:
    """Look up the statustypen, roltypen, informatieobjecttype, eigenschappen, besluittype and resultaattypen."""
    url = str(zaaktype["url"])
    statustypen = sorted(
        openzaak.list(f"{CATALOGI}/statustypen", {"zaaktype": url}),
        key=lambda statustype: int(str(statustype["volgnummer"])),
    )
    roltypen = {
        str(roltype["omschrijvingGeneriek"]): str(roltype["url"])
        for roltype in openzaak.list(f"{CATALOGI}/roltypen", {"zaaktype": url})
    }
    eigenschappen = {
        str(eigenschap["naam"]): str(eigenschap["url"])
        for eigenschap in openzaak.list(f"{CATALOGI}/eigenschappen", {"zaaktype": url})
    }
    besluittypen = openzaak.list(f"{CATALOGI}/besluittypen", {"zaaktypen": url})
    resultaattypen = [
        str(resultaattype["url"]) for resultaattype in openzaak.list(f"{CATALOGI}/resultaattypen", {"zaaktype": url})
    ]
    iots = strings(zaaktype.get("informatieobjecttypen"))
    besluittype = str(besluittypen[0]["url"]) if besluittypen else ""
    return ZaaktypeParts(url, statustypen, roltypen, iots[0], eigenschappen, besluittype, resultaattypen)


def status_body(zaak: JsonObject, statustype: str, toelichting: str = "", gezet: datetime | None = None) -> JsonObject:
    """Return the body of a status of a zaak, set now or at gezet."""
    return {
        "zaak": zaak["url"],
        "statustype": statustype,
        "datumStatusGezet": (gezet or datetime.now(tz=UTC)).isoformat(),
        "statustoelichting": toelichting,
    }


def make_status(
    openzaak: ApiClient, zaak: JsonObject, statustype: str, toelichting: str = "", gezet: datetime | None = None
) -> JsonObject:
    """Create a status of a zaak, set now or at gezet; deleted with the zaak."""
    return openzaak.post(f"{ZAKEN}/statussen", status_body(zaak, statustype, toelichting, gezet))


def make_substatus(openzaak: ApiClient, zaak: JsonObject, omschrijving: str, **fields: object) -> JsonObject:
    """Create a substatus of a zaak; deleted with the zaak."""
    return openzaak.post(f"{ZAKEN}/substatussen", {"zaak": zaak["url"], "omschrijving": omschrijving, **fields})


def close_zaak(
    openzaak: ApiClient, zaak: JsonObject, parts: ZaaktypeParts, gezet: datetime | None = None
) -> JsonObject:
    """Close a zaak with the zaaktype's first resultaattype and its eindstatus (at gezet); the closed zaak.

    Open Zaak then sets einddatum, archiefnominatie and archiefactiedatum from the resultaattype.
    """
    body = {"zaak": zaak["url"], "resultaattype": parts.resultaattypen[0], "toelichting": "afgehandeld"}
    openzaak.post(f"{ZAKEN}/resultaten", body)
    make_status(openzaak, zaak, str(parts.statustypen[-1]["url"]), "Afgehandeld", gezet)
    return openzaak.get(str(zaak["url"]))


# Open Zaak's handelingen on an existing zaak, in the order run_handelingen calls them, and the CloudEvent type each
# sends with ENABLE_CLOUD_EVENTS.
HANDELINGEN = {
    "zaak_opschorten": "nl.overheid.zaken.zaak-opgeschort",
    "zaak_verlengen": "nl.overheid.zaken.zaak-verlengd",
    "zaak_bijwerken": "nl.overheid.zaken.zaak-bijgewerkt",
    "zaak_afsluiten": "nl.overheid.zaken.zaak-afgesloten",
}
ZAAK_GEREGISTREERD = "nl.overheid.zaken.zaak-geregistreerd"
DOCUMENT_GEREGISTREERD = "nl.overheid.documenten.document-geregistreerd"
BESLUIT_VERWERKT = "nl.overheid.besluiten.besluit-verwerkt"


def _without_zaak(body: JsonObject) -> JsonObject:
    """Return a sub-object's body for a handeling, which links it to the zaak itself."""
    return {field: value for field, value in body.items() if field != "zaak"}


def registreer_zaak(
    openzaak: ApiClient, registry: ResourceRegistry, parts: ZaaktypeParts, document: JsonObject
) -> JsonObject:
    """POST zaak_registreren: a zaak with its first status, an initiator, a zaakobject and the document in one call.

    Returns Open Zaak's answer: zaak, status, rollen, zaakobjecten and zaakinformatieobjecten.
    """
    none: JsonObject = {"url": None}
    body = {
        "zaak": zaak_body(registry, parts.zaaktype),
        "status": _without_zaak(status_body(none, str(parts.statustypen[0]["url"]))),
        "rollen": [_without_zaak(rol_body(registry, none, parts.roltypen["initiator"], inpBsn="999990019"))],
        "zaakobjecten": [_without_zaak(zaakobject_body(none))],
        "zaakinformatieobjecten": [{"informatieobject": document["url"], "titel": registry.tagged("koppeling")}],
    }
    created = openzaak.post(f"{ZAKEN}/zaak_registreren", body)
    delete_zaak_at_cleanup(openzaak, registry, str(section(created, "zaak")["url"]))
    return created


def registreer_document(
    openzaak: ApiClient, registry: ResourceRegistry, zaak: JsonObject, informatieobjecttype: str
) -> JsonObject:
    """POST document_registreren: a text document linked to the zaak in one call; Open Zaak's answer.

    The answer holds the enkelvoudiginformatieobject and the zaakinformatieobject.
    """
    body = {
        "enkelvoudiginformatieobject": text_document_body(registry, informatieobjecttype),
        "zaakinformatieobject": {"zaak": zaak["url"], "titel": registry.tagged("koppeling")},
    }
    created = openzaak.post(f"{DOCUMENTEN}/document_registreren", body)
    # The link goes before the document.
    for key in ("enkelvoudiginformatieobject", "zaakinformatieobject"):
        url = str(section(created, key)["url"])
        registry.add(f"{key} {url}", functools.partial(openzaak.delete, url))
    return created


def verwerk_besluit(
    openzaak: ApiClient, registry: ResourceRegistry, zaak: JsonObject, besluittype: str, document: JsonObject
) -> JsonObject:
    """POST besluit_verwerken: a besluit on the zaak with the document linked, in one call; Open Zaak's answer.

    The answer holds the besluit and its besluitinformatieobjecten.
    """
    besluit = besluit_body(registry, besluittype, zaak=zaak["url"])
    body = {"besluit": besluit, "besluitinformatieobjecten": [{"informatieobject": document["url"]}]}
    created = openzaak.post(f"{BESLUITEN}/besluit_verwerken", body)
    url = str(section(created, "besluit")["url"])
    registry.add(f"besluit {url}", lambda: delete_besluit(openzaak, url))
    return created


def run_handelingen(
    openzaak: ApiClient, registry: ResourceRegistry, zaak: JsonObject, parts: ZaaktypeParts
) -> dict[str, JsonObject]:
    """Suspend, extend, update (keeping its rollen) and close a zaak through Open Zaak's handelingen; the answer of
    each by its name in HANDELINGEN.

    Each sets a status; zaak_afsluiten sets the eindstatus with the first resultaattype.
    """
    first, eind = (str(parts.statustypen[index]["url"]) for index in (0, -1))
    listed = openzaak.list(f"{ZAKEN}/rollen", {"zaak": str(zaak["url"])})
    rollen = [_without_zaak(rol) for rol in listed]
    bodies: dict[str, JsonObject] = {
        "zaak_opschorten": {"zaak": {"opschorting": {"indicatie": True, "reden": registry.tagged("opschorting")}}},
        "zaak_verlengen": {"zaak": {"verlenging": {"duur": "P5D", "reden": registry.tagged("verlenging")}}},
        "zaak_bijwerken": {"zaak": {"toelichting": registry.tagged("bijgewerkt")}, "rollen": rollen},
        "zaak_afsluiten": {"zaak": {}, "resultaat": {"resultaattype": parts.resultaattypen[0]}},
    }
    answers: dict[str, JsonObject] = {}
    for handeling, body in bodies.items():
        status = _without_zaak(status_body(zaak, eind if handeling == "zaak_afsluiten" else first))
        path = f"{ZAKEN}/{handeling}/{zaak['uuid']}"
        response = openzaak.request("POST", path, HTTPStatus.OK, json={**body, "status": status})
        answers[handeling] = cast("JsonObject", response.json())
    return answers


def cloudevents_off(env: Environment) -> str | None:
    """Return the skip reason when Open Zaak sends no CloudEvents of its own (its default), else None."""
    if env.variable("openzaak", "ENABLE_CLOUD_EVENTS") == "True":
        return None
    return "Open Zaak sends no CloudEvents: podiumd chart value openzaak.settings.enableCloudEvents is off"


def zaakobject_body(zaak: JsonObject) -> JsonObject:
    """Return the body of a zaakobject of type overige on a zaak; deleted with the zaak."""
    return {
        "zaak": zaak["url"],
        "objectType": "overige",
        "objectTypeOverige": "ptest",
        "relatieomschrijving": "ptest",
        "objectIdentificatie": {"overigeData": {"a": 1}},
    }


def zaakeigenschap_body(zaak: JsonObject, parts: ZaaktypeParts) -> JsonObject:
    """Return the body of the value 12-AB-34 for the test zaaktype's eigenschap kenteken; deleted with the zaak."""
    return {"zaak": zaak["url"], "eigenschap": parts.eigenschappen["kenteken"], "waarde": "12-AB-34"}


# The _zoek and list filter for the BSN of a natuurlijk-persoon rol.
BSN_FILTER = "rol__betrokkeneIdentificatie__natuurlijkPersoon__inpBsn"


def make_rol(  # noqa: PLR0913, PLR0917  # the rol's fields
    openzaak: ApiClient,
    registry: ResourceRegistry,
    zaak: JsonObject,
    roltype: str,
    betrokkene_type: str = "natuurlijk_persoon",
    machtiging: str = "",
    **identificatie: object,
) -> JsonObject:
    """Create a rol on a zaak; identificatie is the betrokkeneIdentificatie (e.g. inpBsn=...).

    machtiging: the indicatieMachtiging, gemachtigde or machtiginggever.
    """
    body = rol_body(registry, zaak, roltype, betrokkene_type, machtiging, **identificatie)
    return _create(openzaak, registry, f"{ZAKEN}/rollen", body)


def rol_body(
    registry: ResourceRegistry,
    zaak: JsonObject,
    roltype: str,
    betrokkene_type: str = "natuurlijk_persoon",
    machtiging: str = "",
    **identificatie: object,
) -> dict[str, object]:
    """Return the body of a rol on a zaak whose roltoelichting carries the run tag (see make_rol)."""
    return {
        "zaak": zaak["url"],
        "betrokkeneType": betrokkene_type,
        "roltype": roltype,
        "roltoelichting": registry.tagged("rol"),
        "indicatieMachtiging": machtiging,
        "betrokkeneIdentificatie": identificatie,
    }


def document_body(
    registry: ResourceRegistry, informatieobjecttype: str, size: int, **fields: object
) -> dict[str, object]:
    """Build an enkelvoudig informatieobject of size bytes whose titel carries the run tag; fields override defaults."""
    return {
        "bronorganisatie": TEST_CATALOGUS_RSIN,
        "creatiedatum": today(),
        "titel": registry.tagged("document"),
        "auteur": "podiumd-tests",
        "taal": "dut",
        "bestandsnaam": "ptest.txt",
        "formaat": "text/plain",
        "informatieobjecttype": informatieobjecttype,
        "bestandsomvang": size,
        "indicatieGebruiksrecht": False,
        "vertrouwelijkheidaanduiding": "openbaar",
        **fields,
    }


def make_document(
    openzaak: ApiClient,
    registry: ResourceRegistry,
    informatieobjecttype: str,
    inhoud: str = "podiumd-tests",
    **fields: object,
) -> JsonObject:
    """Create an enkelvoudig informatieobject with text inhoud whose titel carries the run tag."""
    body = text_document_body(registry, informatieobjecttype, inhoud, **fields)
    return _create(openzaak, registry, f"{DOCUMENTEN}/enkelvoudiginformatieobjecten", body)


def text_document_body(
    registry: ResourceRegistry, informatieobjecttype: str, inhoud: str = "podiumd-tests", **fields: object
) -> dict[str, object]:
    """Build an enkelvoudig informatieobject with text inhoud whose titel carries the run tag."""
    content = inhoud.encode()
    body = document_body(registry, informatieobjecttype, len(content), **fields)
    return {"inhoud": base64.b64encode(content).decode(), **body}


def make_document_in_parts(
    openzaak: ApiClient, registry: ResourceRegistry, informatieobjecttype: str, content: bytes, **fields: object
) -> JsonObject:
    """Create a document without inhoud whose bestandsdelen carry content; it stays locked (unlock merges them)."""
    body = document_body(registry, informatieobjecttype, len(content), formaat="application/octet-stream", **fields)
    document = _create(openzaak, registry, f"{DOCUMENTEN}/enkelvoudiginformatieobjecten", body)
    # The parts are multipart uploads: the client's JSON Content-Type must not go along.
    headers = {name: value for name, value in openzaak.headers().items() if name.lower() != "content-type"}
    offset = 0
    for part in entries(document.get("bestandsdelen")):
        size = int(str(part["omvang"]))
        upload = openzaak.http.put(
            str(part["url"]),
            headers=headers,
            data={"lock": document["lock"]},
            files={"inhoud": ("deel", content[offset : offset + size])},
        )
        expect_status(upload, HTTPStatus.OK)
        offset += size
    return document


def make_gebruiksrechten(openzaak: ApiClient, registry: ResourceRegistry, document: JsonObject) -> JsonObject:
    """Create gebruiksrechten of a document; Open Zaak then sets its indicatieGebruiksrecht to true."""
    body = {
        "informatieobject": document["url"],
        "startdatum": f"{today()}T00:00:00Z",
        "omschrijvingVoorwaarden": registry.tagged("gebruiksrechten"),
    }
    return _create(openzaak, registry, f"{DOCUMENTEN}/gebruiksrechten", body)


def link_document(
    openzaak: ApiClient, registry: ResourceRegistry, zaak: JsonObject, document: JsonObject
) -> JsonObject:
    """Create a zaakinformatieobject linking a document to a zaak."""
    body = {"zaak": zaak["url"], "informatieobject": document["url"], "titel": registry.tagged("koppeling")}
    return _create(openzaak, registry, f"{ZAKEN}/zaakinformatieobjecten", body)


def download(openzaak: ApiClient, document: JsonObject) -> requests.Response:
    """GET the content of a document; the response, whatever its status."""
    return openzaak.http.get(f"{document['url']}/download", headers={**openzaak.headers(), "Accept": "*/*"})


def objectinformatieobjecten(openzaak: ApiClient, document: JsonObject) -> list[JsonObject]:
    """Return the objectinformatieobjecten of a document that the client may list."""
    return openzaak.list(f"{DOCUMENTEN}/objectinformatieobjecten", {"informatieobject": str(document["url"])})


def fill_zaak(
    openzaak: ApiClient, registry: ResourceRegistry, zaak: JsonObject, parts: ZaaktypeParts
) -> dict[str, JsonObject]:
    """Give a zaak a status, rol, zaakobject, eigenschap and linked document; by the zaak field naming each.

    No resultaat: deleting a zaak with one answers 500 on Open Zaak 1.29.3 (open-zaak-1).
    """
    document = make_document(openzaak, registry, parts.informatieobjecttype)
    return {
        "status": make_status(openzaak, zaak, str(parts.statustypen[0]["url"])),
        "rollen": make_rol(openzaak, registry, zaak, parts.roltypen["initiator"], inpBsn="999990019"),
        "zaakobjecten": openzaak.post(f"{ZAKEN}/zaakobjecten", zaakobject_body(zaak)),
        "eigenschappen": openzaak.post(f"{zaak['url']}/zaakeigenschappen", zaakeigenschap_body(zaak, parts)),
        "zaakinformatieobjecten": link_document(openzaak, registry, zaak, document),
    }


def clean_up_new_documents(openzaak: ApiClient, registry: ResourceRegistry, zaak: JsonObject) -> None:
    """Delete, at cleanup, the documents another component links to the zaak (e.g. a portal upload).

    Register it after the zaak, so it runs before the zaak is deleted.
    """

    registry.add(f"new documents of zaak {zaak['url']}", lambda: delete_documents_of(openzaak, str(zaak["url"])))


def delete_documents_of(openzaak: ApiClient, zaak: str) -> None:
    """Delete the documents linked to a zaak, with their links."""
    for link in openzaak.list(f"{ZAKEN}/zaakinformatieobjecten", {"zaak": zaak}):
        openzaak.delete(str(link["url"]))
        openzaak.delete(str(link["informatieobject"]))


def besluit_body(registry: ResourceRegistry, besluittype: str, **fields: object) -> dict[str, object]:
    """Return a besluit's body with the run tag in identificatie and toelichting; fields override defaults, None drops
    one.

    The identificatie is the suite's own: Open Zaak 1.29.3 generates the same one for concurrent creates (open-zaak-8).
    """
    body: dict[str, object] = {
        "identificatie": registry.tagged(f"besluit-{secrets.token_hex(4)}"),
        "verantwoordelijkeOrganisatie": TEST_CATALOGUS_RSIN,
        "besluittype": besluittype,
        "datum": today(),
        "ingangsdatum": today(),
        "toelichting": registry.tagged("besluit"),
        **fields,
    }
    return {key: value for key, value in body.items() if value is not None}


def make_besluit(openzaak: ApiClient, registry: ResourceRegistry, besluittype: str, **fields: object) -> JsonObject:
    """Create a besluit as besluit_body describes it."""
    given = besluit_body(registry, besluittype, **fields)
    if "identificatie" in given:
        besluit = openzaak.post(f"{BESLUITEN}/besluiten", given)
    else:
        with file_lock(BESLUIT_CREATE_LOCK):
            besluit = openzaak.post(f"{BESLUITEN}/besluiten", given)
    url = str(besluit["url"])
    registry.add(f"besluit {url}", lambda: delete_besluit(openzaak, url))
    return besluit


def force_unlock(openzaak: ApiClient, document_url: str) -> None:
    """Unlock a document without its lock id (scope documenten.geforceerd-unlock), e.g. after a failed ZAC action."""
    openzaak.request("POST", f"{document_url}/unlock", HTTPStatus.NO_CONTENT, json={})


def delete_besluit(openzaak: ApiClient, url: str) -> None:
    """DELETE a besluit after its besluitinformatieobjecten: Open Zaak 1.29.3 answers 500 otherwise (open-zaak-7)."""
    for link in openzaak.list(f"{BESLUITEN}/besluitinformatieobjecten", {"besluit": url}):
        openzaak.delete(str(link["url"]))
    openzaak.delete(url)


def link_besluit_document(
    openzaak: ApiClient, registry: ResourceRegistry, besluit: JsonObject, document: JsonObject
) -> JsonObject:
    """Create a besluitinformatieobject linking a document to a besluit; register it after the document."""
    body = {"besluit": besluit["url"], "informatieobject": document["url"]}
    return _create(openzaak, registry, f"{BESLUITEN}/besluitinformatieobjecten", body)


def zaaktype_body(registry: ResourceRegistry, catalogus: str, **fields: object) -> dict[str, object]:
    """Build a zaaktype of a catalogus whose identificatie carries the run tag; fields override defaults."""
    return {
        "identificatie": registry.tagged(f"zaaktype-{secrets.token_hex(3)}"),
        "omschrijving": "podiumd-tests concept",
        "vertrouwelijkheidaanduiding": "openbaar",
        "doel": "podiumd-tests",
        "aanleiding": "podiumd-tests",
        "indicatieInternOfExtern": "extern",
        "handelingInitiator": "Indienen",
        "onderwerp": "Test",
        "handelingBehandelaar": "Behandelen",
        "doorlooptijd": "P30D",
        "opschortingEnAanhoudingMogelijk": False,
        "verlengingMogelijk": False,
        "publicatieIndicatie": False,
        "productenOfDiensten": [],
        "referentieproces": {"naam": "podiumd-tests"},
        "verantwoordelijke": TEST_CATALOGUS_RSIN,
        "beginGeldigheid": today(),
        "versiedatum": today(),
        "catalogus": catalogus,
        "besluittypen": [],
        "deelzaaktypen": [],
        "gerelateerdeZaaktypen": [],
        **fields,
    }


def make_concept_zaaktype(
    openzaak: ApiClient, registry: ResourceRegistry, catalogus: str, **fields: object
) -> JsonObject:
    """Create a concept zaaktype in a catalogus; concepts can be deleted, published zaaktypen cannot."""
    return _create(openzaak, registry, f"{CATALOGI}/zaaktypen", zaaktype_body(registry, catalogus, **fields))
