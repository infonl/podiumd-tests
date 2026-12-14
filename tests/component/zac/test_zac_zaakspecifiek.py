"""ZAC's zaakspecifieke autorisatie: a behandelaar marks a zaak so only its authorised medewerkers reach it.

On a throwaway zaaktype with the eigenschap and roltype ZAC requires, in a new group with two new behandelaars.
The application role zaakspecifiek_geautoriseerd is not in PodiumD's PABC dataset, so its holders are not tested.
"""

from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import NamedTuple

import pytest

from podiumd_tests import zac as zac_app
from podiumd_tests import zac_bag
from podiumd_tests import zac_betrokkenen
from podiumd_tests import zac_search
from podiumd_tests import zac_signaleringen
from podiumd_tests import zac_taken
from podiumd_tests.basisregistraties import BAG_DAM
from podiumd_tests.basisregistraties import EREBOS
from podiumd_tests.bootstrap.bpmn import HARDCODED
from podiumd_tests.bootstrap.bpmn import HARDCODED_TO
from podiumd_tests.bootstrap.bpmn import PROCESS_KEY
from podiumd_tests.bootstrap.bpmn import TOEWIJZING
from podiumd_tests.bootstrap.bpmn import complete_intake
from podiumd_tests.json_data import entries
from podiumd_tests.json_data import section
from podiumd_tests.responses import REFUSED
from podiumd_tests.responses import expect_status
from podiumd_tests.responses import get_entries
from podiumd_tests.seed.zac_zaaktype import ZAAKSPECIFIEK_ROLTYPE
from podiumd_tests.seed.zac_zaaktype import ZAAKSPECIFIEK_TYPES
from podiumd_tests.seed.zac_zaaktype import email_informatieobjecttype
from podiumd_tests.seed.zac_zaaktype import make_group_member
from podiumd_tests.seed.zac_zaaktype import make_role_group
from podiumd_tests.seed.zac_zaaktype import make_zac_zaaktype
from podiumd_tests.seed.zac_zaaktype import zac_as_admin
from podiumd_tests.wait import wait_until
from podiumd_tests.workloads import is_older_than
from podiumd_tests.workloads import skip_older_than
from podiumd_tests.zac_documents import document_url
from podiumd_tests.zac_documents import uploaded_document

if TYPE_CHECKING:
    from collections.abc import Callable

    import requests

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.openzaak import ZaaktypeParts
    from podiumd_tests.seed.registry import ResourceRegistry

# ZAC 5.12 mails when the taak Aanvullende informatie or Advies extern starts (zac_taken.MAIL_TASKS).
pytestmark = [
    pytest.mark.component,
    pytest.mark.requires("zac", "openzaak", "keycloak", "pabc", "cluster", "mailpit"),
    # One throwaway zaaktype per run.
    pytest.mark.xdist_group("zac-zaakspecifiek"),
]

# ZAC's error codes (ErrorCode) of the refusals.
NOT_AUTORISEERBAAR = "msg.error.zaaktype.not.zaakspecifiek-autoriseerbaar"
WITHOUT_BEHANDELAAR = "msg.error.zaak.without.behandelaar.cannot.be.marked"
NOT_ALLOWED = "msg.error.zaakspecifieke.autorisatie.not.allowed"
CANNOT_BE_LIFTED = "msg.error.zaakspecifieke.autorisatie.cannot.be.lifted"
# ZAC lifts a zaak's zaakspecifieke autorisatie on request from this release on (#7442).
LIFTABLE = (5, 11, 0)
CANNOT_BE_RELEASED = "msg.error.zaakspecifiek.geautoriseerde.zaak.cannot.be.released"
CANNOT_BE_DETACHED = "msg.error.medewerker.cannot.be.detached"
# ZAC marks the zaak of a taak or document in its search results from this release on (#7457); a zaak earlier.
MARKS_TAKEN_AND_DOCUMENTS = (5, 11, 0)
# ZAC adds a medewerker to a marked zaak and lists its medewerkers from this release on (#7348, #7381).
ADDS_MEDEWERKERS = (5, 10, 0)
# ZAC detaches a medewerker from a marked zaak from this release on (#7413).
DETACHES_MEDEWERKERS = (5, 11, 0)
# Before this release ZAC indexes a zaak's completed taken again when it reindexes the zaak's taken (#7595).
DROPS_COMPLETED_TAKEN = (5, 11, 0)
COMPLETED = {"aanvullendeInformatie": "aanvullende-informatie.geleverd-akkoord"}


class Team(NamedTuple):
    """A new group of two behandelaars, logged in to ZAC."""

    group: str
    names: tuple[str, str]
    sessions: tuple[requests.Session, requests.Session]


