"""ITA as the klantcontactmedewerker: lists and answering an internetaak with a klantcontact.

Ported from TA regression 77 and interaction 180 (with a numeric nummer and the
current add-klantcontact body; the TA versions failed on both). Claiming and answering write
ITA's logboek to Objecten, which needs an edge that buffers request bodies, as nginx does;
KISS reads that logboek with its own Objecten token.
"""

from __future__ import annotations

import math

from datetime import UTC
from datetime import datetime
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from podiumd_tests.bootstrap.steps import ITA_BEHEERDER
from podiumd_tests.bootstrap.steps import ITA_GROEP
from podiumd_tests.clients.platform import objecten_client
from podiumd_tests.ita import add_notitie
from podiumd_tests.ita import answer_body
from podiumd_tests.ita import assign_to_me
from podiumd_tests.ita import logboek
from podiumd_tests.ita import make_contactverzoek
from podiumd_tests.json_data import section
from podiumd_tests.kcc import add_klantcontact
from podiumd_tests.kcc import expect_ita_group_access_bug
from podiumd_tests.kcc import ita_afhandeltermijn_hours
from podiumd_tests.kcc import ita_bijna_verlopen_hours
from podiumd_tests.kcc import weekday_hours_before
from podiumd_tests.responses import expect_status
from podiumd_tests.responses import get_entries
from podiumd_tests.results import TAG_PREFIX
from podiumd_tests.seed.objecten import clean_up_logboek
from podiumd_tests.seed.openklant import clean_up_klantcontacten
from podiumd_tests.seed.openklant import close_internetaak
from podiumd_tests.seed.openklant import klantcontact_body
from podiumd_tests.seed.openklant import klantcontacten_about
from podiumd_tests.seed.openklant import make_actor
from podiumd_tests.seed.openklant import make_internetaak
from podiumd_tests.seed.openklant import make_klantcontact
from podiumd_tests.seed.openklant import onderwerpobjecten_about
from podiumd_tests.wait import wait_until
from podiumd_tests.workloads import is_older_than

if TYPE_CHECKING:
    from collections.abc import Callable

    import requests

    from podiumd_tests.bootstrap.keycloak import KeycloakUser
    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [pytest.mark.component, pytest.mark.ui, pytest.mark.requires("ita", "openklant", "keycloak")]

ITA_E2E = "upstream interne-taak-afhandeling/ITA InterneTaakAfhandeling.EndToEndTest"
# ITA sends its mail in the request; Mailpit lists it within seconds.
MAIL_TIMEOUT = 60
# A klantcontact nummer Open Klant never hands out (its numbers come from random_nummer).
UNKNOWN_NUMMER = "0000000000"
# ITA 3.5.0 checks the medewerker's afdelingen and groepen on every call on a contactverzoek (ITA#638).
GUARDS_EVERY_CALL = (3, 5, 0)
# errorCode of ITA's 403 problem details.
GEEN_TOEGANG = "CONTACTVERZOEK_GEEN_TOEGANG"
# What a refused call must leave as it was.
UNCHANGED = ("status", "toegewezenAanActoren")


@pytest.mark.source(
    "TA regression/77-ita-afdelingen-groepen.spec.ts",
    "Checks ITA's afdelingen and groepen answer, and catches a seed that fills only one of them.",
)
@pytest.mark.scenario("""
    Given the KCC medewerker is logged in to ITA
    When the medewerker lists ITA's afdelingen and groepen
    Then both lists answer
    And both are empty or both are filled
""")
def test_afdelingen_and_groepen_are_seeded_together(ita: requests.Session, urls: dict[str, str]) -> None:
    """Afdelingen and groepen both answer, and are both empty or both filled (TA reg-77)."""

    def seeded(path: str) -> list[JsonObject]:
        # Other tests of the run create their own afdeling or groep (ptest-<run>-...) at the same time.
        return [
            e
            for e in get_entries(ita, urls["ita"] + path)
            if not any(str(e.get(key)).startswith(TAG_PREFIX) for key in ("naam", "identificatie"))
        ]

    afdelingen, groepen = seeded("/api/afdelingen"), seeded("/api/groepen")
    assert bool(afdelingen) == bool(groepen), f"{len(afdelingen)} afdelingen, {len(groepen)} groepen"


