"""Chain: a productaanvraag in Objecten becomes a zaak through Open Notificaties and ZAC.

Merged from MK and PI test_productaanvraag_flow.py. It uses the environment's own wiring:
the Productaanvraag-Dimpact objecttype, the objecten kanaal and ZAC's zaakafhandelparameters
for profile settings productaanvraag_type and productaanvraag_zaaktype. Betrokkenen and documents use the
BPMN test zaaktype: an estate's zaaktype can have the BRP and KvK koppelingen off, and the suite cannot add
documents of its informatieobjecttypen.
"""

from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from podiumd_tests import openformulieren as formulier
from podiumd_tests import zac_betrokkenen
from podiumd_tests import zac_productaanvraag as aanvraag
from podiumd_tests.basisregistraties import EREBOS
from podiumd_tests.basisregistraties import KIERKEGAARD
from podiumd_tests.basisregistraties import KVK_RECHTSVORMEN
from podiumd_tests.basisregistraties import KVK_TEST_VESTIGING
from podiumd_tests.bootstrap import names
from podiumd_tests.bootstrap.bpmn import bpmn_link
from podiumd_tests.bootstrap.bpmn import link_assignment
from podiumd_tests.bootstrap.bpmn import uuid_of
from podiumd_tests.defects import DefectSymptomError
from podiumd_tests.defects import symptom
from podiumd_tests.json_data import section
from podiumd_tests.json_data import strings
from podiumd_tests.responses import expect_status
from podiumd_tests.seed import openzaak as openzaak_seed
from podiumd_tests.seed.objecten import created_notificatie
from podiumd_tests.seed.objecten import expect_kvk_vestiging_refused
from podiumd_tests.seed.objecten import make_productaanvraag
from podiumd_tests.seed.openklant import klantcontacten_about
from podiumd_tests.seed.openklant import make_submission_contact
from podiumd_tests.seed.openklant import onderwerpobjecten_about
from podiumd_tests.seed.openzaak import ZAKEN
from podiumd_tests.seed.openzaak import make_document
from podiumd_tests.seed.openzaak import zaaktype_parts
from podiumd_tests.sources import regressietestscript
from podiumd_tests.wait import wait_until
from podiumd_tests.zac import E_FORMULIER
from podiumd_tests.zac import NOTIFICATION_TIMEOUT
from podiumd_tests.zac import PRODUCTAANVRAAG_FLOW
from podiumd_tests.zac import PRODUCTAANVRAAG_SOURCE
from podiumd_tests.zac import PRODUCTAANVRAAG_TIMEOUT
from podiumd_tests.zac import assignment
from podiumd_tests.zac import deliver_notificatie
from podiumd_tests.zac import read_zaak
from podiumd_tests.zac import zaak_historie
from podiumd_tests.zac_documents import inbox_documenten
from podiumd_tests.zac_search import wait_in_werkvoorraad

if TYPE_CHECKING:
    from collections.abc import Callable

    import requests

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.openzaak import ZaaktypeParts
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [
    pytest.mark.integration,
    pytest.mark.flow("productaanvraag"),
    pytest.mark.core,
    pytest.mark.requires("cluster", "objecten", "opennotificaties", "zac", "openzaak"),
]


@pytest.mark.tc("ZAC-065")
@pytest.mark.source(
    "MK test_productaanvraag_flow.py",
    "A form submission through the Objects API and Open Notificaties makes ZAC create a zaak, with no manual step.",
)
@pytest.mark.source(
    "PI test_productaanvraag_flow.py",
    "A productaanvraag object makes ZAC create a zaak through the environment's standard chart wiring.",
)
@pytest.mark.source(
    PRODUCTAANVRAAG_FLOW, "Steps 1.3 to 2.3: Objecten notifies ZAC through Open Notificaties; ZAC creates the zaak."
)
@pytest.mark.scenario("""
    Given ZAC handles productaanvragen of a zaaktype
    When a productaanvraag is added to Objecten
    Then ZAC starts a zaak in Open Zaak that names the productaanvraag's kenmerk
    And ZAC links the productaanvraag to that zaak
""")
def test_productaanvraag_becomes_a_zaak(
    objecten: ApiClient,
    openzaak_productaanvraag: ApiClient,
    registry: ResourceRegistry,
    productaanvraagtype: str,
    productaanvraag_objecttype: str,
) -> None:
    """ZAC starts a zaak for a new productaanvraag object, names its kenmerk in the toelichting and links the object."""
    kenmerk = registry.tagged("productaanvraag")
    created = make_productaanvraag(objecten, registry, productaanvraag_objecttype, productaanvraagtype, kenmerk)
    zaak = aanvraag.productaanvraag_zaak(openzaak_productaanvraag, registry, kenmerk)
    aanvraag.paired_zaak(openzaak_productaanvraag, zaak, created)