@pytest.fixture(scope="session", name="zaakspecifiek_zaaktype")
def fixture_zaakspecifiek_zaaktype(
    podiumd_env: Environment,
    openzaak: ApiClient,
    test_zaaktype: JsonObject,
    parts: ZaaktypeParts,
    zaaktype_registry: ResourceRegistry,
    need_bootstrap: Callable[..., None],
) -> JsonObject:
    """ZAC's zaakafhandelparameters of a throwaway zaaktype that allows zaakspecifieke autorisatie.

    It has the informatieobjecttype e-mail: ZAC 5.12 keeps the mail of Aanvullende informatie as a document.
    """
    need_bootstrap("zac-bpmn-process", "openzaak-iot-email")
    email = email_informatieobjecttype(openzaak, str(test_zaaktype["catalogus"]))
    return make_zac_zaaktype(
        podiumd_env,
        openzaak,
        zaaktype_registry,
        test_zaaktype,
        informatieobjecttypen=(parts.informatieobjecttype, email),
        types=ZAAKSPECIFIEK_TYPES,
    )


@pytest.fixture(name="team")
def fixture_team(podiumd_env: Environment, registry: ResourceRegistry) -> Team:
    """A new Keycloak group with behandelaar rights on podiumd-tests' zaaktypen and two new members."""
    group = make_role_group(podiumd_env, registry, "behandelaar")
    members = (make_group_member(podiumd_env, registry, group), make_group_member(podiumd_env, registry, group))
    sessions = tuple(zac_app.zac_session(podiumd_env, name, password) for name, password in members)
    return Team(group, (members[0][0], members[1][0]), (sessions[0], sessions[1]))


@pytest.fixture(name="team_zaak")
def fixture_team_zaak(
    zac: requests.Session,
    urls: dict[str, str],
    zaakspecifiek_zaaktype: JsonObject,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    team: Team,
) -> JsonObject:
    """A zaak of the zaaktype assigned to the team's group and its first member; cleanup deletes it."""
    zaak = zac_app.create_zaak(
        zac, urls["zac"], zaakspecifiek_zaaktype, omschrijving=registry.tagged("zac-zaakspecifiek")
    )
    # The first member reads the zaak at cleanup: the admin cannot once it is marked.
    zac_app.clean_up_zaak(team.sessions[0], urls["zac"], openzaak, registry, zaak)
    expect_status(zac_app.toekennen(zac, urls["zac"], zaak, team.group, team.names[0]), HTTPStatus.OK)
    return zaak


def _mark(http: requests.Session, zac_url: str, zaak: JsonObject, *, marked: bool = True) -> requests.Response:
    """Ask ZAC to set the zaak's zaakspecifieke autorisatie; ZAC's answer."""
    return zac_app.wijzig_zaak(http, zac_url, zaak, isZaakspecifiekGeautoriseerd=marked)


def _is_found(zoekresultaat: JsonObject | None, *, marked: bool) -> bool:
    """The search listed it, and, if marked, with the lock of a zaakspecifiek geautoriseerde zaak."""
    return zoekresultaat is not None and (not marked or zoekresultaat.get("isZaakspecifiekGeautoriseerd") is True)


def _refused_with(response: requests.Response, code: str) -> None:
    """Assert ZAC refuses the request with this error code."""
    expect_status(response, HTTPStatus.BAD_REQUEST)
    assert response.json().get("message") == code


def _medewerkers(http: requests.Session, zac_url: str, zaak: JsonObject) -> dict[str, bool]:
    """The zaak's zaakspecifiek geautoriseerde medewerkers as ZAC's medewerkers tab lists them, and if each detaches."""
    url = f"{zac_url}/rest/zaken/zaak/{zaak['uuid']}/zaakspecifiek-geautoriseerde-medewerkers"
    return {str(m["id"]): bool(m["isDetachable"]) for m in get_entries(http, url)}


def _ontkoppel(
    http: requests.Session, zac_url: str, zaak: JsonObject, medewerker: str, reden: str
) -> requests.Response:
    """Ask ZAC to take the medewerker's access to the marked zaak away, with a reden; ZAC's answer."""
    url = f"{zac_url}/rest/zaken/zaak/{zaak['uuid']}/zaakspecifiek-geautoriseerde-medewerkers/{medewerker}"
    return http.delete(url, json={"reden": reden})