@pytest.mark.tc("ITA-009", "ITA-011")
@pytest.mark.parametrize("gelukt", [False, True], ids=["niet gelukt", "gelukt"])
@pytest.mark.source(
    "TA interaction/180-ita-contactmoment-afsluiten.spec.ts",
    "Checks a KCC employee can register a contactmoment on an internetaak in ITA and close it.",
)
@pytest.mark.source(
    f"{ITA_E2E}/Contactverzoek/ContactverzoekScenarios.cs",
    "A contactmoment, gelukt or not, is registered without closing the contactverzoek.",
)
@pytest.mark.source(
    "upstream interne-taak-afhandeling/ITA docs/decision-record/index.rst",
    "Koppelen van contactmomenten: each contactmoment is about the previous one, a chain from the contactverzoek.",
)
@pytest.mark.scenario("""
    Given the KCC medewerker is logged in to ITA
    And an unassigned contactverzoek in Open Klant
    When the medewerker registers two contacts in ITA that did or did not succeed, without closing
    Then both klantcontacten are in Open Klant with their kanaal, marked gelukt or not gelukt
    And the first is about the contactverzoek's klantcontact, the second about the first
    And the contactverzoek stays te_verwerken
""")
def test_answering_an_internetaak_registers_a_klantcontact(
    ita: requests.Session,
    urls: dict[str, str],
    openklant: ApiClient,
    registry: ResourceRegistry,
    internetaak: JsonObject,
    gelukt: bool,  # noqa: FBT001  # a parameter
) -> None:
    """Contactmomenten on an internetaak are a chain of klantcontacten in Open Klant; it stays open (TA int-180)."""
    # Each case its own onderwerp: both cases run in the same run, at the same time.
    onderwerp = registry.tagged(f"ita-antwoord-{'gelukt' if gelukt else 'niet-gelukt'}")
    clean_up_klantcontacten(openklant, registry, onderwerp)
    antwoorden = [
        klantcontact_body(registry, onderwerp=onderwerp, inhoud=inhoud, indicatieContactGelukt=gelukt)
        for inhoud in ("eerste contact", "tweede contact")
    ]
    for antwoord in antwoorden:
        add_klantcontact(ita, urls["ita"], answer_body(internetaak, antwoord))
    registered = [(k["indicatieContactGelukt"], k["kanaal"]) for k in klantcontacten_about(openklant, onderwerp)]
    assert registered == [(gelukt, antwoord["kanaal"]) for antwoord in antwoorden]
    eerste, tweede = (str(klantcontacten_about(openklant, onderwerp, str(a["inhoud"]))[0]["uuid"]) for a in antwoorden)
    aanleiding = str(section(internetaak, "aanleidinggevendKlantcontact")["uuid"])
    about = [
        [str(section(link, "klantcontact")["uuid"]) for link in onderwerpobjecten_about(openklant, earlier)]
        for earlier in (aanleiding, eerste)
    ]
    assert about == [[eerste], [tweede]]
    assert openklant.get(f"internetaken/{internetaak['uuid']}")["status"] == "te_verwerken"


@pytest.mark.source(
    "TA smoke/72-ita-health-kanalen.spec.ts",
    "Checks ITA's kanalen endpoint answers and enforces login; without it no KCC employee can use ITA.",
)
@pytest.mark.scenario("""
    Given the KCC medewerker is logged in to ITA
    When the medewerker asks ITA for its kanalen
    Then ITA answers with a list of kanalen
""")
def test_kanalen_answer_the_kcc_user(ita: requests.Session, urls: dict[str, str]) -> None:
    """With a login, ITA lists its kanalen (TA smoke 72; anonymous it refuses, test_api_health)."""
    assert isinstance(expect_status(ita.get(f"{urls['ita']}/api/kanalen"), HTTPStatus.OK).json(), list)


