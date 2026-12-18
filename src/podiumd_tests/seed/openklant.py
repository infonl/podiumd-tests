"""Open Klant test data; every factory registers its deleter."""

from __future__ import annotations

import random
import secrets

from datetime import UTC
from datetime import datetime
from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import cast

from podiumd_tests.json_data import entries
from podiumd_tests.json_data import section

if TYPE_CHECKING:
    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.registry import ResourceRegistry

# BSNs of the BRP test set and KvK numbers of the KvK test set are shared by every team;
# generated numbers keep tests independent of what others left behind.
_rng = random.SystemRandom()
# A remainder of 10 has no single-digit check digit.
_NO_CHECK_DIGIT = 10
# Second digits of 06 numbers that libphonenumber accepts as Dutch mobile numbers; Open Inwoner refuses the others.
_MOBILE_RANGES = "1234568"


def random_bsn() -> str:
    """Return a random 9-digit number that passes the BSN eleven test (elfproef)."""
    while True:
        digits = [_rng.randint(0, 9) for _ in range(8)]
        weights = range(9, 1, -1)
        total = sum(digit * weight for digit, weight in zip(digits, weights, strict=True))
        last = total % 11
        if last != _NO_CHECK_DIGIT and digits[0] != 0:  # the check digit is weighted -1
            return "".join(map(str, [*digits, last]))


def random_phone_number() -> str:
    """Return a random Dutch mobile number in international form, as OMC sends a national 06 number (+316)."""
    return f"+316{secrets.choice(_MOBILE_RANGES)}{secrets.randbelow(10**7):07d}"


def random_kvk_nummer() -> str:
    """Return a random 8-digit KvK number."""
    return str(_rng.randint(10_000_000, 99_999_999))


def random_vestigingsnummer() -> str:
    """Return a random 12-digit vestigingsnummer."""
    return str(_rng.randint(100_000_000_000, 999_999_999_999))


def random_nummer() -> str:
    """Return a random 10-digit nummer for a partij, klantcontact or internetaak.

    Open Klant 2.15 numbers new objects as highest + 1 without a lock: parallel creates
    then collide on the unique nummer and get 500. An explicit nummer avoids that race.
    """
    return str(_rng.randint(1_000_000_000, 9_999_999_999))


def _create(openklant: ApiClient, registry: ResourceRegistry, path: str, body: dict[str, object]) -> JsonObject:
    created = openklant.post(path, body)
    url = str(created["url"])
    registry.add(f"{path} {url}", lambda: openklant.delete(url))
    return created


def ref(obj: JsonObject) -> dict[str, str]:
    """Return the {"uuid": …} reference Open Klant uses between its objects."""
    return {"uuid": str(obj["uuid"])}


def make_partij(openklant: ApiClient, registry: ResourceRegistry, **fields: object) -> JsonObject:
    """Create a persoon-partij named after the run tag; fields override the defaults."""
    body: dict[str, object] = {
        "nummer": random_nummer(),
        "soortPartij": "persoon",
        "indicatieActief": True,
        "indicatieGeheimhouding": False,
        "voorkeurstaal": "nld",
        "partijIdentificatie": {"contactnaam": {"voornaam": "PodiumD", "achternaam": registry.tagged("partij")}},
        "digitaleAdressen": [],
        "rekeningnummers": [],
        "voorkeursDigitaalAdres": None,
        "voorkeursRekeningnummer": None,
        **fields,
    }
    return _create(openklant, registry, "partijen", body)


def make_organisatie(openklant: ApiClient, registry: ResourceRegistry) -> JsonObject:
    """Create an organisatie-partij named after the run tag."""
    return make_partij(
        openklant, registry, soortPartij="organisatie", partijIdentificatie={"naam": registry.tagged("bv")}
    )


# codeObjecttype and codeRegister of a partij-identificator per codeSoortObjectId.
IDENTIFICATOR_TYPES = {
    "bsn": ("natuurlijk_persoon", "brp"),
    "kvk_nummer": ("niet_natuurlijk_persoon", "hr"),
    "rsin": ("niet_natuurlijk_persoon", "hr"),
    "vestigingsnummer": ("vestiging", "hr"),
}


def partij_identificator_body(
    partij: JsonObject | None, kind: str, number: str, van: JsonObject | None = None
) -> dict[str, object]:
    """Return a partij-identificator of kind (a key of IDENTIFICATOR_TYPES) for the partij, or for none.

    van: the KvK-nummer's identificator a vestigingsnummer is a subIdentificator of.
    """
    objecttype, register = IDENTIFICATOR_TYPES[kind]
    body: dict[str, object] = {
        "identificeerdePartij": ref(partij) if partij else None,
        "anderePartijIdentificator": "",
        "partijIdentificator": {
            "codeObjecttype": objecttype,
            "codeSoortObjectId": kind,
            "objectId": number,
            "codeRegister": register,
        },
    }
    if van is not None:
        body["subIdentificatorVan"] = ref(van)
    return body