# Latitude first, as Open Formulieren's map component writes it; GeoJSON has longitude first.
PUNT = {"type": "Point", "coordinates": [52.36673, 4.89316]}
# A Form.io text area, shown in the submission's summary.
TOELICHTING = {"type": "textarea", "key": "toelichting", "label": "Toelichting", "showInSummary": True}
# A line and a polygon on the map, with the map interaction that draws them.
VORMEN = {
    "polyline": {"type": "LineString", "coordinates": [[52.36673, 4.89316], [52.37, 4.9]]},
    "polygon": {
        "type": "Polygon",
        "coordinates": [[[52.36673, 4.89316], [52.37, 4.9], [52.37, 4.89316], [52.36673, 4.89316]]],
    },
}


LIJN_EN_VLAK = (
    "[podiumd-chart-59] the Productaanvraag-Dimpact objecttype (podiumd chart 4.10.0 to 4.11.0) allows only a Point"
    " as zaakgegevens.geometry: Objecten refuses a line or polygon (400) and ZAC 5.13.0 takes only a Point;"
    " not yet reported upstream"
)


@pytest.mark.tc("FB-008", "OF-001", "OF-006", "OF-010", "OF-032", "OF-034", "OF-071", "ZAC-065")
@pytest.mark.requires("openformulieren")
@pytest.mark.source("draaiboek FB-008", "A new form can be set up that links to ZAC.")
@pytest.mark.source("ZAC features/3-open-formulieren.feature", "A submitted form becomes a zaak in ZAC's werkvoorraad.")
@pytest.mark.source(regressietestscript("Formulier"), "Een formulier (ingevuld door een burger) leidt tot een zaak ZAC")
@pytest.mark.source(
    regressietestscript("Formulier"),
    '"Toelichting" zaak moet dynamisch gevuld kunnen worden op basis van formuliergegevens',
)
@pytest.mark.source(
    regressietestscript("Formulier"), "Er kan een locatie van de aanvraag worden meegegeven in het formulier, punt"
)
@pytest.mark.source(regressietestscript("Formulier"), "Doorgegeven data worden in de ZAC overgenomen.")
@pytest.mark.scenario("""
    Given a new form in Open Formulieren that registers a productaanvraag in Objecten
    And takes the zaak's toelichting and location from the form
    When an inwoner submits the form with a toelichting and a point on the map
    Then ZAC starts a zaak for it in Open Zaak with that toelichting and point, in the zaaktype's first status
    And ZAC shows the filled-in values as zaakdata
    And the zaak is in ZAC's werkvoorraad
""")
def test_new_form_becomes_a_zac_zaak(
    podiumd_env: Environment,
    http: requests.Session,
    zac: requests.Session,
    objecten: ApiClient,
    openzaak: ApiClient,
    openzaak_productaanvraag: ApiClient,
    registry: ResourceRegistry,
    productaanvraagtype: str,
    productaanvraag_objecttype: str,
) -> None:
    """A new form registered as a productaanvraag makes ZAC start a zaak with its toelichting, point, zaakdata and status.

    The status is the zaaktype's first statustype.
    """
    zaakgegevens = formulier.json_of_variables(toelichting="toelichting", geometry="locatie")
    registration = formulier.productaanvraag_registration(
        podiumd_env, productaanvraag_objecttype, productaanvraagtype, zaakgegevens=zaakgegevens
    )
    slug = registry.tagged("zac-formulier")
    toelichting = f"{slug} toelichting"
    components = [formulier.OMSCHRIJVING, TOELICHTING, formulier.map_component("marker")]
    data: dict[str, object] = {"omschrijving": slug, "toelichting": toelichting, "locatie": PUNT}
    status = aanvraag.submit_form_aanvraag(podiumd_env, http, objecten, registry, registration, components, data)
    kenmerk = str(status["publicReference"])
    zaak = aanvraag.productaanvraag_zaak(openzaak_productaanvraag, registry, kenmerk)
    assert f"{kenmerk!r}. {toelichting}" in str(zaak["toelichting"])
    assert section(zaak, "zaakgeometrie") == aanvraag.zaakgeometrie(PUNT)
    shown = read_zaak(zac, podiumd_env.profile.urls["zac"], str(zaak["uuid"]))
    zaakdata = section(shown, "zaakdata")
    assert (zaakdata.get("omschrijving"), zaakdata.get("toelichting")) == (slug, toelichting)
    intake = zaaktype_parts(openzaak, openzaak.get(str(zaak["zaaktype"]))).statustypen[0]
    assert section(shown, "status").get("naam") == intake["omschrijving"]
    wait_in_werkvoorraad(zac, podiumd_env.profile.urls["zac"], zaak)


