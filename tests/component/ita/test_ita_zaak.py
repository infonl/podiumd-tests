"""ITA as the klantcontactmedewerker: a zaak linked to a contactverzoek (Zaak koppelen) and ITA's logboek of it."""

from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from podiumd_tests.bootstrap.steps import ITA_GROEP
from podiumd_tests.defects import symptom
from podiumd_tests.ita import add_notitie
from podiumd_tests.ita import answer_body
from podiumd_tests.ita import assign_to_me
from podiumd_tests.ita import close_with_klantcontact
from podiumd_tests.ita import forward
from podiumd_tests.ita import koppel_zaak
from podiumd_tests.ita import logboek
from podiumd_tests.ita import make_contactverzoek
from podiumd_tests.ita import make_eenheid
from podiumd_tests.json_data import entries
from podiumd_tests.json_data import section
from podiumd_tests.kcc import add_klantcontact
from podiumd_tests.kcc import expect_ita_group_access_bug
from podiumd_tests.kcc import ita_detail_text
from podiumd_tests.responses import expect_status
from podiumd_tests.seed.openklant import ZAAK
from podiumd_tests.seed.openklant import klantcontact_body
from podiumd_tests.seed.openklant import make_actor
from podiumd_tests.seed.openklant import make_onderwerpobject
from podiumd_tests.seed.openzaak import make_zaak
from podiumd_tests.sources import regressietestscript
from podiumd_tests.workloads import expect_defect

if TYPE_CHECKING:
    from collections.abc import Callable

    import requests

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.openzaak import ZaaktypeParts
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [pytest.mark.component, pytest.mark.ui, pytest.mark.requires("ita", "openklant", "openzaak", "keycloak")]

# ITA's refusal to link a zaak to a klantcontact that is about two or more zaken already.
MEERDERE_ZAKEN = "er al meerdere zaken gekoppeld zijn"
ITA_E2E = "upstream interne-taak-afhandeling/ITA InterneTaakAfhandeling.EndToEndTest/Contactverzoek"


@pytest.fixture(name="groep_taak")
def fixture_groep_taak(
    openklant: ApiClient,
    objecten: ApiClient,
    registry: ResourceRegistry,
    logboek_type: str,
    need_bootstrap: Callable[..., None],
    request: pytest.FixtureRequest,
    podiumd_env: Environment,
) -> JsonObject:
    """Return an internetaak assigned to the KCC user's groep, whose detail the user may open."""
    expect_ita_group_access_bug(request, podiumd_env)
    need_bootstrap("objecten-medewerker-kcc")
    groep = make_actor(openklant, registry, "organisatorische_eenheid", ITA_GROEP, "grp")
    return make_contactverzoek(openklant, objecten, registry, logboek_type, [groep])


def _zaken_of(openklant: ApiClient, taak: JsonObject) -> list[str]:
    """The zaak uuids the internetaak's klantcontact is about, from its onderwerpobjecten in Open Klant."""
    klantcontact = openklant.get(
        str(section(taak, "aanleidinggevendKlantcontact")["url"]), {"expand": "gingOverOnderwerpobjecten"}
    )
    identificatoren = [
        section(o, "onderwerpobjectidentificator")
        for o in entries(section(klantcontact, "_expand").get("gingOverOnderwerpobjecten"))
    ]
    codes = list(ZAAK)
    return [
        str(i.get("objectId"))
        for i in identificatoren
        if [i.get("codeObjecttype"), i.get("codeRegister"), i.get("codeSoortObjectId")] == codes
    ]


