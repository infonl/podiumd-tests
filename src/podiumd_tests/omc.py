"""OMC informs an inwoner of their zaak or bericht through Notify, here the mock server."""

from __future__ import annotations

import base64
import gzip
import time
import uuid

from dataclasses import dataclass
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

from podiumd_tests.bootstrap.omc import LISTEN_PATH
from podiumd_tests.bootstrap.omc import omc_token
from podiumd_tests.config import comma_list
from podiumd_tests.json_data import entries
from podiumd_tests.json_data import section
from podiumd_tests.mailpit import own_address
from podiumd_tests.mock_server import NOTIFY_EMAIL
from podiumd_tests.mock_server import NOTIFY_LETTER
from podiumd_tests.mock_server import NOTIFY_MESSAGEBOX
from podiumd_tests.mock_server import NOTIFY_SMS
from podiumd_tests.mock_server import Callback
from podiumd_tests.openinwoner import notification_outcome
from podiumd_tests.responses import expect_status
from podiumd_tests.seed.openklant import delete_klantcontact_tree
from podiumd_tests.seed.openklant import delete_partij
from podiumd_tests.seed.openklant import expanded
from podiumd_tests.seed.openklant import make_digitaal_adres
from podiumd_tests.seed.openklant import make_partij
from podiumd_tests.seed.openklant import make_partij_identificator
from podiumd_tests.seed.openklant import onderwerpobjecten_about
from podiumd_tests.seed.openklant import partijen_of
from podiumd_tests.seed.openklant import random_bsn
from podiumd_tests.seed.openklant import set_voorkeursadres
from podiumd_tests.seed.opennotificaties import delivery_statuses
from podiumd_tests.seed.openvtb import make_bericht
from podiumd_tests.seed.openvtb import publish_bericht
from podiumd_tests.seed.openzaak import make_document
from podiumd_tests.seed.openzaak import make_rol
from podiumd_tests.seed.openzaak import make_zaak
from podiumd_tests.wait import wait_until
from podiumd_tests.workloads import is_older_than
from podiumd_tests.zac import notificatie

if TYPE_CHECKING:
    import requests

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.openzaak import ZaaktypeParts
    from podiumd_tests.seed.registry import ResourceRegistry

# Notify's delivery receipts (callbacks) to OMC.
CONFIRM_PATH = "/Notify/Confirm"
# Open Zaak, Open Notificaties and OMC each hand the event on in a background task.
MAIL_TIMEOUT = 120
# The Notify mock's path and the key of the address in OMC's request body.
EMAIL = (NOTIFY_EMAIL, "email_address")
SMS = (NOTIFY_SMS, "phone_number")
MESSAGEBOX = (NOTIFY_MESSAGEBOX, "recipient")
# A letter without oplegbrief has no address field: Notify reads the address from the PDF.
LETTER = NOTIFY_LETTER
# OMC's whitelist value that allows every zaaktype identificatie.
EVERY = "*"
# Notify's delivery statuses in a receipt.
DELIVERED = "delivered"
PERMANENT_FAILURE = "permanent-failure"
# Logius' VerwerkingsCode in a failed Berichtenbox receipt's detailed_status_code for an inwoner without Berichtenbox or
# abonnement; OMC reads it from 2.4.3 on.
NO_ABONNEMENT = "NietActiefOfGeabonneerd"
# The brief a Berichtenbox bericht carries as bijlage.
BRIEF = "%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\ntrailer << /Root 1 0 R >>\n%%EOF\n"
# The bronorganisatie of a bijlage that names no document.
NO_ORGANISATIE = "002564440"


# The first OMC that reads an Open VTB 0.2.0 bericht (mijnOverheidBerichtenbox moved to the berichttype).
OMC_READS_NEW_OPENVTB = (2, 3, 2)
# The first OMC that keeps each request's notification to that request (QueryBase scoped, not a singleton).
OMC_REQUEST_SCOPED_QUERIES = (2, 4, 1)
# The first OMC that reads Logius' reason: no failed Berichtenbox klantcontact without abonnement (omc-11).
OMC_READS_LOGIUS_REASON = (2, 4, 3)
# The first OMC that answers 201 when it sent something and 202 when it sent nothing new (OMC #277).
OMC_ANSWERS_CREATED_WHEN_SENT = (2, 4, 2)
# xdist_group of the tests that make OMC process notifications: older OMCs mix up concurrent ones (omc-8).
OMC_LISTEN = "omc-listen"