@pytest.mark.requires("kiss", "objecten", "cluster")
# Non-strict: an estate setting; environments with helm-charts #684's permission (minikube, kees00) pass.
@pytest.mark.xfail(
    strict=False,
    reason="[kiss-2] reference configuration (ExternalsPodiumD, podiumd-infra): KISS's Objecten token"
    " (LOGBOEK_TOKEN) has no permission on Activiteitenlog, only ITA's has; Objecten answers 200 with"
    " an empty list, so KISS shows none of ITA's activities; fix: helm-charts #684 migrate script",
)
@pytest.mark.source(
    "podiumd-tests",
    "KISS reads the Activiteitenlog entries ITA writes with its own Objecten token, so that token needs read access.",
)
@pytest.mark.scenario("""
    Given the KCC medewerker is logged in to ITA
    When the medewerker claims a contactverzoek in ITA
    Then ITA writes an entry in its logboek in Objecten
    And KISS reads the same entries with its own Objecten token
""")
def test_kiss_reads_itas_logboek(
    ita: requests.Session,
    urls: dict[str, str],
    podiumd_env: Environment,
    objecten: ApiClient,
    logboek_type: str,
    internetaak: JsonObject,
) -> None:
    """The logboek entry ITA writes when claiming an internetaak is visible with KISS's logboek token."""
    if not podiumd_env.credentials.is_configured("kiss_logboek_token"):
        pytest.skip(f"profile {podiumd_env.profile.name} has no secret kiss_logboek_token")
    assign_to_me(ita, urls["ita"], internetaak)
    query = {"type": logboek_type, "data_attr": f"heeftBetrekkingOp__objectId__exact__{internetaak['uuid']}"}
    written = wait_until(lambda: objecten.list("objects", query), timeout=30, description="ITA's logboek entry")
    kiss = objecten_client(podiumd_env, "kiss_logboek_token")
    assert [o["url"] for o in kiss.list("objects", query)] == [o["url"] for o in written]


@pytest.mark.provokes_errors("ita")
@pytest.mark.source(
    f"{ITA_E2E}/Contactverzoek/KlantcontactZoekenScenarios.cs",
    "A medewerker finds a contactverzoek by its klantcontact number; not one outside their rights, nor an unknown one.",
)
@pytest.mark.source(
    f"{ITA_E2E}/Contactverzoek/ContactverzoekAfdelingAutorisatieScenarios.cs",
    "Every read and change of another afdeling's contactverzoek answers 403 and changes nothing; the beheerder may.",
)
@pytest.mark.scenario("""
    Given the KCC medewerker is logged in to ITA
    When the medewerker searches a contactverzoek by its klantcontact's nummer
    Then ITA finds one assigned to the medewerker's groep
    And refuses one outside the medewerker's afdelingen and groepen, and answers 404 to an unknown nummer
    And ITA refuses every read and change of another afdeling's contactverzoek, which stays unchanged
    And the functioneel beheerder may read it and add a notitie
""")
def test_contactverzoek_is_found_by_its_klantcontactnummer(
    ita: requests.Session,
    ita_as: Callable[[KeycloakUser], requests.Session],
    urls: dict[str, str],
    openklant: ApiClient,
    objecten: ApiClient,
    registry: ResourceRegistry,
    logboek_type: str,
    need_bootstrap: Callable[..., None],
    request: pytest.FixtureRequest,
    podiumd_env: Environment,
) -> None:
    """ITA gives a medewerker only the contactverzoeken of their afdelingen and groepen, by nummer and by any call.

    ITA answers 403 outside them and 404 to an unknown nummer; the functioneel beheerder reaches every contactverzoek.
    """
    expect_ita_group_access_bug(request, podiumd_env)
    need_bootstrap("objecten-medewerker-kcc")

    def nummer_of(actoren: list[JsonObject]) -> str:
        klantcontact = make_klantcontact(openklant, registry)
        taak = make_internetaak(openklant, registry, klantcontact, actoren)
        clean_up_logboek(objecten, registry, logboek_type, str(taak["uuid"]))
        return str(klantcontact["nummer"])

    by_nummer = f"{urls['ita']}/api/internetaken/by-klantcontact"
    mine = nummer_of([make_actor(openklant, registry, "organisatorische_eenheid", ITA_GROEP, "grp")])
    assert str(expect_status(ita.get(f"{by_nummer}/{mine}"), HTTPStatus.OK).json()["aanleidinggevendKlantcontact"])
    expect_status(ita.get(f"{by_nummer}/{nummer_of([])}"), HTTPStatus.FORBIDDEN)
    expect_status(ita.get(f"{by_nummer}/{UNKNOWN_NUMMER}"), HTTPStatus.NOT_FOUND)
    if is_older_than(podiumd_env, "ita", GUARDS_EVERY_CALL):
        return
    afdeling = registry.tagged("vreemde-afdeling")
    actor = make_actor(openklant, registry, "organisatorische_eenheid", afdeling, "afd")
    taak, ander = (make_contactverzoek(openklant, objecten, registry, logboek_type, [actor]) for _ in range(2))
    klantcontact = str(section(taak, "aanleidinggevendKlantcontact")["uuid"])
    reads = (
        f"/api/internetaken/{taak['nummer']}",
        f"/api/internetaken/{taak['uuid']}/logboek",
        f"/api/klantcontacten/{klantcontact}/klantcontacten",
        f"/api/internetaken/afdelingen-groepen?naamActor={afdeling}",
    )
    writes = _guarded_calls(taak)
    close, contactmoment = writes["register a contactmoment"]
    # The 403 comes before the 422 of a klantcontact that belongs to another contactverzoek.
    unrelated = section(ander, "aanleidinggevendKlantcontact")["uuid"]
    writes["contactmoment about another contactverzoek"] = (
        close,
        {**contactmoment, "aanleidinggevendKlantcontactUuid": unrelated},
    )
    answers = {path: ita.get(urls["ita"] + path) for path in reads}
    answers |= {action: ita.post(urls["ita"] + path, json=body) for action, (path, body) in writes.items()}
    refused = {call: (answer.status_code, GEEN_TOEGANG in answer.text) for call, answer in answers.items()}
    assert refused == dict.fromkeys(answers, (HTTPStatus.FORBIDDEN, True))
    after = openklant.get(f"internetaken/{taak['uuid']}")
    assert [after[key] for key in UNCHANGED] == [taak[key] for key in UNCHANGED]
    assert onderwerpobjecten_about(openklant, klantcontact) == []
    beheerder = ita_as(ITA_BEHEERDER)
    assert {path: beheerder.get(urls["ita"] + path).status_code for path in reads} == dict.fromkeys(
        reads, HTTPStatus.OK
    )
    assert logboek(beheerder, urls["ita"], taak) == []
    add_notitie(beheerder, urls["ita"], taak, "podiumd-tests")