def make_partij_identificator(  # noqa: PLR0913  # the identificator and its owner
    openklant: ApiClient,
    registry: ResourceRegistry,
    partij: JsonObject,
    kind: str,
    number: str,
    *,
    van: JsonObject | None = None,
) -> JsonObject:
    """Create an identificator (partij_identificator_body) of a partij."""
    body = partij_identificator_body(partij, kind, number, van)
    return _create(openklant, registry, "partij-identificatoren", body)


def make_digitaal_adres(  # noqa: PLR0913  # the address and its owner
    openklant: ApiClient,
    registry: ResourceRegistry,
    partij: JsonObject | None,
    adres: str,
    betrokkene: JsonObject | None = None,
    *,
    standaard: bool | None = None,
    **fields: object,
) -> JsonObject:
    """Create an e-mail address, or telefoonnummer when adres has no @, of a partij or betrokkene.

    standaard: isStandaardAdres; by default a partij's address is its standard address. fields override the rest.
    """
    body: dict[str, object] = {
        "verstrektDoorBetrokkene": ref(betrokkene) if betrokkene else None,
        "verstrektDoorPartij": ref(partij) if partij else None,
        "adres": adres,
        "soortDigitaalAdres": "email" if "@" in adres else "telefoonnummer",
        "omschrijving": registry.tagged("adres"),
        "isStandaardAdres": partij is not None if standaard is None else standaard,
        **fields,
    }
    return _create(openklant, registry, "digitaleadressen", body)


def set_voorkeursadres(openklant: ApiClient, bsn: str, adres: str) -> None:
    """Make the digitaal adres with this value the voorkeursDigitaalAdres of the partij with this BSN."""
    partij = partijen_of(openklant, bsn)[0]
    found = next(digitaal for digitaal in digitale_adressen_of(openklant, partij) if digitaal["adres"] == adres)
    openklant.patch(partij, {"voorkeursDigitaalAdres": {"uuid": found["uuid"]}})


def klantcontact_body(registry: ResourceRegistry, **fields: object) -> dict[str, object]:
    """Return a klantcontact by phone whose onderwerp carries the run tag; fields override the defaults."""
    return {
        "nummer": random_nummer(),
        "kanaal": "telefoon",
        "onderwerp": registry.tagged("klantcontact"),
        "inhoud": "podiumd-tests",
        "indicatieContactGelukt": True,
        "taal": "nld",
        "vertrouwelijk": False,
        "plaatsgevondenOp": datetime.now(tz=UTC).isoformat(),
        **fields,
    }


def make_klantcontact(openklant: ApiClient, registry: ResourceRegistry, **fields: object) -> JsonObject:
    """Create a klantcontact (klantcontact_body) in Open Klant."""
    return _create(openklant, registry, "klantcontacten", klantcontact_body(registry, **fields))


def make_betrokkene(
    openklant: ApiClient, registry: ResourceRegistry, klantcontact: JsonObject, partij: JsonObject | None
) -> JsonObject:
    """Create a klant betrokken at a klantcontact, for a partij or anonymous."""
    body: dict[str, object] = {
        "wasPartij": ref(partij) if partij else None,
        "hadKlantcontact": ref(klantcontact),
        "rol": "klant",
        "initiator": True,
        "organisatienaam": "",
        "contactnaam": {"voorletters": "", "voornaam": "PodiumD", "voorvoegselAchternaam": "", "achternaam": "test"},
    }
    return _create(openklant, registry, "betrokkenen", body)


def make_actor(
    openklant: ApiClient,
    registry: ResourceRegistry,
    soort: str = "medewerker",
    name: str | None = None,
    objecttype: str = "act",
) -> JsonObject:
    """Create an actor (medewerker, organisatorische_eenheid, geautomatiseerde_actor); default name: the run tag.

    objecttype: its actoridentificator's codeObjecttype; ITA reads "grp" and "afd" as groep and afdeling.
    """
    name = name or registry.tagged(f"actor-{_rng.randint(0, 999_999)}")
    body: dict[str, object] = {
        "naam": name,
        "soortActor": soort,
        "indicatieActief": True,
        "actoridentificator": {
            "objectId": name,
            "codeObjecttype": objecttype,
            "codeRegister": "obj",
            "codeSoortObjectId": "idf",
        },
    }
    return _create(openklant, registry, "actoren", body)