def _detach(  # who detaches whom, and who reads the historie
    by: requests.Session,
    member: tuple[str, requests.Session],
    reader: requests.Session,
    zac_url: str,
    zaak: JsonObject,
    reden: str,
) -> None:
    """Detach the member from the marked zaak with a reden; the member then neither opens nor finds it."""
    naam, session = member
    expect_status(_ontkoppel(by, zac_url, zaak, naam, reden), HTTPStatus.OK, HTTPStatus.NO_CONTENT)
    assert not zac_app.can_open_zaak(session, zac_url, zaak)
    assert reden in {line.get("toelichting") for line in zac_app.zaak_historie(reader, zac_url, zaak)}
    zac_search.wait_unlisted(session, zac_url, zaak)


def _add_colleague(
    behandelaar: requests.Session, collega: requests.Session, zac_url: str, team: Team, zaak: JsonObject
) -> None:
    """The behandelaar adds the colleague, a candidate of the group, to the marked zaak; the colleague then reaches it."""
    url = f"{zac_url}/rest/zaken/zaak/{zaak['uuid']}/zaakspecifiek-geautoriseerde-medewerkers"
    kandidaten = {str(u["id"]) for u in get_entries(behandelaar, f"{url}/kandidaten?groepId={team.group}")}
    assert (team.names[1] in kandidaten, team.names[0] in kandidaten) == (True, False), kandidaten
    added = behandelaar.post(url, json={"groepId": team.group, "medewerkerId": team.names[1]})
    assert expect_status(added, HTTPStatus.OK).json()["id"] == team.names[1]
    assert team.names[1] in _medewerkers(behandelaar, zac_url, zaak)
    assert zac_app.can_open_zaak(collega, zac_url, zaak)
    wait_until(
        lambda: zac_search.is_zaak_listed(collega, zac_url, zaak),
        timeout=zac_app.LIST_TIMEOUT,
        description="the added colleague finds the marked zaak",
    )


@pytest.mark.source("ZAC ZaakRestServiceTest", "Activating zaakspecifieke autorisatie on a zaak.")
@pytest.mark.source("PZW Sprint 82 PZ-12022", "Lifting the zaakspecifieke autorisatie of a zaak (ZAC 5.11).")
@pytest.mark.source(
    zac_app.MANUAL,
    "Zaakspecifieke autorisatie opheffen: ZAC removes the medewerkers with the reden in the historie; marking the zaak "
    "again does not restore them.",
)
@pytest.mark.source(
    "PZW Sprint 82 PZ-12078",
    "ZAC's lists show a lock at a zaakspecifiek geautoriseerde zaak and its taken and documents.",
)
@pytest.mark.scenario("""
    Given a zaak assigned to a behandelaar, with a document
    When the behandelaar marks the zaak as zaakspecifiek geautoriseerd
    Then the behandelaar opens the zaak and its document, and finds both with a lock in Mijn zaken (document: 5.11)
    And a colleague in the same group, a recordmanager, a raadpleger and a beheerder cannot open them
    And the colleague no longer finds the zaak, until the behandelaar adds the colleague to it (from ZAC 5.10)
    And after the behandelaar detaches the colleague again, the colleague neither opens nor finds it (from ZAC 5.11)
    And before ZAC 5.11 the marking cannot be lifted
    When the behandelaar adds the colleague again and lifts the marking (from ZAC 5.11)
    Then the colleague opens the zaak, and the historie shows the colleague removed with the reden of the lifting
    When the behandelaar marks the zaak again
    Then the colleague cannot open it, and only the behandelaar is listed with it
""")
def test_marked_zaak_is_reached_only_by_its_behandelaar(  # the zaak, its document and five users
    podiumd_env: Environment,
    urls: dict[str, str],
    team: Team,
    team_zaak: JsonObject,
    zac_as: Callable[[str], requests.Session],
    registry: ResourceRegistry,
) -> None:
    """A zaakspecifiek geautoriseerde zaak and its documents are closed to every other role of the zaaktype."""
    zac_url = urls["zac"]
    behandelaar, collega = team.sessions
    document = uploaded_document(behandelaar, zac_url, team_zaak, registry)
    marked = expect_status(_mark(behandelaar, zac_url, team_zaak), HTTPStatus.OK).json()
    assert marked["isZaakspecifiekGeautoriseerd"] is True

    assert zac_app.can_open_zaak(behandelaar, zac_url, team_zaak)
    expect_status(behandelaar.get(document_url(zac_url, document)), HTTPStatus.OK)
    others = {"collega": collega, **{role: zac_as(role) for role in ("recordmanager", "raadpleger", "beheerder")}}
    assert [name for name, http in others.items() if zac_app.can_open_zaak(http, zac_url, team_zaak)] == []
    for http in others.values():
        expect_status(http.get(document_url(zac_url, document)), *REFUSED)
    wait_until(
        lambda: (
            _is_found(zac_search.zaak_zoekresultaat(behandelaar, zac_url, team_zaak, alleenMijnZaken=True), marked=True)
            and not zac_search.is_zaak_listed(collega, zac_url, team_zaak)
        ),
        timeout=zac_app.LIST_TIMEOUT,
        description="the behandelaar finds the zaak marked and the colleague does not find it",
    )
    if not is_older_than(podiumd_env, "zac", MARKS_TAKEN_AND_DOCUMENTS):
        wait_until(
            lambda: _is_found(zac_search.document_zoekresultaat(behandelaar, zac_url, document), marked=True),
            timeout=zac_app.LIST_TIMEOUT,
            description="the behandelaar finds the document of the marked zaak, marked",
        )
    if not is_older_than(podiumd_env, "zac", ADDS_MEDEWERKERS):
        _add_colleague(behandelaar, collega, zac_url, team, team_zaak)
    if not is_older_than(podiumd_env, "zac", DETACHES_MEDEWERKERS):
        _detach(behandelaar, (team.names[1], collega), behandelaar, zac_url, team_zaak, registry.tagged("ontkoppeld"))
    if is_older_than(podiumd_env, "zac", LIFTABLE):
        _refused_with(_mark(behandelaar, zac_url, team_zaak, marked=False), CANNOT_BE_LIFTED)
    else:
        _lift_and_mark_again(behandelaar, collega, zac_url, team, team_zaak)