@pytest.mark.tc("OF-031", "OF-033")
@pytest.mark.xfail(strict=True, raises=DefectSymptomError, reason=LIJN_EN_VLAK)
@pytest.mark.requires("openformulieren")
@pytest.mark.source(
    regressietestscript("Formulier"), "Er kan een locatie van de aanvraag worden meegegeven in het formulier, lijn"
)
@pytest.mark.source(
    regressietestscript("Formulier"), "Er kan een locatie van de aanvraag worden meegegeven in het formulier, polygoon"
)
@pytest.mark.parametrize("interaction", list(VORMEN))
@pytest.mark.scenario("""
    Given a new form in Open Formulieren that registers a productaanvraag in Objecten
    And takes the zaak's location from a map on which the inwoner draws a line or a polygon
    When an inwoner submits the form with a line or a polygon
    Then the productaanvraag is registered in Objecten
    And ZAC starts a zaak in Open Zaak with that line or polygon as location
""")
def test_line_or_polygon_from_a_form_becomes_the_zaak_location(  # fixtures
    podiumd_env: Environment,
    http: requests.Session,
    objecten: ApiClient,
    openzaak_productaanvraag: ApiClient,
    registry: ResourceRegistry,
    productaanvraagtype: str,
    productaanvraag_objecttype: str,
    interaction: str,
) -> None:
    """A line or polygon drawn on the form's map reaches the zaak's zaakgeometrie through Objecten and ZAC."""
    registration = formulier.productaanvraag_registration(
        podiumd_env,
        productaanvraag_objecttype,
        productaanvraagtype,
        zaakgegevens=formulier.json_of_variables(geometry="locatie"),
    )
    data: dict[str, object] = {"omschrijving": registry.tagged(f"zac-{interaction}"), "locatie": VORMEN[interaction]}
    components = [formulier.OMSCHRIJVING, formulier.map_component(interaction)]
    status = aanvraag.submit_form_aanvraag(
        podiumd_env, http, objecten, registry, registration, components, data, registers=False
    )
    with symptom():
        formulier.wait_for_registration(podiumd_env, str(status["submission"]), timeout=PRODUCTAANVRAAG_TIMEOUT)
    zaak = aanvraag.productaanvraag_zaak(openzaak_productaanvraag, registry, str(status["publicReference"]))
    assert section(zaak, "zaakgeometrie") == aanvraag.zaakgeometrie(VORMEN[interaction])


# The length of a zaak's toelichting in the ZGW APIs; ZAC cuts a productaanvraag's to it.
TOELICHTING_MAX = 1000
# The historie's name of the system user ZAC handles productaanvragen as (LoggedInUserProvider.PRODUCTAANVRAAG_GEBRUIKER).
PRODUCTAANVRAAG_GEBRUIKER = "Productaanvraag"
# The KvK test company a productaanvraag names as betrokkene.
BEDRIJF = KVK_RECHTSVORMEN["bv"]