def make_internetaak(
    openklant: ApiClient, registry: ResourceRegistry, klantcontact: JsonObject, actoren: list[JsonObject]
) -> JsonObject:
    """Create an internetaak to handle, raised by a klantcontact and assigned to actors."""
    body: dict[str, object] = {
        "nummer": random_nummer(),
        "gevraagdeHandeling": "Terugbellen",
        "aanleidinggevendKlantcontact": ref(klantcontact),
        "toegewezenAanActoren": [ref(actor) for actor in actoren],
        "toelichting": registry.tagged("internetaak"),
        "status": "te_verwerken",
    }
    return _create(openklant, registry, "internetaken", body)


def close_internetaak(openklant: ApiClient, taak: JsonObject) -> JsonObject:
    """Return the internetaak set to verwerkt, as a KCC medewerker closes it."""
    return openklant.patch(str(taak["url"]), {"status": "verwerkt"})


# (codeObjecttype, codeRegister, codeSoortObjectId) of what an onderwerpobject points at; ZAAK as KISS records it.
ZAAK = ("zgw-Zaak", "openzaak", "uuid")
FORMULIERINZENDING = ("formulierinzending", "Open Formulieren", "public_registration_reference")
# A zaak as ZAC looks up the zaak-specific contactgegevens (KlantClientService.findZaakSpecificContactDetails).
ZAC_ZAAK = ("zaak", "open-zaak", "uuid")


def onderwerpobject_body(
    klantcontact: JsonObject, object_id: str, codes: tuple[str, str, str] = ZAAK
) -> dict[str, object]:
    """Return an onderwerpobject linking a klantcontact to what it is about: a zaak or a form submission."""
    objecttype, register, soort = codes
    return {
        "klantcontact": ref(klantcontact),
        "onderwerpobjectidentificator": {
            "objectId": object_id,
            "codeObjecttype": objecttype,
            "codeRegister": register,
            "codeSoortObjectId": soort,
        },
    }


def make_onderwerpobject(
    openklant: ApiClient,
    registry: ResourceRegistry,
    klantcontact: JsonObject,
    object_id: str,
    codes: tuple[str, str, str] = ZAAK,
) -> JsonObject:
    """Create an onderwerpobject_body in Open Klant."""
    body = onderwerpobject_body(klantcontact, object_id, codes)
    return _create(openklant, registry, "onderwerpobjecten", body)


def make_reply(
    openklant: ApiClient, registry: ResourceRegistry, question: JsonObject, partij: JsonObject, **fields: object
) -> JsonObject:
    """Create a klantcontact of the partij replying to the question, as Open Inwoner reads an answer.

    The reply's onderwerpobject points at the question (wasKlantcontact); fields override klantcontact_body's.
    """
    reply = make_klantcontact(openklant, registry, **fields)
    make_betrokkene(openklant, registry, reply, partij)
    _create(openklant, registry, "onderwerpobjecten", {"klantcontact": ref(reply), "wasKlantcontact": ref(question)})
    return reply


def onderwerpobjecten_about(openklant: ApiClient, object_id: str) -> list[JsonObject]:
    """Return the onderwerpobjecten in Open Klant whose objectId is object_id (a zaak, bericht or klantcontact uuid)."""
    found = openklant.list("onderwerpobjecten", {"onderwerpobjectidentificatorObjectId": object_id})
    # Checked here too: a filter the server ignored would match every onderwerpobject.
    return [item for item in found if section(item, "onderwerpobjectidentificator").get("objectId") == object_id]


def object_klantcontacten(openklant: ApiClient, object_id: str) -> list[str]:
    """URLs of the klantcontacten an onderwerpobject links to object_id, such as a zaak's uuid."""
    return [str(section(found, "klantcontact")["url"]) for found in onderwerpobjecten_about(openklant, object_id)]


def clean_up_object_klantcontacten(openklant: ApiClient, registry: ResourceRegistry, object_id: str) -> None:
    """Delete, at cleanup, the klantcontacten about object_id with their trees."""
    registry.add(
        f"klantcontacten about {object_id}",
        lambda: [delete_klantcontact_tree(openklant, url) for url in object_klantcontacten(openklant, object_id)],
    )


# What a klantcontact links to: its interne taken, onderwerpobjecten and betrokkenen.
KLANTCONTACT_EXPAND = "leiddeTotInterneTaken,gingOverOnderwerpobjecten,hadBetrokkenen"