@pytest.mark.provokes_errors("ita")
@pytest.mark.source(
    f"{ITA_E2E}/ContactverzoekScenarios.cs",
    "A zaak is linked to a contactverzoek by its zaaknummer; an unknown one is refused; a second zaak replaces the first.",
)
@pytest.mark.source(
    "upstream interne-taak-afhandeling/ITA docs/decision-record/index.rst",
    "Koppelen van zaken: ITA links one zaak, replaces it, and refuses a link when two or more zaken are linked.",
)
@pytest.mark.scenario("""
    Given the KCC medewerker is logged in to ITA
    And a contactverzoek and two zaken
    When the medewerker links the first zaak by its zaaknummer
    Then the contactverzoek's klantcontact is about that zaak, and its detail shows the zaaknummer
    When the medewerker links the second zaak
    Then the second zaak replaces the first
    And an unknown zaaknummer is refused and changes nothing
    When another application links the first zaak to the klantcontact as well
    Then ITA refuses a new link because several zaken are linked, and changes nothing
""")
def test_zaak_is_linked_and_replaced_by_zaaknummer(  # fixtures
    ita: requests.Session,
    urls: dict[str, str],
    openklant: ApiClient,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    parts: ZaaktypeParts,
    groep_taak: JsonObject,
) -> None:
    """koppel-zaak creates the zgw-Zaak onderwerpobject, then updates it; 404 for an unknown zaak, 409 with two."""
    taak = groep_taak
    eerste, tweede = (make_zaak(openzaak, registry, parts.zaaktype) for _ in range(2))
    expect_status(koppel_zaak(ita, urls["ita"], taak, str(eerste["identificatie"])), HTTPStatus.OK)
    assert _zaken_of(openklant, taak) == [eerste["uuid"]]
    assert str(eerste["identificatie"]) in ita_detail_text(ita, urls["ita"], taak)
    expect_status(koppel_zaak(ita, urls["ita"], taak, str(tweede["identificatie"])), HTTPStatus.OK)
    assert _zaken_of(openklant, taak) == [tweede["uuid"]]
    unknown = koppel_zaak(ita, urls["ita"], taak, registry.tagged("zaak-bestaat-niet"))
    expect_status(unknown, HTTPStatus.NOT_FOUND)
    assert _zaken_of(openklant, taak) == [tweede["uuid"]]
    make_onderwerpobject(openklant, registry, section(taak, "aanleidinggevendKlantcontact"), str(eerste["uuid"]))
    meerdere = koppel_zaak(ita, urls["ita"], taak, str(tweede["identificatie"]))
    assert MEERDERE_ZAKEN in expect_status(meerdere, HTTPStatus.CONFLICT).text
    assert sorted(_zaken_of(openklant, taak)) == sorted([str(eerste["uuid"]), str(tweede["uuid"])])