@pytest.mark.source(PRODUCTAANVRAAG_SOURCE, "ZAC adds the productaanvraag's betrokkenen as rollen of their roltype.")
@pytest.mark.source(
    PRODUCTAANVRAAG_FLOW, "Step 2.7: the BSN or KvK-nummer in the productaanvraag becomes a rol of the zaak."
)
@pytest.mark.scenario("""
    Given ZAC starts zaken of the BPMN test zaaktype, with BRP and KvK koppelingen, for a productaanvraagtype
    When a productaanvraag names two initiators, a person and a company as belanghebbende, and a behandelaar
    Then the zaak has the first initiator as its only initiator
    And the person and the company as belanghebbenden
    And no behandelaar from the productaanvraag
    And ZAC shows the initiator with the name and address from the BRP
    And the company as a rechtspersoon with its name from the KvK
""")
def test_betrokkenen_of_a_productaanvraag_become_rollen(
    zac: requests.Session,
    urls: dict[str, str],
    objecten: ApiClient,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    productaanvraag_objecttype: str,
    bpmn_productaanvraagtype: str,
) -> None:
    """ZAC adds the first initiator and a BSN and KvK belanghebbende; not a second initiator or a behandelaar."""
    kenmerk = registry.tagged("betrokkenen")
    genoemd = [
        {"inpBsn": EREBOS, "rolOmschrijvingGeneriek": "initiator"},
        {"inpBsn": KIERKEGAARD, "rolOmschrijvingGeneriek": "initiator"},
        {"inpBsn": KIERKEGAARD, "rolOmschrijvingGeneriek": "belanghebbende"},
        {"kvkNummer": BEDRIJF.kvk_nummer, "roltypeOmschrijving": "Belanghebbende"},
        {"inpBsn": EREBOS, "rolOmschrijvingGeneriek": "behandelaar"},
    ]
    make_productaanvraag(
        objecten, registry, productaanvraag_objecttype, bpmn_productaanvraagtype, kenmerk, betrokkenen=genoemd
    )
    zaak = aanvraag.handled_zaak(zac, urls["zac"], openzaak, registry, kenmerk)
    assert aanvraag.productaanvraag_rollen(openzaak, zaak) == {
        ("initiator", "natuurlijk_persoon", EREBOS),
        ("belanghebbende", "natuurlijk_persoon", KIERKEGAARD),
        ("belanghebbende", "niet_natuurlijk_persoon", BEDRIJF.kvk_nummer),
    }
    initiator = section(read_zaak(zac, urls["zac"], str(zaak["uuid"])), "initiatorIdentificatie")
    persoon = zac.get(f"{urls['zac']}/rest/klanten/person/{initiator['temporaryPersonId']}")
    shown = expect_status(persoon, HTTPStatus.OK).json()
    assert (shown["bsn"], shown["naam"]) == (EREBOS, "Erebos Bultenaar")
    assert shown.get("verblijfplaats")
    bedrijven = zac_betrokkenen.bedrijf_betrokkenen(zac, urls["zac"], zaak)
    shown_bedrijven = [(bedrijf.get("type"), zac_betrokkenen.bedrijf_naam(bedrijf)) for bedrijf in bedrijven]
    assert shown_bedrijven == [("RECHTSPERSOON", BEDRIJF.naam)]


@pytest.mark.source(PRODUCTAANVRAAG_SOURCE, "ZAC adds a company betrokkene at vestiging level as a rol.")
@pytest.mark.scenario("""
    Given ZAC starts zaken of the BPMN test zaaktype, with a KvK koppeling, for a productaanvraagtype
    When a productaanvraag names a company with its vestiging as belanghebbende
    Then the zaak has that vestiging as belanghebbende
""")
def test_company_betrokkene_at_vestiging_level_becomes_a_rol(  # fixtures
    request: pytest.FixtureRequest,
    zac: requests.Session,
    urls: dict[str, str],
    objecten: ApiClient,
    objecttypen: ApiClient,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    productaanvraag_objecttype: str,
    bpmn_productaanvraagtype: str,
) -> None:
    """Objecten stores a betrokkene with kvkNummer and vestigingsNummer; ZAC adds a rol with the vestigingsnummer."""
    kenmerk = registry.tagged("vestiging")
    betrokkene = {
        "kvkNummer": BEDRIJF.kvk_nummer,
        "vestigingsNummer": KVK_TEST_VESTIGING,
        "rolOmschrijvingGeneriek": "belanghebbende",
    }
    expect_kvk_vestiging_refused(request, objecttypen, productaanvraag_objecttype, [betrokkene])
    with symptom():
        make_productaanvraag(
            objecten, registry, productaanvraag_objecttype, bpmn_productaanvraagtype, kenmerk, betrokkenen=[betrokkene]
        )
    zaak = aanvraag.handled_zaak(zac, urls["zac"], openzaak, registry, kenmerk)
    rollen = openzaak.list(f"{ZAKEN}/rollen", {"zaak": str(zaak["url"])})
    vestigingen = [section(rol, "betrokkeneIdentificatie").get("vestigingsNummer") for rol in rollen]
    assert KVK_TEST_VESTIGING in vestigingen