def _lift_and_mark_again(
    behandelaar: requests.Session, collega: requests.Session, zac_url: str, team: Team, zaak: JsonObject
) -> None:
    """The behandelaar adds the colleague again and lifts the marking, which removes the colleague with the lift's
    reden in the historie; marking the zaak again does not restore the colleague.
    """
    _add_colleague(behandelaar, collega, zac_url, team, zaak)
    lifted = expect_status(_mark(behandelaar, zac_url, zaak, marked=False), HTTPStatus.OK).json()
    assert lifted["isZaakspecifiekGeautoriseerd"] is False
    assert zac_app.can_open_zaak(collega, zac_url, zaak)
    newest = zac_app.attribuut_historie(behandelaar, zac_url, zaak, ZAAKSPECIFIEK_ROLTYPE)[0]
    assert (bool(newest[0]), newest[1:]) == (True, (None, "podiumd-tests")), newest
    expect_status(_mark(behandelaar, zac_url, zaak), HTTPStatus.OK)
    assert not zac_app.can_open_zaak(collega, zac_url, zaak)
    assert _medewerkers(behandelaar, zac_url, zaak) == {team.names[0]: False}


@pytest.mark.source("ZAC ZaakspecifiekeAutorisatieService", "Who may mark a zaak, and when it is refused.")
@pytest.mark.source(
    "PZW Sprint 86 regressietest",
    "Zaak zaakspecifiek autoriseren: behandelaar1 may not mark the zaak, its behandelaar Zaakspecifiek Behandelaar 1 may.",
)
@pytest.mark.scenario("""
    Given a zaak of a zaaktype without zaakspecifieke autorisatie
    Then marking it is refused
    Given a zaak of a zaaktype with zaakspecifieke autorisatie, assigned to a group only
    Then marking it is refused until it has a behandelaar
    And a colleague who is not its behandelaar cannot mark it
    When its behandelaar marks it
    Then it can be handed over, but not released without a behandelaar
""")
def test_marking_is_refused_without_its_conditions(
    zac: requests.Session,
    urls: dict[str, str],
    zac_zaak: Callable[..., JsonObject],
    team: Team,
    team_zaak: JsonObject,
) -> None:
    """ZAC marks only a zaak of an enabled zaaktype, with a behandelaar, at the request of that behandelaar."""
    zac_url = urls["zac"]
    behandelaar, collega = team.sessions
    _refused_with(_mark(zac, zac_url, zac_zaak()), NOT_AUTORISEERBAAR)
    expect_status(zac_app.toekennen(zac, zac_url, team_zaak, team.group, None), HTTPStatus.OK)
    _refused_with(_mark(behandelaar, zac_url, team_zaak), WITHOUT_BEHANDELAAR)
    expect_status(zac_app.toekennen(zac, zac_url, team_zaak, team.group, team.names[0]), HTTPStatus.OK)
    _refused_with(_mark(collega, zac_url, team_zaak), NOT_ALLOWED)

    expect_status(_mark(behandelaar, zac_url, team_zaak), HTTPStatus.OK)
    _refused_with(zac_app.toekennen(behandelaar, zac_url, team_zaak, team.group, None), CANNOT_BE_RELEASED)