def delete_klantcontact_tree(openklant: ApiClient, url: str) -> None:
    """Delete a klantcontact with the interne taken, onderwerpobjecten, betrokkenen and their digitale adressen."""
    found = openklant.request("GET", url, HTTPStatus.OK, HTTPStatus.NOT_FOUND, params={"expand": KLANTCONTACT_EXPAND})
    if found.status_code == HTTPStatus.NOT_FOUND:
        return
    inlined = section(cast("JsonObject", found.json()), "_expand")
    # Open Klant keeps a betrokkene's digitale adressen when the betrokkene goes.
    for betrokkene in entries(inlined.get("hadBetrokkenen")):
        for adres in entries(betrokkene.get("digitaleAdressen")):
            openklant.delete(str(adres["url"]))
    for key in KLANTCONTACT_EXPAND.split(","):
        for item in entries(inlined.get(key)):
            openklant.delete(str(item["url"]))
    openklant.delete(url)


def partijen_of(openklant: ApiClient, object_id: str) -> list[str]:
    """URLs of the partijen identified by a BSN or KvK number."""
    identificatoren = openklant.list("partij-identificatoren", {"partijIdentificatorObjectId": object_id})
    return list(
        dict.fromkeys(str(section(identificator, "identificeerdePartij")["url"]) for identificator in identificatoren)
    )


def expanded(openklant: ApiClient, url: str, key: str) -> list[JsonObject]:
    """Return the objects that `expand=key` inlines in the object at the URL."""
    return entries(section(openklant.get(url, {"expand": key}), "_expand").get(key))


def klantcontacten_about(openklant: ApiClient, onderwerp: str, inhoud: str | None = None) -> list[JsonObject]:
    """Return the klantcontacten with the onderwerp and, when given, the inhoud."""
    found = openklant.list("klantcontacten", {"onderwerp": onderwerp})
    return [klantcontact for klantcontact in found if inhoud is None or klantcontact.get("inhoud") == inhoud]


def clean_up_klantcontacten(
    openklant: ApiClient, registry: ResourceRegistry, onderwerp: str, inhoud: str | None = None
) -> None:
    """Delete, at cleanup, the klantcontacten `klantcontacten_about` finds, with their trees."""
    registry.add(
        f"klantcontacten {onderwerp} {inhoud or ''}".rstrip(),
        lambda: [
            delete_klantcontact_tree(openklant, str(klantcontact["url"]))
            for klantcontact in klantcontacten_about(openklant, onderwerp, inhoud)
        ],
    )


def digitale_adressen_of(openklant: ApiClient, partij: str) -> list[JsonObject]:
    """Return the digitale adressen the partij at this URL provided."""
    return openklant.list("digitaleadressen", {"verstrektDoorPartij__uuid": partij.rsplit("/", 1)[-1]})


def delete_digitale_adressen(openklant: ApiClient, partij: str) -> None:
    """Delete the digitale adressen the partij at this URL provided."""
    for adres in digitale_adressen_of(openklant, partij):
        openklant.delete(str(adres["url"]))


def delete_partij(openklant: ApiClient, partij: str) -> None:
    """Delete a partij with its digitale adressen and identificatoren."""
    delete_digitale_adressen(openklant, partij)
    identificatoren = [
        openklant.get(str(ref["url"])) for ref in entries(openklant.get(partij).get("partijIdentificatoren"))
    ]
    # A sub-identificator (a vestigingsnummer under its kvk_nummer) protects its parent.
    for identificator in sorted(
        identificatoren, key=lambda identificator: identificator.get("subIdentificatorVan") is None
    ):
        openklant.delete(str(identificator["url"]))
    openklant.delete(partij)


def make_submission_contact(
    openklant: ApiClient,
    registry: ResourceRegistry,
    kenmerk: str,
    *adressen: str,
    codes: tuple[str, str, str] = FORMULIERINZENDING,
) -> None:
    """Create the e-mail addresses and telefoonnummers a form's submitter left, as Open Formulieren registers them.

    A klantcontact about the submission (onderwerpobject with its kenmerk) with a betrokkene and the
    addresses; ZAC finds them for the productaanvraag with that kenmerk. Cleanup deletes the whole tree,
    also the onderwerpobject ZAC adds for the zaak. With codes ZAC_ZAAK and a zaak's uuid as kenmerk, they are
    the zaak's own contactgegevens.
    """
    klantcontact = make_klantcontact(openklant, registry, onderwerp=kenmerk)
    betrokkene = make_betrokkene(openklant, registry, klantcontact, None)
    for adres in adressen:
        make_digitaal_adres(openklant, registry, None, adres, betrokkene)
    make_onderwerpobject(openklant, registry, klantcontact, kenmerk, codes)
    clean_up_klantcontacten(openklant, registry, kenmerk)