def make_inwoner(
    openklant: ApiClient, registry: ResourceRegistry, adres: str, *andere: str, bsn: str | None = None
) -> str:
    """Give a partij with this BSN (default a new one) these digitale adressen (e-mail addresses or phones); the BSN.

    With andere, adres is the voorkeursDigitaalAdres. Open Klant allows one partij per BSN: a partij of a BRP person
    that exists already gets the addresses, and cleanup restores its voorkeursDigitaalAdres.
    """
    bsn = bsn or random_bsn()
    partij = _partij_of(openklant, registry, bsn)
    make_digitaal_adres(openklant, registry, partij, adres)
    for ander in andere:
        make_digitaal_adres(openklant, registry, partij, ander, standaard=False)
    if andere:
        set_voorkeursadres(openklant, bsn, adres)
    return bsn


def _partij_of(openklant: ApiClient, registry: ResourceRegistry, bsn: str) -> JsonObject:
    """Return the partij with this BSN; a new one when Open Klant has none."""
    found = partijen_of(openklant, bsn)
    if not found:
        partij = make_partij(openklant, registry)
        make_partij_identificator(openklant, registry, partij, "bsn", bsn)
        return partij
    partij = openklant.get(found[0])
    voorkeur = partij.get("voorkeursDigitaalAdres")
    registry.add(
        f"voorkeursDigitaalAdres of {found[0]}", lambda: openklant.patch(found[0], {"voorkeursDigitaalAdres": voorkeur})
    )
    return partij


@dataclass(frozen=True)
class InwonerZaak:
    """A zaak with its first status, whose initiator has a portal account and a digitaal adres in Open Klant."""

    parts: ZaaktypeParts
    zaak: JsonObject
    adres: str


def make_inwoner_zaak(  # the zaak's clients and the addresses
    openzaak: ApiClient,
    openklant: ApiClient,
    registry: ResourceRegistry,
    parts: ZaaktypeParts,
    adres: str,
    *andere: str,
) -> tuple[JsonObject, str]:
    """Create a zaak whose initiator is a new partij with these digitale adressen, as make_inwoner.

    Returns the zaak and the initiator's BSN.
    """
    bsn = make_inwoner(openklant, registry, adres, *andere)
    zaak = make_zaak(openzaak, registry, parts.zaaktype)
    make_rol(openzaak, registry, zaak, parts.roltypen["initiator"], inpBsn=bsn)
    return zaak, bsn


@dataclass(frozen=True)
class BerichtenboxChain:
    """The clients of Open VTB → Open Notificaties → OMC → Notify, with the test's registry and zaaktype."""

    env: Environment
    berichten: ApiClient
    openklant: ApiClient
    openzaak: ApiClient
    registry: ResourceRegistry
    parts: ZaaktypeParts


@dataclass(frozen=True)
class Published:
    """A Berichtenbox bericht to an inwoner; adres: the inwoner's e-mail address, empty when OMC makes the partij."""

    bericht: JsonObject
    bsn: str
    adres: str

    @property
    def uuid(self) -> str:
        """The bericht's uuid, which OMC's klantcontacten and Notify references name."""
        return str(self.bericht["uuid"])