@pytest.mark.tc("OF-010", "OF-018", "OF-034")
@pytest.mark.source(PRODUCTAANVRAAG_SOURCE, "ZAC takes the zaak's details, location and documents from the aanvraag.")
@pytest.mark.source(regressietestscript("Formulier"), "Doorgegeven data worden in de ZAC overgenomen.")
@pytest.mark.source(
    PRODUCTAANVRAAG_FLOW, "Steps 2.3 to 2.6: ZAC links the productaanvraag, its PDF and its bijlagen to the zaak."
)
@pytest.mark.scenario("""
    Given ZAC starts zaken of the BPMN test zaaktype for a productaanvraagtype
    When a productaanvraag with omschrijving, a long toelichting, location, its PDF and two bijlagen is added
    And one bijlage has an informatieobjecttype the zaaktype does not have
    Then ZAC starts a zaak with that omschrijving and location, and the toelichting after the kenmerk, cut at 1000
    And the zaak came in through E-formulier and has the zaaktype's groep and default behandelaar
    And it is registered and started today, with the fatale datum, streefdatum and vertrouwelijkheid of its zaaktype
    And the PDF, the other bijlage and the productaanvraag are each linked to the zaak once
    And the bijlage of the other informatieobjecttype stays in the Inbox documenten
    And the zaak's historie names the Productaanvraag system user for these steps
""")
def test_productaanvraag_zaak_takes_the_details_and_documents(
    zac: requests.Session,
    urls: dict[str, str],
    objecten: ApiClient,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    productaanvraag_objecttype: str,
    bpmn_productaanvraagtype: str,
    bpmn_zaaktype: JsonObject,
    parts: ZaaktypeParts,
) -> None:
    """The zaak has the aanvraag's omschrijving, toelichting, point and documents, kanaal E-formulier and the link's assignment.

    Its dates and vertrouwelijkheid follow the zaaktype.
    """
    kenmerk = registry.tagged("gegevens")
    informatieobjecttype = zaaktype_parts(openzaak, bpmn_zaaktype).informatieobjecttype
    pdf = make_document(openzaak, registry, informatieobjecttype, bestandsnaam="aanvraag.pdf")
    bijlage = make_document(openzaak, registry, informatieobjecttype, titel=registry.tagged("bijlage"))
    # The test zaaktype's informatieobjecttype, which the BPMN test zaaktype does not have.
    vreemd = make_document(openzaak, registry, parts.informatieobjecttype, titel=f"{kenmerk}-vreemd")
    toelichting = "toelichting van de aanvrager ".ljust(TOELICHTING_MAX, "x")
    zaakgegevens = {"omschrijving": kenmerk, "toelichting": toelichting, "geometry": PUNT}
    created = make_productaanvraag(
        objecten,
        registry,
        productaanvraag_objecttype,
        bpmn_productaanvraagtype,
        kenmerk,
        zaakgegevens=zaakgegevens,
        pdf=pdf["url"],
        bijlagen=[bijlage["url"], vreemd["url"]],
    )
    zaak = aanvraag.handled_zaak(zac, urls["zac"], openzaak, registry, kenmerk)
    assert (zaak["omschrijving"], zaak["communicatiekanaalNaam"]) == (kenmerk, E_FORMULIER)
    start, servicenorm = str(zaak["startdatum"]), bpmn_zaaktype.get("servicenorm")
    assert (zaak["registratiedatum"], start) == (openzaak_seed.today(), openzaak_seed.today())
    fatale_datum = openzaak_seed.after_period(start, str(bpmn_zaaktype["doorlooptijd"]))
    streefdatum = openzaak_seed.after_period(start, str(servicenorm)) if servicenorm else None
    assert (zaak["uiterlijkeEinddatumAfdoening"], zaak.get("einddatumGepland")) == (fatale_datum, streefdatum)
    assert zaak["vertrouwelijkheidaanduiding"] == bpmn_zaaktype["vertrouwelijkheidaanduiding"]
    assert len(str(zaak["toelichting"])) == TOELICHTING_MAX
    assert f"{kenmerk!r}. {toelichting[:100]}" in str(zaak["toelichting"])
    assert section(zaak, "zaakgeometrie") == aanvraag.zaakgeometrie(PUNT)
    link = bpmn_link(zac, urls["zac"], uuid_of(bpmn_zaaktype["url"]))
    assert link is not None
    assigned = assignment(read_zaak(zac, urls["zac"], str(zaak["uuid"])))
    assert assigned == link_assignment(link)
    documents = openzaak.list(f"{ZAKEN}/zaakinformatieobjecten", {"zaak": str(zaak["url"])})
    assert sorted(str(found["informatieobject"]) for found in documents) == sorted(
        [str(pdf["url"]), str(bijlage["url"])]
    )
    zaakobjecten = openzaak.list(f"{ZAKEN}/zaakobjecten", {"zaak": str(zaak["url"])})
    assert [found["object"] for found in zaakobjecten] == [created["url"]]
    wait_until(
        lambda: inbox_documenten(zac, urls["zac"], str(vreemd["titel"])),
        timeout=NOTIFICATION_TIMEOUT,
        description=f"{vreemd['titel']} in ZAC's Inbox documenten",
    )
    door = {regel.get("door") for regel in zaak_historie(zac, urls["zac"], zaak)}
    assert door == {PRODUCTAANVRAAG_GEBRUIKER}


