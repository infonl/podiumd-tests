"""Throwaway catalogus types that tests publish, in the test catalogus or ZAC's own, and their removal.

The Catalogi API refuses to delete a published type, so cleanup and sweep delete them with snippet
openzaak_catalogi_types.
"""

from __future__ import annotations

import secrets

from dataclasses import dataclass
from http import HTTPStatus
from typing import TYPE_CHECKING

import requests

from podiumd_tests.bootstrap.names import TEST_CATALOGUS_DOMEIN
from podiumd_tests.bootstrap.names import TEST_CATALOGUS_RSIN
from podiumd_tests.json_data import entries
from podiumd_tests.responses import expect_status
from podiumd_tests.seed.openzaak import CATALOGI
from podiumd_tests.seed.openzaak import make_concept_zaaktype
from podiumd_tests.seed.openzaak import today
from podiumd_tests.seed.tagged_types import TaggedTypes
from podiumd_tests.workloads import component_versions

if TYPE_CHECKING:
    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.registry import ResourceRegistry

CATALOGUS = {"domein": TEST_CATALOGUS_DOMEIN, "rsin": TEST_CATALOGUS_RSIN}
# Profile setting that allows tests to publish run-tagged zaaktypen in ZAC's own catalogus, which the environment owns.
ZAC_CATALOGUS_WRITES = "zac_catalogus_writes"
# From this ZAC version ZAC starts a zaak only of a zaaktype in its own catalogus (CATALOGUS_DOMEIN; ZAC #8201).
ZAC_OWN_CATALOGUS_ONLY = (5, 14, 0)


def zac_catalogus_domein(env: Environment) -> str:
    """Return the domein of ZAC's own catalogus, whose zaaktypen ZAC lists, checks and signals."""
    return env.variable("zac", "CATALOGUS_DOMEIN")


def written_catalogi(env: Environment) -> list[dict[str, str]]:
    """Return the catalogi tests publish types in: the test catalogus, and ZAC's where the profile allows it."""
    if not env.profile.is_allowed(ZAC_CATALOGUS_WRITES):
        return [CATALOGUS]
    return [CATALOGUS, {"domein": zac_catalogus_domein(env)}]


def zaak_creation_catalogus(env: Environment) -> dict[str, object]:
    """Return the catalogus of the BPMN test zaaktype: ZAC's own where the profile allows writes, else the test one."""
    if env.profile.is_allowed(ZAC_CATALOGUS_WRITES):
        return {"domein": zac_catalogus_domein(env), "rsin": None}
    return dict(CATALOGUS)


def zaak_creation_refusal(env: Environment) -> str | None:
    """Return why ZAC cannot start zaken of the test zaaktypen here; None when it can.

    From ZAC_OWN_CATALOGUS_ONLY that needs them in ZAC's own catalogus, which only profile setting
    ZAC_CATALOGUS_WRITES allows.
    """
    zac = component_versions(env, ["zac"]).get("zac", ())
    if zac < ZAC_OWN_CATALOGUS_ONLY or env.profile.is_allowed(ZAC_CATALOGUS_WRITES):
        return None
    return (
        f"ZAC {'.'.join(map(str, zac))} starts zaken only of zaaktypen in its own catalogus; profile setting"
        f" {ZAC_CATALOGUS_WRITES} is off, so the test zaaktypen are in the test catalogus"
    )


CATALOGUS_TYPES = TaggedTypes(
    "catalogus type", "openzaak", "openzaak_catalogi_types", lambda env: {"catalogi": written_catalogi(env)}
)


def forget_catalogus_type(
    env: Environment, registry: ResourceRegistry, name: str, catalogus: JsonObject | None = None
) -> None:
    """Delete, at cleanup, the zaaktype (by identificatie) or besluittype or informatieobjecttype (by omschrijving).

    catalogus: the Open Zaak catalogus it is in; by default the test catalogus.
    """
    where = {field: str(catalogus[field]) for field in ("domein", "rsin")} if catalogus else CATALOGUS
    CATALOGUS_TYPES.forget(env, registry, name, {"catalogi": [where]})


def publish(openzaak: ApiClient, catalogus_type: JsonObject) -> JsonObject:
    """Publish a concept zaaktype, besluittype or informatieobjecttype; the published type."""
    openzaak.request("POST", f"{catalogus_type['url']}/publish", HTTPStatus.OK, json={})
    return openzaak.get(str(catalogus_type["url"]))