def _linked_with_a_lock(http: requests.Session, zac_url: str, zaak: JsonObject, marked: JsonObject) -> None:
    """The zaak-koppelen search from the zaak, and then the zaak's gerelateerde zaken, show the marked zaak's lock."""
    found = zac_app.koppel_zoekresultaat(http, zac_url, zaak, marked, zac_app.GERELATEERD)
    assert _is_found(found, marked=True), found
    expect_status(
        zac_app.koppel(http, zac_url, zaak, marked, zac_app.GERELATEERD), HTTPStatus.OK, HTTPStatus.NO_CONTENT
    )
    gerelateerd = entries(zac_app.read_zaak(http, zac_url, str(zaak["uuid"])).get("gerelateerdeZaken"))
    shown = [g for g in gerelateerd if g.get("identificatie") == marked["identificatie"]]
    assert [g.get("isZaakspecifiekGeautoriseerd") for g in shown] == [True], gerelateerd


@pytest.mark.source(
    "PZW Sprint 82 PZ-12793", "A zaakspecifiek geautoriseerde zaak is not verdeeld to a group without a behandelaar."
)
@pytest.mark.source(
    "PZW Sprint 82 PZ-12078",
    "ZAC's lists show a lock at a zaakspecifiek geautoriseerde zaak and its taken and documents.",
)
@pytest.mark.scenario("""
    Given two zaken of the team's group with the same behandelaar, one marked zaakspecifiek geautoriseerd
    When the beheerder verdeelt both to the group without a behandelaar
    Then the unmarked zaak has no behandelaar
    And the marked zaak keeps its behandelaar
    And linking the marked zaak to the unmarked one shows its lock, in the search and among the gerelateerde zaken (ZAC 5.11)
""")
def test_marked_zaak_is_skipped_when_verdeeld_without_a_behandelaar(  # the zaaktype, the team and the zaak
    podiumd_env: Environment,
    zac: requests.Session,
    urls: dict[str, str],
    zaakspecifiek_zaaktype: JsonObject,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    team: Team,
    team_zaak: JsonObject,
) -> None:
    """Verdelen to a group alone skips a marked zaak and releases the others (ZaakService.assignZaakFromBatch)."""
    zac_url = urls["zac"]
    behandelaar = team.sessions[0]
    gewoon = zac_app.create_zaak(
        zac, zac_url, zaakspecifiek_zaaktype, omschrijving=registry.tagged("zac-zaakspecifiek")
    )
    zac_app.clean_up_zaak(zac, zac_url, openzaak, registry, gewoon)
    expect_status(zac_app.toekennen(zac, zac_url, gewoon, team.group, team.names[0]), HTTPStatus.OK)
    expect_status(_mark(behandelaar, zac_url, team_zaak), HTTPStatus.OK)

    uuids = [str(gewoon["uuid"]), str(team_zaak["uuid"])]
    expect_status(zac_app.verdelen(zac, zac_url, uuids, team.group, None), HTTPStatus.NO_CONTENT)
    wait_until(
        lambda: zac_app.assignment(zac_app.read_zaak(behandelaar, zac_url, str(gewoon["uuid"]))) == (team.group, None),
        timeout=zac_app.LIST_TIMEOUT,
        description=f"zaak {gewoon['identificatie']} verdeeld to {team.group}",
    )
    assert zac_app.assignment(zac_app.read_zaak(behandelaar, zac_url, str(team_zaak["uuid"]))) == (
        team.group,
        team.names[0],
    )
    if not is_older_than(podiumd_env, "zac", MARKS_TAKEN_AND_DOCUMENTS):
        _linked_with_a_lock(behandelaar, zac_url, gewoon, team_zaak)


def _hand_over(
    behandelaar: requests.Session, collega: requests.Session, zac_url: str, team: Team, zaak: JsonObject
) -> None:
    """The colleague, who cannot open the marked zaak and wants dashboard signals for zaken on their name, gets it."""
    assert not zac_app.can_open_zaak(collega, zac_url, zaak)
    setting = {"type": "ZAAK_OP_NAAM", "dashboard": True, "mail": False}
    zac_signaleringen.save_signalering_setting(collega, zac_url, setting)
    expect_status(zac_app.toekennen(behandelaar, zac_url, zaak, team.group, team.names[1]), HTTPStatus.OK)