@pytest.mark.tc("OF-014", "OF-017")
@pytest.mark.requires("openformulieren")
@pytest.mark.source(
    PRODUCTAANVRAAG_FLOW,
    "Steps 1.1, 1.2, 2.5 and 2.6: Open Formulieren stores the form's PDF and uploads in Open Zaak; ZAC links them.",
)
@pytest.mark.source(
    "ZAC src/e2e/bdd/@zaak/@cmmn/open-formulieren.feature",
    "A submitted form with a photo becomes a zaak with the PDF of the submission and the photo (journey L1).",
)
@pytest.mark.source(
    "PZW Productaanvraag flow: zaak aanmaken in ZAC vanuit Open Formulieren (Confluence 861995111)",
    "Step 3: the form's PDF and bijlagen get the organisation's RSIN as bronorganisatie.",
)
@pytest.mark.source(
    "PZW Productaanvraag flow: zaak aanmaken in ZAC vanuit Open Formulieren (Confluence 861995111)",
    "Step 5.2: the object has the productaanvraag type, bron.naam and the form's data in aanvraaggegevens.",
)
@pytest.mark.scenario("""
    Given a form that registers a productaanvraag for the BPMN test zaaktype, its PDF and uploads with the gemeente's RSIN
    When an inwoner submits the form with a bijlage and a photo
    Then the productaanvraag in Objecten names its productaanvraagtype, Open Formulieren as bron and the omschrijving
    And it names the PDF, the bijlage and the photo that Open Formulieren stored in Open Zaak
    And ZAC links the three documents to the zaak it starts
    And Open Zaak holds them with the gemeente's RSIN as bronorganisatie, the PDF and the photo with their formaat
""")
def test_form_pdf_and_bijlage_become_documents_of_the_zaak(  # fixtures
    podiumd_env: Environment,
    zac: requests.Session,
    urls: dict[str, str],
    objecten: ApiClient,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    productaanvraag_objecttype: str,
    bpmn_productaanvraagtype: str,
    bpmn_zaaktype: JsonObject,
    need_bootstrap: Callable[..., None],
) -> None:
    """The productaanvraag has type, bron, data, PDF and uploads; the zaak's three documents have the form's RSIN."""
    need_bootstrap("openzaak-of-autorisatie")
    catalogus = openzaak.get(str(bpmn_zaaktype["catalogus"]))
    base = urls["openformulieren"]
    slug = registry.tagged("formulier-documenten")
    registration = formulier.productaanvraag_registration(
        podiumd_env,
        productaanvraag_objecttype,
        bpmn_productaanvraagtype,
        documenttype=(str(catalogus["domein"]), str(catalogus["rsin"]), names.BPMN_IOT),
    )
    foto = {**formulier.BIJLAGE, "key": "foto", "label": "Foto"}
    formulier.make_form(podiumd_env, registry, slug, [formulier.OMSCHRIJVING, formulier.BIJLAGE, foto], registration)
    http = podiumd_env.session()
    submission, headers = formulier.start_submission(http, base, slug)
    formulier.forget_submission(podiumd_env, registry, str(submission["id"]))
    data: dict[str, object] = {"omschrijving": slug}
    for key, name, content, content_type in (
        ("bijlage", "bijlage.txt", b"bijlage", "text/plain"),
        ("foto", "foto.jpg", formulier.JPEG, "image/jpeg"),
    ):
        upload = formulier.upload_file(http, base, submission, headers, name, content, content_type)
        data[key] = [formulier.file_value(base, expect_status(upload, HTTPStatus.OK).json(), content_type)]
    status = formulier.complete_submission(
        podiumd_env, http, submission, headers, data, timeout=PRODUCTAANVRAAG_TIMEOUT
    )
    kenmerk = str(status["publicReference"])
    stored = aanvraag.registered_productaanvraag(objecten, registry, kenmerk)
    zaak = aanvraag.handled_zaak(zac, urls["zac"], openzaak, registry, kenmerk)
    pdf, bijlagen = str(stored.get("pdf")), strings(stored.get("bijlagen"))
    links = openzaak.list(f"{ZAKEN}/zaakinformatieobjecten", {"zaak": str(zaak["url"])})
    linked = {str(link["informatieobject"]): openzaak.get(str(link["informatieobject"])) for link in links}
    assert (sorted(linked), len(bijlagen)) == (sorted([pdf, *bijlagen]), 2)
    formaten = {str(document["bestandsnaam"]): document["formaat"] for document in linked.values()}
    assert (formaten.get("foto.jpg"), linked[pdf]["formaat"]) == ("image/jpeg", "application/pdf"), formaten
    assert "bijlage.txt" in formaten, formaten
    bronorganisaties = {str(document["bestandsnaam"]): document["bronorganisatie"] for document in linked.values()}
    assert set(bronorganisaties.values()) == {str(catalogus["rsin"])}, bronorganisaties
    assert (stored.get("type"), section(stored, "bron")) == (
        bpmn_productaanvraagtype,
        {"naam": "Open Formulieren", "kenmerk": kenmerk},
    )
    gegevens = section(stored, "aanvraaggegevens")  # per form step
    assert [section(gegevens, stap).get("omschrijving") for stap in gegevens] == [slug]