def publish_berichtenbox_bericht(  # noqa: PLR0913  # the bericht's variants
    chain: BerichtenboxChain,
    *,
    partij: bool = True,
    brief: bool = True,
    brieven: int = 1,
    via_openvtb: bool = True,
    berichtenbox: bool = True,
) -> Published:
    """Create a Berichtenbox bericht with bijlagen to a new inwoner and publish it through Open VTB.

    partij: the inwoner has a partij with an e-mail address beforehand; otherwise OMC creates the partij.
    brief: brieven bijlagen, each BRIEF in Open Zaak named brief-<n>.pdf; otherwise one document that does not exist.
    via_openvtb: Open VTB publishes it; otherwise its publicatiedatum is tomorrow and the caller sends the event.
    berichtenbox: the berichttype is for MijnOverheid's Berichtenbox; otherwise a gemeentelijk berichttype.
    """
    registry, openklant = chain.registry, chain.openklant
    adres = own_address(registry) if partij else ""
    if partij:
        bsn = make_inwoner(openklant, registry, adres)
    else:
        bsn = random_bsn()
        registry.add(f"partij of {bsn}", lambda: [delete_partij(openklant, url) for url in partijen_of(openklant, bsn)])
    documents: list[tuple[str, str, str]] = [(NO_ORGANISATIE, str(uuid.uuid4()), "brief.pdf")]
    if brief:
        documents = []
        for number in range(1, brieven + 1):
            pdf = {"bestandsnaam": f"brief-{number}.pdf", "formaat": "application/pdf"}
            document = make_document(chain.openzaak, registry, chain.parts.informatieobjecttype, BRIEF, **pdf)
            document_uuid = str(document["url"]).rsplit("/", 1)[-1]
            documents.append((str(document["bronorganisatie"]), document_uuid, pdf["bestandsnaam"]))
    bijlagen = [
        {"informatieObject": f"urn:nld:oin:{bronorganisatie}:uuid:{document_uuid}", "omschrijving": naam}
        for bronorganisatie, document_uuid, naam in documents
    ]
    tomorrow = datetime.now(tz=UTC) + timedelta(days=1)
    later = {} if via_openvtb else {"publicatiedatum": tomorrow.isoformat()}
    ontvanger = f"urn:nld:brp:bsn:{bsn}"
    bericht = make_bericht(
        chain.env, chain.berichten, registry, ontvanger, berichtenbox=berichtenbox, bijlagen=bijlagen, **later
    )
    clean_up_klantcontacten(openklant, registry, str(bericht["uuid"]))
    if via_openvtb:
        publish_bericht(chain.env, str(bericht["uuid"]))
    return Published(bericht, bsn, adres)


def only_partij(openklant: ApiClient, bsn: str) -> str:
    """Return the uuid of the only partij with this BSN; fail when Open Klant has none or more."""
    partijen = partijen_of(openklant, bsn)
    if len(partijen) != 1:
        msg = f"Open Klant has {len(partijen)} partijen with BSN {bsn}: {partijen}"
        raise AssertionError(msg)
    return partijen[0].rsplit("/", 1)[-1]


def notify_request(env: Environment, channel: tuple[str, str], adres: str, template: str = "") -> JsonObject:
    """Return the mock server's record of OMC's Notify request to adres, with the template of OMC setting `template`.

    A Berichtenbox request has no template: leave `template` empty.
    """
    template_id = env.variable("omc", template) if template else None

    def is_wanted(entry: JsonObject) -> bool:
        body = section(entry, "body")
        return body.get(channel[1]) == adres and body.get("template_id") == template_id

    sent = template or channel[0]
    return Callback(env, channel[0]).wait_for(is_wanted, timeout=MAIL_TIMEOUT, description=f"OMC {sent} to {adres}")


def notify_bodies(env: Environment, channel: tuple[str, str], template: str = "") -> list[JsonObject]:
    """Return the bodies of all OMC's Notify requests on the channel with the template of OMC setting `template`.

    A Berichtenbox request has no template: leave `template` empty.
    """
    template_id = env.variable("omc", template) if template else None
    bodies = (section(entry, "body") for entry in Callback(env, channel[0]).received())
    return [body for body in bodies if body.get("template_id") == template_id]


def confirm_delivery(  # noqa: PLR0913  # the receipt's fields
    http: requests.Session,
    env: Environment,
    sent: JsonObject,
    to: str,
    kind: str,
    *,
    status: str = DELIVERED,
    reason: str | None = None,
) -> None:
    """POST Notify's delivery receipt with this status for the sent notification (a mock server record) to OMC.

    kind: Notify's notification_type (email, sms, messagebox, letter).
    reason: the receipt's detailed_status_code, for the Berichtenbox Logius' VerwerkingsCode.
    """
    body = section(sent, "body")
    now = datetime.now(tz=UTC).isoformat()
    receipt = {
        "id": sent["id"],
        "reference": body["reference"],
        "to": to,
        "status": status,
        "created_at": now,
        "completed_at": now,
        "sent_at": now,
        "notification_type": kind,
        "template_id": body.get("template_id"),
        "template_version": 1,
        "detailed_status_code": reason,
    }
    token = omc_token(env, time.time())
    url = env.profile.urls["omc"] + CONFIRM_PATH
    confirm = http.post(url, json=receipt, headers={"Authorization": f"Bearer {token}"})
    expect_status(confirm, HTTPStatus.OK, HTTPStatus.CREATED, HTTPStatus.ACCEPTED)