@dataclass(frozen=True)
class ZaaktypeTypes:  # pylint: disable=too-many-instance-attributes  # one field per part of a zaaktype
    """Statustypen (the last is the eindstatus), (omschrijving, omschrijvingGeneriek) roltypen and text eigenschappen.

    informeren: the initiator is to be informed of each status. informatieobjecttypen: URLs of published ones.

    afleidingswijzen: a resultaattype per brondatum afleidingswijze, named after it; eigenschap takes the first
    eigenschap as datumkenmerk, termijn the procestermijn ARCHIEF_PROCESTERMIJN, the object ones OBJECT_DATUM.
    besluittypen: URLs of concept ones, linked: Open Zaak links a concept zaaktype only to concept besluittypen;
    publish them before the zaaktype.
    archiefactietermijn: False gives resultaattype Afgehandeld none. The defaults are what publishing needs.
    """

    statustypen: tuple[str, ...] = ("Ontvangen", "Afgehandeld")
    roltypen: tuple[tuple[str, str], ...] = (("Initiator", "initiator"),)
    eigenschappen: tuple[str, ...] = ()
    afleidingswijzen: tuple[str, ...] = ()
    besluittypen: tuple[str, ...] = ()
    archiefactietermijn: bool = True
    informeren: bool = False
    informatieobjecttypen: tuple[str, ...] = ()


# The procestermijn of a resultaattype with afleidingswijze termijn.
ARCHIEF_PROCESTERMIJN = "P1Y"


PUBLISHABLE = ZaaktypeTypes()


def make_publishable_zaaktype(
    env: Environment,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    template: JsonObject,
    types: ZaaktypeTypes = PUBLISHABLE,
    /,
    **fields: object,
) -> JsonObject:
    """Create a concept zaaktype with what publishing needs, copied from a published template zaaktype.

    The types and a resultaattype "Afgehandeld" of the template's selectielijst; children are not registered: they go
    with the zaaktype, and the API refuses to delete those of a published one. Field catalogus (a URL) creates it in
    another catalogus than the template's, the test catalogus.
    """
    resultaattype = template_resultaattype(openzaak, template)
    catalogus = str(fields.pop("catalogus", template["catalogus"]))
    zaaktype = make_concept_zaaktype(
        openzaak,
        registry,
        catalogus,
        **{
            "selectielijstProcestype": template["selectielijstProcestype"],
            "besluittypen": list(types.besluittypen),
            **fields,
        },
    )
    where = None if catalogus == template["catalogus"] else openzaak.get(catalogus)
    forget_catalogus_type(env, registry, str(zaaktype["identificatie"]), where)
    url = zaaktype["url"]
    for volgnummer, omschrijving in enumerate(types.statustypen, start=1):
        statustype = {"zaaktype": url, "omschrijving": omschrijving, "volgnummer": volgnummer}
        openzaak.post(f"{CATALOGI}/statustypen", {**statustype, "informeren": types.informeren})
    for volgnummer, iot in enumerate(types.informatieobjecttypen, start=1):
        ziot = {"zaaktype": url, "informatieobjecttype": iot, "volgnummer": volgnummer, "richting": "inkomend"}
        openzaak.post(f"{CATALOGI}/zaaktype-informatieobjecttypen", ziot)
    for omschrijving, generiek in types.roltypen:
        openzaak.post(
            f"{CATALOGI}/roltypen", {"zaaktype": url, "omschrijving": omschrijving, "omschrijvingGeneriek": generiek}
        )
    for naam in types.eigenschappen:
        openzaak.post(f"{CATALOGI}/eigenschappen", eigenschap_body(str(url), naam))
    archief = {key: resultaattype[key] for key in ("archiefnominatie", "archiefactietermijn")}
    if not types.archiefactietermijn:
        archief["archiefactietermijn"] = None
    openzaak.post(f"{CATALOGI}/resultaattypen", resultaattype_body(str(url), resultaattype, **archief))
    if types.afleidingswijzen:
        klasse = {**resultaattype, "selectielijstklasse": selectielijstklasse(str(template["selectielijstProcestype"]))}
        for afleidingswijze in types.afleidingswijzen:
            body = resultaattype_body(
                str(url),
                klasse,
                omschrijving=afleidingswijze,
                brondatumArchiefprocedure=_procedure(afleidingswijze, types),
                **archief,
            )
            openzaak.post(f"{CATALOGI}/resultaattypen", body)
    return openzaak.get(str(url))