type _Call = tuple[str, dict[str, object]]


def _guarded_calls(taak: JsonObject) -> dict[str, _Call]:
    """ITA's writes on one contactverzoek: path and the smallest body its model accepts."""
    uuid = str(taak["uuid"])
    klantcontact = str(section(taak, "aanleidinggevendKlantcontact").get("uuid"))
    contactmoment = answer_body(
        taak,
        {
            "indicatieContactGelukt": True,
            "onderwerp": "podiumd-tests",
            "inhoud": "podiumd-tests",
            "kanaal": "e-mail",
            "taal": "nl",
            "vertrouwelijk": False,
        },
    )
    return {
        "assign to self": (f"/api/internetaken/{uuid}/aan-mij-toewijzen", {}),
        "notitie": (f"/api/internetaken/{uuid}/notitie", {"notitie": "podiumd-tests"}),
        "forward": (f"/api/internetaken/{uuid}/forward", {"afdeling": "podiumd-tests"}),
        "link a zaak": (
            "/api/internetaken/koppel-zaak",
            {
                "internetaakId": uuid,
                "zaakIdentificatie": "ZAAK-PTEST",
                "aanleidinggevendKlantcontactUuid": klantcontact,
            },
        ),
        "register a contactmoment": ("/api/internetaken/close-with-klantcontact", contactmoment),
        "contactmoment without closing": ("/api/klantcontacten/add-klantcontact", contactmoment),
    }