def clean_up_klantcontacten(openklant: ApiClient, registry: ResourceRegistry, object_id: str) -> None:
    """Delete, at cleanup, the klantcontacten OMC registers about object_id."""

    def delete() -> None:
        for item in onderwerpobjecten_about(openklant, object_id):
            delete_klantcontact_tree(openklant, str(section(item, "klantcontact").get("url")))

    registry.add(f"klantcontacten about {object_id}", delete)


def is_about(body: JsonObject, object_id: str) -> bool:
    """Return whether the reference of OMC's Notify request (base64 of gzipped JSON) names object_id."""
    try:
        reference = gzip.decompress(base64.b64decode(str(body.get("reference")))).decode()
    except (ValueError, OSError):  # not base64 (binascii.Error), not gzip (BadGzipFile) or not UTF-8
        return False
    return object_id in reference


def notify_request_about(env: Environment, path: str, object_id: str) -> JsonObject:
    """Return the mock server's record of OMC's Notify request on path (LETTER, ...) whose reference names object_id."""
    return Callback(env, path).wait_for(
        lambda entry: is_about(section(entry, "body"), object_id),
        timeout=MAIL_TIMEOUT,
        description=f"OMC {path} about {object_id}",
    )


def notify_requests_about(env: Environment, path: str, object_id: str) -> list[JsonObject]:
    """Return the mock server's records of OMC's Notify requests on path whose reference names object_id."""
    return [entry for entry in Callback(env, path).received() if is_about(section(entry, "body"), object_id)]


@dataclass(frozen=True)
class OmcKlantcontact:
    """A klantcontact OMC registered: its kanaal, outcome, text and whom it links."""

    kanaal: str
    gelukt: bool
    verdere_actie: bool
    inhoud: str
    partijen: tuple[str, ...]
    actoren: tuple[str, ...]


def omc_klantcontacten(openklant: ApiClient, object_id: str, count: int) -> list[OmcKlantcontact]:
    """Wait until OMC registered `count` klantcontacten about object_id (a bericht uuid); return them, oldest first."""

    def registered() -> list[JsonObject] | None:
        found = onderwerpobjecten_about(openklant, object_id)
        return found if len(found) >= count else None

    about = wait_until(
        registered,
        timeout=MAIL_TIMEOUT,
        description=f"{count} klantcontacten about {object_id} in Open Klant",
    )
    klantcontacten = [openklant.get(str(section(item, "klantcontact").get("url"))) for item in about]
    klantcontacten.sort(key=lambda klantcontact: str(klantcontact.get("plaatsgevondenOp")))
    return [_omc_klantcontact(openklant, klantcontact) for klantcontact in klantcontacten]


def omc_klantcontacten_with(openklant: ApiClient, object_id: str, kanaal: str) -> list[OmcKlantcontact]:
    """Wait until OMC registered a klantcontact with the kanaal about object_id; return all of them, oldest first."""

    def found_kanaal() -> list[OmcKlantcontact] | None:
        found = omc_klantcontacten(openklant, object_id, 1)
        return found if any(klantcontact.kanaal == kanaal for klantcontact in found) else None

    return wait_until(found_kanaal, timeout=MAIL_TIMEOUT, description=f"a {kanaal} klantcontact about {object_id}")


def _omc_klantcontact(openklant: ApiClient, klantcontact: JsonObject) -> OmcKlantcontact:
    betrokkenen = expanded(openklant, str(klantcontact["url"]), "hadBetrokkenen")
    return OmcKlantcontact(
        kanaal=str(klantcontact.get("kanaal")),
        gelukt=klantcontact.get("indicatieContactGelukt") is True,
        verdere_actie=klantcontact.get("verdereActieOndernomen") is True,
        inhoud=str(klantcontact.get("inhoud")),
        partijen=tuple(str(section(betrokkene, "wasPartij").get("uuid")) for betrokkene in betrokkenen),
        actoren=tuple(str(actor.get("uuid")) for actor in entries(klantcontact.get("hadBetrokkenActoren"))),
    )