def make_published_zaaktype(
    env: Environment,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    template: JsonObject,
    types: ZaaktypeTypes = PUBLISHABLE,
    /,
    **fields: object,
) -> JsonObject:
    """Create and publish a zaaktype as make_publishable_zaaktype makes it; the published zaaktype."""
    return publish(openzaak, make_publishable_zaaktype(env, openzaak, registry, template, types, **fields))


def eigenschap_body(zaaktype: str, naam: str) -> dict[str, object]:
    """Build a text eigenschap of a zaaktype."""
    specificatie: dict[str, object] = {
        "formaat": "tekst",
        "lengte": "20",
        "kardinaliteit": "1",
        "waardenverzameling": [],
    }
    return {"zaaktype": zaaktype, "naam": naam, "definitie": naam, "specificatie": specificatie}


# What Open Zaak requires of an afleidingswijze that reads a date from an object.
OBJECT_DATUM = {
    "ander_datumkenmerk": {"datumkenmerk": "ptest-datum", "objecttype": "overige", "registratie": "ptest"},
    "zaakobject": {"datumkenmerk": "ptest-datum", "objecttype": "overige"},
}


def _procedure(afleidingswijze: str, types: ZaaktypeTypes) -> dict[str, object]:
    """Return the brondatumArchiefprocedure of the afleidingswijze, as ZaaktypeTypes describes it."""
    return {
        "afleidingswijze": afleidingswijze,
        "datumkenmerk": types.eigenschappen[0] if afleidingswijze == "eigenschap" else "",
        "procestermijn": ARCHIEF_PROCESTERMIJN if afleidingswijze == "termijn" else None,
        **OBJECT_DATUM.get(afleidingswijze, {}),
    }


def selectielijstklasse(procestype: str) -> str:
    """Return the first Selectielijst resultaat of the procestype without procestermijn.

    Open Zaak allows every brondatum afleidingswijze but afgehandeld only for such a klasse.
    """
    response = requests.get(
        f"{procestype.partition('/procestypen/')[0]}/resultaten", params={"procesType": procestype}, timeout=30
    )
    found = entries(expect_status(response, HTTPStatus.OK).json().get("results"))
    return next(str(item["url"]) for item in found if not item.get("procestermijn"))


def template_resultaattype(openzaak: ApiClient, template: JsonObject) -> JsonObject:
    """Return the first resultaattype of a published zaaktype, whose Selectielijst URLs are valid."""
    return openzaak.list(f"{CATALOGI}/resultaattypen", {"zaaktype": str(template["url"])})[0]


def resultaattype_body(zaaktype: str, selectielijst: JsonObject, **fields: object) -> dict[str, object]:
    """Build a resultaattype "Afgehandeld" with the selectielijstklasse and resultaattypeomschrijving of another."""
    return {
        "zaaktype": zaaktype,
        "omschrijving": "Afgehandeld",
        "resultaattypeomschrijving": selectielijst["resultaattypeomschrijving"],
        "selectielijstklasse": selectielijst["selectielijstklasse"],
        "brondatumArchiefprocedure": {"afleidingswijze": "afgehandeld", "procestermijn": None},
        **fields,
    }


def make_concept_iot(env: Environment, openzaak: ApiClient, registry: ResourceRegistry, catalogus: str) -> JsonObject:
    """Create a run-tagged concept informatieobjecttype in a catalogus."""
    omschrijving = registry.tagged(f"iot-{secrets.token_hex(3)}")
    forget_catalogus_type(env, registry, omschrijving, openzaak.get(catalogus))
    body = {
        "catalogus": catalogus,
        "omschrijving": omschrijving,
        "vertrouwelijkheidaanduiding": "openbaar",
        "beginGeldigheid": today(),
        "informatieobjectcategorie": "podiumd-tests",
    }
    return openzaak.post(f"{CATALOGI}/informatieobjecttypen", body)


def make_concept_besluittype(
    env: Environment, openzaak: ApiClient, registry: ResourceRegistry, catalogus: str, **fields: object
) -> JsonObject:
    """Create a run-tagged concept besluittype in a catalogus."""
    omschrijving = registry.tagged(f"besluittype-{secrets.token_hex(3)}")
    forget_catalogus_type(env, registry, omschrijving, openzaak.get(catalogus))
    body: dict[str, object] = {
        "catalogus": catalogus,
        "omschrijving": omschrijving,
        "zaaktypen": [],
        "informatieobjecttypen": [],
        "publicatieIndicatie": False,
        "beginGeldigheid": today(),
        **fields,
    }
    return openzaak.post(f"{CATALOGI}/besluittypen", body)