def _link_person_and_bag(admin: requests.Session, zac_url: str, zaak: JsonObject) -> None:
    """The test admin, who may search the BRP, makes a test person initiator and links Dam 1 from the BAG."""
    zac_betrokkenen.make_person_initiator(admin, zac_url, zaak, EREBOS)
    adres = zac_bag.bag_object(admin, zac_url, "ADRES", BAG_DAM)
    expect_status(zac_bag.koppel_bag_object(admin, zac_url, zaak, adres), HTTPStatus.OK, HTTPStatus.NO_CONTENT)


def _lock_on_my_name(http: requests.Session, zac_url: str, zaak: JsonObject) -> None:
    """Zaken op mijn naam shows the zaak's lock; check it before the user opens the zaak, which clears that signal."""

    def op_naam() -> JsonObject | None:
        overzichten = zac_signaleringen.signalering_overzichten(http, zac_url, "ZAAK_OP_NAAM")
        return next((o for o in overzichten if o.get("identificatie") == zaak["identificatie"]), None)

    wait_until(
        lambda: _is_found(op_naam(), marked=True),
        timeout=zac_app.LIST_TIMEOUT,
        description="the zaak on Zaken op mijn naam",
    )


def _lock_on_the_pages(http: requests.Session, zac_url: str, zaak: JsonObject) -> None:
    """The zaken of the person and of the BAG object show the zaak's lock.

    Ontkoppelde documenten needs the right inbox (coordinator, recordmanager, beheerder), and none of them reaches a
    marked zaak without the role zaakspecifiek_geautoriseerd, which PodiumD's PABC dataset lacks (podiumd-chart-43).
    """
    pagina = {"ZAAK_BETROKKENEN": f"P-{EREBOS}", "ZAAK_BAGOBJECTEN": BAG_DAM}
    wait_until(
        lambda: all(
            _is_found(zac_search.zaak_zoekresultaat(http, zac_url, zaak, {veld: waarde}), marked=True)
            for veld, waarde in pagina.items()
        ),
        timeout=zac_app.LIST_TIMEOUT,
        description="the zaak on the person's and the BAG object's pages",
    )


@pytest.mark.source("ZAC ZaakService.assignZaak", "The replaced behandelaar keeps access to the zaak.")
@pytest.mark.source(
    "PZW Sprint 82 PZ-12078",
    "ZAC's lists show a lock at a zaakspecifiek geautoriseerde zaak and its taken and documents.",
)
@pytest.mark.source(
    "PZW Sprint 82 PZ-12046",
    "A former behandelaar detaches themselves from a zaakspecifiek geautoriseerde zaak; the current one cannot be (ZAC 5.11).",
)
@pytest.mark.scenario("""
    Given a zaak with a person as initiator and a BAG adres, which its behandelaar marked as zaakspecifiek geautoriseerd
    When the behandelaar hands it over to a colleague
    Then the colleague sees the zaak's lock on Zaken op mijn naam
    And the colleague and the former behandelaar open the zaak, and a recordmanager still cannot
    And the colleague cannot take the access of the current behandelaar away
    When the former behandelaar detaches themselves with a reden
    Then the former behandelaar neither opens nor finds the zaak, and the zaak's historie shows the reden
    And the colleague sees the zaak's lock on the person's and the BAG object's zaken
""")
def test_handed_over_zaak_stays_open_to_the_former_behandelaar(  # the zaak and four users
    podiumd_env: Environment,
    zac: requests.Session,
    urls: dict[str, str],
    registry: ResourceRegistry,
    team: Team,
    team_zaak: JsonObject,
    zac_as: Callable[[str], requests.Session],
) -> None:
    """A handover authorises the former behandelaar as zaakspecifiek geautoriseerde medewerker, who can be detached."""
    zac_url = urls["zac"]
    behandelaar, collega = team.sessions
    _link_person_and_bag(zac, zac_url, team_zaak)
    expect_status(_mark(behandelaar, zac_url, team_zaak), HTTPStatus.OK)
    _hand_over(behandelaar, collega, zac_url, team, team_zaak)
    older = is_older_than(podiumd_env, "zac", DETACHES_MEDEWERKERS)
    if not older:
        _lock_on_my_name(collega, zac_url, team_zaak)
    assert (
        zac_app.can_open_zaak(collega, zac_url, team_zaak),
        zac_app.can_open_zaak(behandelaar, zac_url, team_zaak),
    ) == (True, True)
    assert not zac_app.can_open_zaak(zac_as("recordmanager"), zac_url, team_zaak)
    if older:
        return
    assert _medewerkers(collega, zac_url, team_zaak) == {team.names[0]: True, team.names[1]: False}
    _refused_with(_ontkoppel(collega, zac_url, team_zaak, team.names[1], "ptest"), CANNOT_BE_DETACHED)
    _detach(behandelaar, (team.names[0], behandelaar), collega, zac_url, team_zaak, registry.tagged("ontkoppeld"))
    _lock_on_the_pages(collega, zac_url, team_zaak)