def listen(http: requests.Session, env: Environment, body: object, issued: float | None = None) -> requests.Response:
    """POST a notification to OMC's Events/Listen with the token its abonnement uses, issued now unless given."""
    token = omc_token(env, time.time() if issued is None else issued)
    url = env.profile.urls["omc"] + LISTEN_PATH
    return http.post(url, json=body, headers={"Authorization": f"Bearer {token}"})


def listen_answers(env: Environment, resource_url: str) -> list[int | None]:
    """Return OMC's HTTP statuses to Open Notificaties' deliveries of the notification about resource_url."""
    return delivery_statuses(env, LISTEN_PATH, resource_url=resource_url)


def sent_status(env: Environment) -> HTTPStatus:
    """Return OMC's answer to a notification it sent something for."""
    return HTTPStatus.ACCEPTED if is_older_than(env, "omc", OMC_ANSWERS_CREATED_WHEN_SENT) else HTTPStatus.CREATED


def expect_outcome(response: requests.Response, status: int, reason: str) -> None:
    """Fail unless OMC answered status with reason in its statusDescription."""
    description = str(expect_status(response, status).json().get("statusDescription"))
    if reason not in description:
        msg = f"OMC answered {status} without {reason!r}: {description}"
        raise AssertionError(msg)


def is_listed(env: Environment, setting: str, value: str) -> bool:
    """Return whether OMC's comma-separated setting lists value or EVERY."""
    listed = comma_list(env.variable("omc", setting))
    return value in listed or EVERY in listed


def is_switched_on(env: Environment, setting: str) -> bool:
    """Return whether OMC's boolean setting is true."""
    return env.variable("omc", setting).strip().lower() in {"true", "1"}


def setting_skip(env: Environment, setting: str, value: str, *, listed: bool) -> str | None:
    """Skip reason when OMC's setting does not list value (listed=True) or does (listed=False), else None."""
    if is_listed(env, setting, value) == listed:
        return None
    current = env.variable("omc", setting)
    return f"OMC's {setting} is {current!r}, which {'lacks' if listed else 'allows'} {value}"


def zaak_notificatie(zaak: JsonObject, resource: str, url: str) -> JsonObject:
    """Return the notificatie of a new resource (url) of the zaak, with the kenmerken OMC requires."""
    kenmerken = {key: zaak[key] for key in ("zaaktype", "bronorganisatie", "vertrouwelijkheidaanduiding")}
    return notificatie("zaken", resource, url, "create", hoofd_object=str(zaak["url"]), **kenmerken)


def besluit_notificatie(besluit: JsonObject, link: JsonObject) -> JsonObject:
    """Return the notificatie of a document linked to the besluit (link: the besluitinformatieobject)."""
    kenmerken = {key: besluit[key] for key in ("besluittype", "verantwoordelijkeOrganisatie")}
    besluit_url = str(besluit["url"])
    return notificatie(
        "besluiten", "besluitinformatieobject", str(link["url"]), "create", hoofd_object=besluit_url, **kenmerken
    )


def bericht_event(kind: str, bericht: str) -> JsonObject:
    """Return Open VTB's CloudEvent of this kind (bericht-gepubliceerd, ...) about the bericht (uuid)."""
    return {
        "specversion": "1.0",
        "type": f"nl.overheid.berichten.{kind}",
        "source": "urn:nld:openvtb",
        "id": str(uuid.uuid4()),
        "subject": bericht,
    }


def portal_outcome(env: Environment, resource_url: str) -> JsonObject:
    """Open Inwoner's record of the notification about the resource, once it handled it (notification_outcome)."""

    def handled() -> JsonObject | None:
        outcome = notification_outcome(env, resource_url)
        return outcome if outcome and outcome["status"] in {"success", "failed", "skipped"} else None

    return wait_until(handled, timeout=MAIL_TIMEOUT, interval=2, description=f"Open Inwoner handles {resource_url}")