@pytest.mark.tc("ITA-009", "ITA-011", "ITA-013", "ITA-017", "ITA-018", "ITA-019", "ITA-020", "ITA-021", "ITA-037")
@pytest.mark.source(
    f"{ITA_E2E}/ContactverzoekScenarios.cs",
    "The logboek shows assigning, linking a zaak, replacing it, a contactmoment and closing.",
)
# ITA mails every forward: to the afdeling's mailbox, or it refuses one without.
@pytest.mark.requires("mailpit")
@pytest.mark.source(regressietestscript("ITA"), "A new contactverzoek has an empty logboek.")
@pytest.mark.source(
    regressietestscript("ITA"), "A contactmoment without closing the contactverzoek adds a logboek entry."
)
@pytest.mark.source(regressietestscript("ITA"), "Forwarding the contactverzoek to an afdeling adds a logboek entry.")
@pytest.mark.source(regressietestscript("ITA"), "An extra interne toelichting adds a logboek entry.")
@pytest.mark.scenario("""
    Given the KCC medewerker is logged in to ITA
    And a new contactverzoek, whose logboek is empty, and two zaken
    When the medewerker assigns it to themselves, links a zaak and replaces it
    And registers a contactmoment without closing, adds an interne toelichting and forwards it to an afdeling
    And assigns it back to themselves and closes it with a contactmoment
    Then ITA's logboek of the contactverzoek lists each of those actions, newest first
    And it names both zaaknummers, the afdeling, the toelichting, and each contactmoment's result, kanaal and informatie
""")
def test_logboek_lists_each_action(  # fixtures
    ita: requests.Session,
    urls: dict[str, str],
    podiumd_env: Environment,
    openklant: ApiClient,
    objecten: ApiClient,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    parts: ZaaktypeParts,
    internetaak: JsonObject,
) -> None:
    """/logboek: empty at first, then one entry per action ITA offers on a contactverzoek, newest first."""
    ita_url = urls["ita"]
    assert logboek(ita, ita_url, internetaak) == []
    assign_to_me(ita, ita_url, internetaak)
    zaaknummers: list[str] = []
    for _ in range(2):
        zaaknummers.append(str(make_zaak(openzaak, registry, parts.zaaktype)["identificatie"]))
        expect_status(koppel_zaak(ita, ita_url, internetaak, zaaknummers[-1]), HTTPStatus.OK)
    contactmomenten = [
        klantcontact_body(registry, inhoud=registry.tagged(informatie), indicatieContactGelukt=gelukt)
        for informatie, gelukt in (("geen-gehoor", False), ("informatie", True))
    ]
    add_klantcontact(ita, ita_url, answer_body(internetaak, contactmomenten[0]))
    toelichting = registry.tagged("toelichting")
    add_notitie(ita, ita_url, internetaak, toelichting)
    afdeling = make_eenheid(podiumd_env, objecten, openklant, registry, "Afdeling", with_mailbox=True)
    expect_status(forward(ita, ita_url, internetaak, afdeling=afdeling), HTTPStatus.OK)
    assign_to_me(ita, ita_url, internetaak)
    close_with_klantcontact(ita, ita_url, answer_body(internetaak, contactmomenten[1]))
    activiteiten = logboek(ita, ita_url, internetaak)
    types = [str(activiteit.get("type")) for activiteit in activiteiten]
    assert types == [
        "verwerkt",
        "klantcontact",
        "toegewezen",
        "doorsturen",
        "interne-notitie",
        "klantcontact",
        "zaakkoppeling-gewijzigd",
        "zaak-gekoppeld",
        "toegewezen",
    ], activiteiten
    gewijzigd, gekoppeld = (str(activiteit.get("tekst")) for activiteit in activiteiten[6:8])
    assert (zaaknummers[1] in gewijzigd, zaaknummers[0] in gekoppeld) == (True, True), (gewijzigd, gekoppeld)
    assert afdeling in str(activiteiten[3]), activiteiten[3]
    assert toelichting in str(activiteiten[4]), activiteiten[4]
    contacten = [[activiteit.get(key) for key in ("titel", "kanaal", "tekst")] for activiteit in activiteiten[1::4]]
    assert contacten == [
        ["Contact gelukt", contactmomenten[1]["kanaal"], contactmomenten[1]["inhoud"]],
        ["Contact niet gelukt", contactmomenten[0]["kanaal"], contactmomenten[0]["inhoud"]],
    ]


# ITA 3.5.0 requires a login for koppel-zaak (ITA#635).
KOPPEL_ZAAK_NEEDS_LOGIN = (3, 5, 0)


@pytest.fixture(name="anonymous_koppel_before_3_5_0")
def fixture_anonymous_koppel_before_3_5_0(request: pytest.FixtureRequest, podiumd_env: Environment) -> None:
    """Expect ITA before 3.5.0 to link a zaak without a login."""
    expect_defect(
        request,
        podiumd_env,
        "ita",
        lambda version: version < KOPPEL_ZAAK_NEEDS_LOGIN,
        reason="[ita-3] ITA before 3.5.0 marks koppel-zaak [AllowAnonymous]: without a login it links the zaak and "
        "returns the zaak and the klantcontact; ITA#635, fixed in 3.5.0",
    )


@pytest.mark.provokes_errors("ita")
@pytest.mark.usefixtures("anonymous_koppel_before_3_5_0")
@pytest.mark.source("podiumd-tests", "ITA's API refuses every call without a login, as its fallback policy intends.")
@pytest.mark.scenario("""
    Given a contactverzoek and a zaak
    When someone without a login links the zaak to the contactverzoek through ITA's API
    Then ITA refuses it
    And the contactverzoek is about no zaak
""")
def test_koppel_zaak_needs_a_login(  # fixtures
    podiumd_env: Environment,
    urls: dict[str, str],
    openklant: ApiClient,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    parts: ZaaktypeParts,
    internetaak: JsonObject,
) -> None:
    """koppel-zaak without a session cookie answers 401 and links nothing."""
    zaak = make_zaak(openzaak, registry, parts.zaaktype)
    anonymous = koppel_zaak(podiumd_env.session(), urls["ita"], internetaak, str(zaak["identificatie"]))
    with symptom():
        assert _zaken_of(openklant, internetaak) == [], f"ITA linked the zaak without a login ({anonymous.status_code})"
        expect_status(anonymous, HTTPStatus.UNAUTHORIZED)