def _complete_and_reindex(
    behandelaar: requests.Session, zac_url: str, team: Team, zaak: JsonObject, taak: JsonObject
) -> None:
    """The behandelaar assigns the taak to themselves, completes it, then has a second taak in Mijn taken."""
    zac_taken.toekennen_taak(behandelaar, zac_url, taak, team.group, team.names[0])
    zac_taken.complete_task(behandelaar, zac_url, zac_taken.read_taak(behandelaar, zac_url, str(taak["id"])), COMPLETED)
    # Assigning a taak of a marked zaak reindexes all of the zaak's taken.
    started = zac_taken.start_human_task(behandelaar, zac_url, zaak, zac_taken.AANVULLENDE_INFORMATIE, team.group)
    expect_status(started, HTTPStatus.OK, HTTPStatus.NO_CONTENT)
    tweede = zac_taken.open_task(behandelaar, zac_url, str(zaak["uuid"]), zac_taken.AANVULLENDE_INFORMATIE)
    zac_taken.toekennen_taak(behandelaar, zac_url, tweede, team.group, team.names[0])
    wait_until(
        lambda: zac_search.is_taak_listed(behandelaar, zac_url, tweede, alleenMijnTaken=True),
        timeout=zac_app.LIST_TIMEOUT,
        description="the second taak in the behandelaar's Mijn taken",
    )


@pytest.mark.source("ZAC taak-rechten.rego", "A taak of a marked zaak is open only to the zaak's authorised users.")
@pytest.mark.source(
    "PZW Sprint 82 PZ-12078",
    "ZAC's lists show a lock at a zaakspecifiek geautoriseerde zaak and its taken and documents.",
)
@pytest.mark.source(
    "PZW Sprint 82 PZ-13176",
    "A completed taak of a zaakspecifiek geautoriseerde zaak leaves Aan mij toegewezen taken and Mijn taken (ZAC 5.11).",
)
@pytest.mark.source(
    zac_app.MANUAL,
    "Werken met een zaakspecifiek geautoriseerde zaak: a taak toegekend to a medewerker gives access; the behandelaar "
    "of an open taak cannot be detached, a former one keeps access and can be.",
)
@pytest.mark.scenario("""
    Given a zaak with a taak Aanvullende informatie, which its behandelaar marks as zaakspecifiek geautoriseerd
    When the behandelaar, a colleague in the same group and a beheerder open the taak
    Then only the behandelaar may read it and finds it marked with a lock (from ZAC 5.11); the colleague does not find it
    When the behandelaar assigns the taak to the colleague (from ZAC 5.11)
    Then the colleague opens the zaak, and cannot be detached from it
    When the behandelaar assigns the taak to themselves, completes it and assigns themselves a second taak
    Then the second taak is in the behandelaar's Mijn taken and the completed one is not
    And the colleague still opens the zaak, and can now be detached
""")
def test_taak_of_a_marked_zaak_is_read_only_by_its_behandelaar(  # the zaak, its taken and three users
    podiumd_env: Environment,
    zac: requests.Session,
    urls: dict[str, str],
    zaakspecifiek_zaaktype: JsonObject,
    team: Team,
    team_zaak: JsonObject,
    zac_as: Callable[[str], requests.Session],
) -> None:
    """taak-rechten.rego's zaak_allowed: lezen of the taak only for the marked zaak's behandelaar."""
    zac_url, uuid = urls["zac"], str(team_zaak["uuid"])
    behandelaar, collega = team.sessions
    zac_taken.activate_human_tasks(zac, zac_url, str(section(zaakspecifiek_zaaktype, "zaaktype")["uuid"]))
    started = zac_taken.start_human_task(behandelaar, zac_url, team_zaak, zac_taken.AANVULLENDE_INFORMATIE, team.group)
    expect_status(started, HTTPStatus.OK, HTTPStatus.NO_CONTENT)
    taak = zac_taken.open_task(behandelaar, zac_url, uuid, zac_taken.AANVULLENDE_INFORMATIE)
    expect_status(_mark(behandelaar, zac_url, team_zaak), HTTPStatus.OK)

    readers = {"behandelaar": behandelaar, "collega": collega, "beheerder": zac_as("beheerder")}
    allowed = {name: http.get(f"{zac_url}/rest/taken/{taak['id']}").ok for name, http in readers.items()}
    assert allowed == {"behandelaar": True, "collega": False, "beheerder": False}
    marked = not is_older_than(podiumd_env, "zac", MARKS_TAKEN_AND_DOCUMENTS)
    wait_until(
        lambda: (
            _is_found(zac_search.taak_zoekresultaat(behandelaar, zac_url, taak), marked=marked)
            and not zac_search.is_taak_listed(collega, zac_url, taak)
        ),
        timeout=zac_app.LIST_TIMEOUT,
        description="the behandelaar finds the taak of the marked zaak and the colleague does not",
    )
    if is_older_than(podiumd_env, "zac", DROPS_COMPLETED_TAKEN):
        return
    zac_taken.toekennen_taak(behandelaar, zac_url, taak, team.group, team.names[1])
    assert zac_app.can_open_zaak(collega, zac_url, team_zaak)
    assert _medewerkers(behandelaar, zac_url, team_zaak) == {team.names[0]: False, team.names[1]: False}
    _refused_with(_ontkoppel(behandelaar, zac_url, team_zaak, team.names[1], "ptest"), CANNOT_BE_DETACHED)
    _complete_and_reindex(behandelaar, zac_url, team, team_zaak, taak)
    assert not zac_search.is_taak_listed(behandelaar, zac_url, taak, alleenMijnTaken=True), (
        "the completed taak is in Mijn taken"
    )
    assert zac_app.can_open_zaak(collega, zac_url, team_zaak)
    assert _medewerkers(behandelaar, zac_url, team_zaak)[team.names[1]] is True