@pytest.mark.requires("openklant")
@pytest.mark.source(PRODUCTAANVRAAG_SOURCE, "ZAC links the contactgegevens left for this aanvraag to the zaak.")
@pytest.mark.source(
    PRODUCTAANVRAAG_FLOW, "Step 2.8: ZAC finds the form's klantcontact in Open Klant and links it to the new zaak."
)
@pytest.mark.scenario("""
    Given a form's submitter left an e-mail address and a telefoonnummer for this aanvraag only
    When the form's productaanvraag, without betrokkenen, makes ZAC start a zaak
    Then the zaak shows them as its zaakspecifieke contactgegevens and has no initiator
    And Open Klant links the submitter's klantcontact to the zaak
    And the zaak has the groep and behandelaar of the zaaktype's zaakafhandelparameters
""")
def test_aanvraagspecifieke_contactgegevens_are_on_the_zaak(
    zac: requests.Session,
    urls: dict[str, str],
    objecten: ApiClient,
    openzaak_productaanvraag: ApiClient,
    openklant: ApiClient,
    registry: ResourceRegistry,
    productaanvraagtype: str,
    productaanvraag_objecttype: str,
    zac_parameters: JsonObject,
) -> None:
    """ZAC shows the aanvraag's own e-mail address and telefoonnummer and links its klantcontact; no initiator."""
    kenmerk = registry.tagged("contact")
    adres, telefoon = f"{kenmerk}@example.invalid", "0612345678"
    make_submission_contact(openklant, registry, kenmerk, adres, telefoon)
    make_productaanvraag(objecten, registry, productaanvraag_objecttype, productaanvraagtype, kenmerk)
    uuid = str(aanvraag.productaanvraag_zaak(openzaak_productaanvraag, registry, kenmerk)["uuid"])
    zaak = aanvraag.zaak_with_contactgegevens(zac, urls["zac"], uuid)
    assert section(zaak, "zaakSpecificContactDetails") == {"emailAddress": adres, "telephoneNumber": telefoon}
    submitted = [klantcontact["uuid"] for klantcontact in klantcontacten_about(openklant, kenmerk)]
    assert [section(link, "klantcontact")["uuid"] for link in onderwerpobjecten_about(openklant, uuid)] == submitted
    assert zaak.get("initiatorIdentificatie") is None
    assert assignment(zaak) == (zac_parameters["defaultGroepId"], zac_parameters.get("defaultBehandelaarId"))