@pytest.mark.provokes_errors("ita")
@pytest.mark.parametrize("action", ["assign to self", "notitie", "forward", "link a zaak", "register a contactmoment"])
@pytest.mark.source(
    f"{ITA_E2E}/Contactverzoek/ContactverzoekScenarios.cs",
    "A verwerkt contactverzoek is read-only: assigning, a notitie, forwarding, a zaak link and a contactmoment get 409.",
)
@pytest.mark.scenario("""
    Given the KCC medewerker is logged in to ITA
    And a contactverzoek in Open Klant that is verwerkt
    When the medewerker changes it in ITA
    Then ITA refuses with a conflict that names the status verwerkt
    And the contactverzoek stays verwerkt in Open Klant
""")
def test_a_verwerkt_contactverzoek_is_read_only(
    ita: requests.Session, urls: dict[str, str], openklant: ApiClient, internetaak: JsonObject, action: str
) -> None:
    """Each write ITA offers on a contactverzoek answers 409 naming verwerkt once Open Klant has it verwerkt."""
    close_internetaak(openklant, internetaak)
    path, body = _guarded_calls(internetaak)[action]
    refused = expect_status(ita.post(urls["ita"] + path, json=body), HTTPStatus.CONFLICT)
    assert "verwerkt" in refused.text, refused.text[:300]
    assert openklant.get(f"internetaken/{internetaak['uuid']}")["status"] == "verwerkt"


# Intermittent: 1 in 36 full runs (13 on kees00); a parallel test's cleanup deletes a listed contactverzoek.
@pytest.mark.xfail(
    strict=False,
    reason="[ita-4] ITA 3.3.4 answers 500 for Aan mij toegewezen when a listed contactverzoek is deleted before it "
    "fetches its klantcontact; not yet reported upstream",
)
@pytest.mark.source(
    f"{ITA_E2E}/Werklijst/WerklijstUrgentieScenarios.cs",
    "The werklijst marks each contactverzoek in time, almost overdue or overdue, counting weekday hours only.",
)
@pytest.mark.source(
    f"{ITA_E2E}/Werklijst/WerklijstUrgentieScenarios.cs",
    "The urgency label rounds the remaining hours up, so half an hour left reads 'nog 1u', never 'nog 0u'.",
)
@pytest.mark.scenario("""
    Given the KCC medewerker has claimed four contactverzoeken in ITA
    And their afhandeltermijn ends in some hours, in a few hours, in half an hour, and ended a day ago
    When the medewerker opens the contactverzoeken assigned to them
    Then ITA marks them in time, almost overdue, almost overdue and overdue
    And labels them with the hours left or overdue, rounded up: half an hour left reads "nog 1u"
    And weekends do not count towards the afhandeltermijn
""")
def test_werklijst_shows_the_urgency_of_each_contactverzoek(
    podiumd_env: Environment,
    ita: requests.Session,
    urls: dict[str, str],
    openklant: ApiClient,
    objecten: ApiClient,
    registry: ResourceRegistry,
    logboek_type: str,
) -> None:
    """ITA's urgentie status and label per contactverzoek in Aan mij toegewezen (weekday hours, rounded up)."""
    termijn, bijna = ita_afhandeltermijn_hours(podiumd_env), ita_bijna_verlopen_hours(podiumd_env)
    now = datetime.now(tz=UTC)
    # Weekday hours left of the afhandeltermijn, and the urgentie ITA gives it.
    left = (
        (bijna + 1.5, {"status": "success", "label": f"nog {bijna + 2}u"}),
        (bijna / 2, {"status": "warning", "label": f"nog {math.ceil(bijna / 2)}u"}),
        (0.5, {"status": "warning", "label": "nog 1u"}),
        (-23.5, {"status": "error", "label": "24u verlopen"}),
    )
    expected: dict[str, dict[str, str]] = {}
    for hours, urgentie in left:
        plaatsgevonden = weekday_hours_before(now, termijn - hours).isoformat()
        taak = make_internetaak(
            openklant, registry, make_klantcontact(openklant, registry, plaatsgevondenOp=plaatsgevonden), []
        )
        clean_up_logboek(objecten, registry, logboek_type, str(taak["uuid"]))
        assign_to_me(ita, urls["ita"], taak)
        expected[str(taak["uuid"])] = urgentie
    mine = {str(t.get("uuid")): t for t in get_entries(ita, f"{urls['ita']}/api/internetaken/aan-mij-toegewezen")}
    assert {uuid: section(mine.get(uuid, {}), "urgentie") for uuid in expected} == expected