# ZAC grants a BPMN user task's assignee the zaakspecifieke autorisatie of the zaak from this release on (#7693).
GRANTS_BPMN_TAAKBEHANDELAAR = (5, 12, 0)


@pytest.mark.requires("cluster")
@pytest.mark.source(
    "PZW Sprint 83 PZ-13199",
    "A behandelaar that the BPMN process assigns a taak to gets the zaak's zaakspecifieke autorisatie automatically.",
)
@pytest.mark.scenario("""
    Given a zaak of a zaakspecifiek autoriseerbaar zaaktype that runs podiumd-tests' BPMN process
    And its behandelaar, a member of a new group, has marked it zaakspecifiek geautoriseerd
    And so the test admin cannot open it
    When the behandelaar completes the intake on the route whose next taak the process assigns to the test admin
    Then the test admin can open the zaak
""")
def test_bpmn_taak_behandelaar_gets_the_zaakspecifieke_autorisatie(  # the zaaktype's parts
    podiumd_env: Environment,
    urls: dict[str, str],
    openzaak: ApiClient,
    test_zaaktype: JsonObject,
    parts: ZaaktypeParts,
    registry: ResourceRegistry,
) -> None:
    """ZacCreateUserTaskInterceptor grants the HARDCODED taak's behandelaar access to the marked zaak.

    ZAC reads a user's zaaktypen at login: the sessions start after the zaaktype exists.
    """
    skip_older_than(podiumd_env, "zac", GRANTS_BPMN_TAAKBEHANDELAAR, "no grant to a BPMN taak's behandelaar")
    zac_url = urls["zac"]
    parameters = make_zac_zaaktype(
        podiumd_env,
        openzaak,
        registry,
        test_zaaktype,
        informatieobjecttypen=(parts.informatieobjecttype,),
        types=ZAAKSPECIFIEK_TYPES,
        bpmn_process=PROCESS_KEY,
    )
    group = make_role_group(podiumd_env, registry, "behandelaar")
    naam, password = make_group_member(podiumd_env, registry, group)
    admin, behandelaar = zac_as_admin(podiumd_env), zac_app.zac_session(podiumd_env, naam, password)
    zaak = zac_app.create_zaak(admin, zac_url, parameters, omschrijving=registry.tagged("zac-bpmn-zsa"))
    # The behandelaar reads the zaak at cleanup: the admin cannot once it is marked.
    zac_app.clean_up_zaak(behandelaar, zac_url, openzaak, registry, zaak)
    expect_status(zac_app.toekennen(admin, zac_url, zaak, group, naam), HTTPStatus.OK)
    expect_status(_mark(behandelaar, zac_url, zaak), HTTPStatus.OK)
    assert not zac_app.can_open_zaak(admin, zac_url, zaak)

    complete_intake(behandelaar, zac_url, zaak, (group, naam), **{TOEWIJZING: True})
    assert zac_app.assignment(zac_taken.open_task(behandelaar, zac_url, str(zaak["uuid"]), HARDCODED)) == HARDCODED_TO
    assert zac_app.can_open_zaak(admin, zac_url, zaak)