@pytest.mark.requires("openklant")
@pytest.mark.source(
    "upstream infonl/dimpact-zaakafhandelcomponent src/main/app/src/app/klanten/inject-contact-email.ts",
    "The mail dialogs of a zaak offer its zaakspecifiek e-mail address ahead of the initiator's.",
)
@pytest.mark.scenario("""
    Given a zaak from a productaanvraag whose submitter left an e-mail address for this aanvraag only
    When the behandelaar adds a person as initiator
    Then the zaak keeps the zaakspecifiek e-mail address, which its mails offer ahead of the initiator's
    When the behandelaar makes another person the initiator
    Then the zaak still keeps the zaakspecifiek e-mail address
""")
def test_zaakspecifiek_e_mail_address_stays_when_the_initiator_changes(
    zac: requests.Session,
    urls: dict[str, str],
    objecten: ApiClient,
    openzaak: ApiClient,
    openklant: ApiClient,
    registry: ResourceRegistry,
    productaanvraag_objecttype: str,
    bpmn_productaanvraagtype: str,
) -> None:
    """zaakSpecificContactDetails, which ZAC's mail dialogs prefer as ontvanger, survives a new initiator."""
    kenmerk = registry.tagged("zaakspecifiek")
    adres = f"{kenmerk}@example.invalid"
    make_submission_contact(openklant, registry, kenmerk, adres)
    make_productaanvraag(objecten, registry, productaanvraag_objecttype, bpmn_productaanvraagtype, kenmerk)
    zaak = aanvraag.handled_zaak(zac, urls["zac"], openzaak, registry, kenmerk)
    uuid = str(zaak["uuid"])
    aanvraag.zaak_with_contactgegevens(zac, urls["zac"], uuid)
    # ZAC needs a toelichting to replace an initiator.
    for bsn, toelichting in ((EREBOS, None), (KIERKEGAARD, "podiumd-tests andere initiator")):
        zac_betrokkenen.make_person_initiator(zac, urls["zac"], zaak, bsn, toelichting)
        shown = read_zaak(zac, urls["zac"], uuid)
        assert section(shown, "initiatorIdentificatie").get("bsn") == bsn
        assert section(shown, "zaakSpecificContactDetails").get("emailAddress") == adres


@pytest.mark.source(PRODUCTAANVRAAG_SOURCE, "ZAC handles a productaanvraag once, also when notified of it again.")
@pytest.mark.source(
    PRODUCTAANVRAAG_FLOW, "Handling redelivered notifications: of notifications at the same time one wins the claim."
)
@pytest.mark.scenario("""
    Given ZAC starts zaken of the BPMN test zaaktype for a productaanvraagtype
    When a productaanvraag is added and ZAC is notified of it three more times at once
    Then ZAC accepts one notification and accepts or defers the others
    And ZAC starts one zaak for it
    And a later notification of it starts no second zaak
""")
def test_repeated_notifications_start_one_zaak(
    podiumd_env: Environment,
    zac: requests.Session,
    urls: dict[str, str],
    objecten: ApiClient,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    productaanvraag_objecttype: str,
    bpmn_productaanvraagtype: str,
) -> None:
    """Notifications of one productaanvraag that reach ZAC at the same time start one zaak."""
    kenmerk = registry.tagged("eenmaal")
    created = make_productaanvraag(objecten, registry, productaanvraag_objecttype, bpmn_productaanvraagtype, kenmerk)
    notificatie = created_notificatie(created)
    statuses = deliver_notificatie(podiumd_env, notificatie, 3)
    # From ZAC 5.14.0 a delivery while another of the same is in progress gets 503, so Open Notificaties retries it.
    assert HTTPStatus.NO_CONTENT in statuses, statuses
    assert set(statuses) <= {HTTPStatus.NO_CONTENT, HTTPStatus.SERVICE_UNAVAILABLE}, statuses
    aanvraag.handled_zaak(zac, urls["zac"], openzaak, registry, kenmerk)
    assert deliver_notificatie(podiumd_env, notificatie, 1) == [HTTPStatus.NO_CONTENT]
    assert len(aanvraag.productaanvraag_zaken(openzaak, kenmerk)) == 1
