"""Chain: ZAC mails an ontvangstbevestiging for a productaanvraag.

The anonymous submitter's mail uses the environment's own wiring (profile settings productaanvraag_type and
productaanvraag_zaaktype); an initiator's uses a throwaway zaaktype with BRP and KvK koppeling, which an estate's
zaaktype can have off.
"""

from __future__ import annotations

import re
import secrets

from typing import TYPE_CHECKING

import pytest

from podiumd_tests import basisregistraties
from podiumd_tests import wait
from podiumd_tests import zac_productaanvraag as aanvraag
from podiumd_tests.bootstrap import bpmn
from podiumd_tests.bootstrap.zac import EMAIL_CONFIRMATION
from podiumd_tests.defects import symptom
from podiumd_tests.json_data import entries
from podiumd_tests.json_data import section
from podiumd_tests.json_data import strings
from podiumd_tests.mailpit import own_address
from podiumd_tests.mailpit import quoted
from podiumd_tests.mailpit import received_message
from podiumd_tests.mailpit import search
from podiumd_tests.seed import zac_zaaktype
from podiumd_tests.seed.objecten import expect_kvk_vestiging_refused
from podiumd_tests.seed.objecten import make_productaanvraag
from podiumd_tests.seed.openklant import expanded
from podiumd_tests.seed.openklant import make_digitaal_adres
from podiumd_tests.seed.openklant import make_partij
from podiumd_tests.seed.openklant import make_partij_identificator
from podiumd_tests.seed.openklant import make_submission_contact
from podiumd_tests.seed.openklant import partijen_of
from podiumd_tests.workloads import skip_older_than
from podiumd_tests.zac import BEVESTIGING_NIET_VERSTUURD
from podiumd_tests.zac import E_FORMULIER
from podiumd_tests.zac import PRODUCTAANVRAAG_FLOW
from podiumd_tests.zac import PRODUCTAANVRAAG_TIMEOUT
from podiumd_tests.zac import clean_up_zaak
from podiumd_tests.zac import mail_address
from podiumd_tests.zac import read_zaak
from podiumd_tests.zac import read_zaakafhandelparameters
from podiumd_tests.zac import save_zaakafhandelparameters
from podiumd_tests.zac import start_zaak
from podiumd_tests.zac import zaak_body
from podiumd_tests.zac_beheer import mailtemplate_named
from podiumd_tests.zac_betrokkenen import bedrijf_naam
from podiumd_tests.zac_betrokkenen import read_bedrijf
from podiumd_tests.zac_documents import OPENBAAR_MAIL
from podiumd_tests.zac_documents import kept_mail

if TYPE_CHECKING:
    from collections.abc import Callable

    import requests

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [
    pytest.mark.integration,
    pytest.mark.flow("ontvangstbevestiging"),
    pytest.mark.core,
    pytest.mark.requires("cluster", "objecten", "opennotificaties", "zac", "openzaak"),
]


# A productaanvraag's initiator at vestiging level, as Open Formulieren sends it after an eHerkenning login.
VESTIGING_INITIATOR = {
    "kvkNummer": basisregistraties.KVK_TEST_NUMMER,
    "vestigingsNummer": basisregistraties.KVK_TEST_VESTIGING,
    "rolOmschrijvingGeneriek": "initiator",
}


@pytest.mark.tc("OF-002")
@pytest.mark.requires("openklant", "mailpit", "keycloak")
@pytest.mark.usefixtures("ontvangstbevestiging")
@pytest.mark.source(
    "draaiboek OF-002",
    "A form leads to a zaak in ZAC, which automatically sends a receipt confirmation with the zaaknummer.",
)
@pytest.mark.source(
    PRODUCTAANVRAAG_FLOW,
    "Step 2.8: for a CMMN case ZAC mails the confirmation to the aanvraag's own e-mail address, else the initiator's.",
)
@pytest.mark.parametrize(
    ("aanvraagtype", "zaken", "betrokkenen"),
    [
        pytest.param("productaanvraagtype", "openzaak_productaanvraag", [], id="anoniem"),
        pytest.param(
            "initiator_productaanvraagtype",
            "openzaak",
            [VESTIGING_INITIATOR],
            id="vestiging",
            marks=[
                pytest.mark.source(
                    "PZW Sprint 71 PZ-11235",
                    "A vestiging's productaanvraag with an aanvraagspecifiek e-mail address: ZAC shows it as "
                    "zaakspecifiek contactgegeven and sends the ontvangstbevestiging there.",
                ),
                pytest.mark.requires("pabc"),
            ],
        ),
        pytest.param(
            "bpmn_bevestiging_productaanvraagtype",
            "openzaak",
            [],
            id="bpmn",
            marks=[
                pytest.mark.source(
                    "PZW Sprint 85 PZ-12975",
                    "ZAC 5.14: a BPMN zaaktype's Mailgegevens send the automatic ontvangstbevestiging for a "
                    "productaanvraag, without a task in the process.",
                ),
                pytest.mark.source(
                    "upstream infonl/dimpact-zaakafhandelcomponent docs/manuals/bpmn-guide",
                    "Send confirmation email: the zaaktype configuration sends it right after the process starts.",
                ),
                pytest.mark.requires("pabc"),
            ],
        ),
    ],
)
@pytest.mark.scenario("""
    Given a form's submitter, anonymous or a vestiging of a bedrijf, left an e-mail address in Open Klant
    And the zaaktype runs ZAC's CMMN model, or a BPMN process without a task for the ontvangstbevestiging
    When the form's productaanvraag makes ZAC start a zaak
    Then the zaak shows that address as zaakspecifiek contactgegeven, and the vestiging as its initiator
    And the submitter receives a mail with the zaaknummer from the zaaktype's afzenders, naming the initiator
    And the zaak keeps the mail as a definitief, openbaar PDF/A
    And the zaak no longer has the indicatie that no bevestiging was sent
""")
def test_zac_mails_the_initiator_an_ontvangstbevestiging(  # fixtures and parameters
    request: pytest.FixtureRequest,
    podiumd_env: Environment,
    objecten: ApiClient,
    objecttypen: ApiClient,
    openklant: ApiClient,
    mailpit: ApiClient,
    registry: ResourceRegistry,
    productaanvraag_objecttype: str,
    aanvraagtype: str,
    zaken: str,
    betrokkenen: list[JsonObject],
) -> None:
    """ZAC mails the zaaknummer to the address the submitter left, per the ZAPs' automaticEmailConfirmation.

    The anonymous productaanvraag has no betrokkenen, as Open Formulieren sends it for a form without login.
    """
    # One kenmerk per case: the other case's teardown deletes the klantcontacten of its kenmerk.
    kenmerk = registry.tagged(f"bevestigd-{request.node.callspec.id}")
    adres = f"{kenmerk}@example.invalid"
    make_submission_contact(openklant, registry, kenmerk, adres)
    expect_kvk_vestiging_refused(request, objecttypen, productaanvraag_objecttype, betrokkenen)
    fields = {"betrokkenen": betrokkenen} if betrokkenen else {}
    with symptom():
        make_productaanvraag(
            objecten, registry, productaanvraag_objecttype, request.getfixturevalue(aanvraagtype), kenmerk, **fields
        )
    zaak = aanvraag.productaanvraag_zaak(request.getfixturevalue(zaken), registry, kenmerk)
    # ZAC reads a user's zaaktypen at login: log in after the aanvraagtype's zaaktype was granted.
    zac, zac_url = zac_zaaktype.zac_as_admin(podiumd_env), podiumd_env.profile.urls["zac"]
    shown = aanvraag.zaak_with_contactgegevens(zac, zac_url, str(zaak["uuid"]))
    assert section(shown, "zaakSpecificContactDetails").get("emailAddress") == adres
    vestigingen = [(str(found["kvkNummer"]), str(found["vestigingsNummer"])) for found in betrokkenen]
    initiator = section(shown, "initiatorIdentificatie")
    assert {(initiator.get("kvkNummer"), initiator.get("vestigingsnummer"))} - {(None, None)} == set(vestigingen)
    message = received_message(mailpit, registry, timeout=PRODUCTAANVRAAG_TIMEOUT, to=adres)
    assert str(zaak["identificatie"]) in str(message.get("HTML"))
    assert len(search(mailpit, f"to:{quoted(adres)}")) == 1
    parameters = read_zaakafhandelparameters(zac, zac_url, bpmn.uuid_of(zaak["zaaktype"]))
    bevestiging = section(parameters, "automaticEmailConfirmation")
    afzender = mail_address(podiumd_env, str(bevestiging["emailSender"]))
    assert section(message, "From").get("Address") == afzender
    reply_to = [found.get("Address") for found in entries(message.get("ReplyTo"))]
    # ZAC leaves out a reply-to that equals the afzender.
    antwoord = mail_address(podiumd_env, str(bevestiging["emailReply"]))
    assert reply_to == [adres for adres in (antwoord,) if adres != afzender]
    # {ZAAK_INITIATOR} is the bedrijf's naam, empty for a zaak without initiator.
    naam = "".join(bedrijf_naam(read_bedrijf(zac, zac_url, *vestiging)) for vestiging in vestigingen)
    template = mailtemplate_named(zac, zac_url, str(bevestiging["templateName"]))
    aanhef = next(regel for regel in re.findall(r"<p>.*?</p>", str(template["body"])) if "{ZAAK_INITIATOR}" in regel)
    assert aanhef.replace("{ZAAK_INITIATOR}", naam) in str(message.get("HTML"))
    assert kept_mail(zac, zac_url, zaak, message) == OPENBAAR_MAIL
    # ZAC clears the indicatie after it stores the mail.
    wait_for_bevestiging(zac, zac_url, zaak)


def own_productaanvraagtype(
    podiumd_env: Environment,
    zac: requests.Session,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    test_zaaktype: JsonObject,
    need_bootstrap: Callable[..., None],
    bpmn_process: str | None = None,
    **wanted: JsonObject,
) -> str:
    """Return a run-tagged productaanvraagtype of a throwaway zaaktype whose zaakafhandelparameters get wanted.

    The zaaktype has the e-mail informatieobjecttype, which ZAC keeps the ontvangstbevestiging as; it runs the BPMN
    process with key bpmn_process, else ZAC's CMMN model.
    """
    zac_url = podiumd_env.profile.urls["zac"]
    need_bootstrap("openzaak-iot-email")
    email = zac_zaaktype.email_informatieobjecttype(openzaak, str(test_zaaktype["catalogus"]))
    parameters = zac_zaaktype.make_zac_zaaktype(
        podiumd_env, openzaak, registry, test_zaaktype, informatieobjecttypen=(email,), bpmn_process=bpmn_process
    )
    # ZAC refuses a productaanvraagtype that the zaakafhandelparameters of another zaaktype have.
    productaanvraagtype = registry.tagged(f"aanvraag-{secrets.token_hex(3)}")
    merged = {name: {**section(parameters, name), **value} for name, value in wanted.items()}
    saved = save_zaakafhandelparameters(
        zac, zac_url, {**parameters, **merged, "productaanvraagtype": productaanvraagtype}
    )
    # ZAC keeps the zaakafhandelparameters of a deleted zaaktype.
    registry.add(
        f"productaanvraagtype {productaanvraagtype}",
        lambda: save_zaakafhandelparameters(
            zac_zaaktype.zac_as_admin(podiumd_env), zac_url, {**saved, "productaanvraagtype": None}
        ),
    )
    return productaanvraagtype


@pytest.fixture(name="initiator_productaanvraagtype")
def fixture_initiator_productaanvraagtype(
    podiumd_env: Environment,
    zac: requests.Session,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    test_zaaktype: JsonObject,
    need_bootstrap: Callable[..., None],
) -> str:
    """Return the productaanvraagtype of a throwaway zaaktype with BRP and KvK koppeling and ontvangstbevestiging."""
    return own_productaanvraagtype(
        podiumd_env,
        zac,
        openzaak,
        registry,
        test_zaaktype,
        need_bootstrap,
        betrokkeneKoppelingen={"brpKoppelen": True, "kvkKoppelen": True},
        automaticEmailConfirmation=dict(EMAIL_CONFIRMATION.wanted),
    )


# ZAC 5.14 (PZ-12975) sends the ontvangstbevestiging of a BPMN zaaktype's Mailgegevens.
CONFIRMS_BPMN = (5, 14)


@pytest.fixture(name="bpmn_bevestiging_productaanvraagtype")
def fixture_bpmn_bevestiging_productaanvraagtype(
    podiumd_env: Environment,
    zac: requests.Session,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    test_zaaktype: JsonObject,
    need_bootstrap: Callable[..., None],
) -> str:
    """Return the productaanvraagtype of a throwaway zaaktype of the BPMN process, with ontvangstbevestiging."""
    skip_older_than(podiumd_env, "zac", CONFIRMS_BPMN, "no ontvangstbevestiging for a BPMN zaaktype")
    need_bootstrap("zac-bpmn-process")
    return own_productaanvraagtype(
        podiumd_env,
        zac,
        openzaak,
        registry,
        test_zaaktype,
        need_bootstrap,
        bpmn_process=bpmn.PROCESS_KEY,
        automaticEmailConfirmation=dict(EMAIL_CONFIRMATION.wanted),
    )


@pytest.fixture(name="stil_productaanvraagtype")
def fixture_stil_productaanvraagtype(
    podiumd_env: Environment,
    zac: requests.Session,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    test_zaaktype: JsonObject,
    need_bootstrap: Callable[..., None],
) -> str:
    """Return the productaanvraagtype of a throwaway zaaktype whose ontvangstbevestiging is off."""
    bevestiging = {**EMAIL_CONFIRMATION.wanted, "enabled": False}
    return own_productaanvraagtype(
        podiumd_env, zac, openzaak, registry, test_zaaktype, need_bootstrap, automaticEmailConfirmation=bevestiging
    )


@pytest.mark.requires("openklant", "mailpit", "keycloak", "pabc")
@pytest.mark.source(
    "podiumd-tests",
    "ZAC team's regression scenarios before PodiumD 4.10 (docs/research/zac-scenario-gaps.md, betrokkenen-klant).",
)
@pytest.mark.scenario("""
    Given a zaaktype whose productaanvragen get an ontvangstbevestiging and a BRP koppeling
    And the initiator has two e-mail addresses in Open Klant, neither the voorkeur
    When a productaanvraag of the initiator makes ZAC start a zaak
    Then the ontvangstbevestiging goes to the address Open Klant lists first
    When the other address becomes the voorkeur and a second productaanvraag starts a zaak
    Then that ontvangstbevestiging goes to the voorkeur address
""")
def test_ontvangstbevestiging_goes_to_the_initiators_voorkeur_address_else_the_first(
    openzaak: ApiClient,
    objecten: ApiClient,
    openklant: ApiClient,
    mailpit: ApiClient,
    registry: ResourceRegistry,
    productaanvraag_objecttype: str,
    initiator_productaanvraagtype: str,
) -> None:
    """ZAC mails the initiator's Open Klant e-mail address with isStandaardAdres, else the first."""
    partij = make_partij(openklant, registry)
    make_partij_identificator(openklant, registry, partij, "bsn", basisregistraties.KIERKEGAARD)
    assert partijen_of(openklant, basisregistraties.KIERKEGAARD) == [partij["url"]], (
        f"other Open Klant partijen have BSN {basisregistraties.KIERKEGAARD}"
    )
    for _ in range(2):
        make_digitaal_adres(openklant, registry, partij, own_address(registry), standaard=False)
    adressen = expanded(openklant, str(partij["url"]), "digitaleAdressen")
    betrokkenen = [{"inpBsn": basisregistraties.KIERKEGAARD, "rolOmschrijvingGeneriek": "initiator"}]

    def bevestigd_aan(adres: JsonObject, soort: str) -> None:
        kenmerk = registry.tagged(soort)
        make_productaanvraag(
            objecten,
            registry,
            productaanvraag_objecttype,
            initiator_productaanvraagtype,
            kenmerk,
            betrokkenen=betrokkenen,
        )
        zaak = aanvraag.productaanvraag_zaak(openzaak, registry, kenmerk)
        message = received_message(mailpit, registry, timeout=PRODUCTAANVRAAG_TIMEOUT, to=str(adres["adres"]))
        assert str(zaak["identificatie"]) in str(message.get("HTML"))

    bevestigd_aan(adressen[0], "zonder-voorkeur")
    openklant.patch(str(adressen[1]["url"]), {"isStandaardAdres": True})
    bevestigd_aan(adressen[1], "met-voorkeur")


# ZAC sends the ontvangstbevestiging right after it links the contactgegevens, in the same request.
BEVESTIGING_WAIT = 15


def is_confirmed(zac: requests.Session, zac_url: str, zaak: JsonObject) -> bool:
    """Return True when the zaak no longer has the indicatie that no bevestiging was sent."""
    return BEVESTIGING_NIET_VERSTUURD not in strings(read_zaak(zac, zac_url, str(zaak["uuid"])).get("indicaties"))


def is_left_unconfirmed(zac: requests.Session, zac_url: str, zaak: JsonObject) -> bool:
    """Whether the zaak keeps the indicatie that no bevestiging was sent, BEVESTIGING_WAIT seconds after ZAC linked
    the aanvraag's contactgegevens.
    """
    aanvraag.zaak_with_contactgegevens(zac, zac_url, str(zaak["uuid"]))
    return wait.is_never(
        lambda: is_confirmed(zac, zac_url, zaak),
        timeout=BEVESTIGING_WAIT,
        description=f"bevestiging of zaak {zaak['identificatie']}",
    )


def wait_for_bevestiging(zac: requests.Session, zac_url: str, zaak: JsonObject) -> None:
    """Wait BEVESTIGING_WAIT seconds at most until the zaak no longer has the indicatie that no bevestiging was sent."""
    wait.wait_until(
        lambda: is_confirmed(zac, zac_url, zaak),
        timeout=BEVESTIGING_WAIT,
        description=f"bevestiging of zaak {zaak['identificatie']}",
    )


@pytest.mark.requires("openklant", "mailpit", "keycloak")
@pytest.mark.usefixtures("ontvangstbevestiging")
@pytest.mark.source(
    "podiumd-tests",
    "ZAC team's regression scenarios before PodiumD 4.10 (docs/research/zac-scenario-gaps.md, other-api).",
)
@pytest.mark.scenario("""
    Given ZAC mails an ontvangstbevestiging for the productaanvragen of a zaaktype
    And an anonymous form's submitter left only a telefoonnummer in Open Klant
    When the form's productaanvraag makes ZAC start a zaak
    Then the zaak keeps the indicatie that no bevestiging was sent
""")
def test_without_an_e_mail_address_no_ontvangstbevestiging_is_sent(
    podiumd_env: Environment,
    zac: requests.Session,
    objecten: ApiClient,
    openzaak_productaanvraag: ApiClient,
    openklant: ApiClient,
    registry: ResourceRegistry,
    productaanvraagtype: str,
    productaanvraag_objecttype: str,
) -> None:
    """Without an aanvraagspecifiek or initiator e-mail address ZAC sends nothing and keeps the indicatie."""
    kenmerk = registry.tagged("zonder-adres")
    make_submission_contact(openklant, registry, kenmerk, "0612345678")
    make_productaanvraag(objecten, registry, productaanvraag_objecttype, productaanvraagtype, kenmerk)
    zaak = aanvraag.productaanvraag_zaak(openzaak_productaanvraag, registry, kenmerk)
    assert is_left_unconfirmed(zac, podiumd_env.profile.urls["zac"], zaak)


@pytest.mark.requires("openklant", "mailpit", "keycloak", "pabc")
@pytest.mark.source(
    "podiumd-tests",
    "ZAC team's regression scenarios before PodiumD 4.10 (docs/research/zac-scenario-gaps.md, other-api).",
)
@pytest.mark.scenario("""
    Given a zaaktype whose productaanvragen get no ontvangstbevestiging
    And a form's submitter left an e-mail address in Open Klant
    When the form's productaanvraag makes ZAC start a zaak
    Then the zaak keeps the indicatie that no bevestiging was sent
    And the submitter receives no mail
""")
def test_with_the_ontvangstbevestiging_off_no_mail_is_sent(
    podiumd_env: Environment,
    objecten: ApiClient,
    openzaak: ApiClient,
    openklant: ApiClient,
    mailpit: ApiClient,
    registry: ResourceRegistry,
    productaanvraag_objecttype: str,
    stil_productaanvraagtype: str,
) -> None:
    """With automaticEmailConfirmation off ZAC mails nothing to the aanvraagspecifiek address."""
    kenmerk = registry.tagged("bevestiging-uit")
    adres = own_address(registry)
    make_submission_contact(openklant, registry, kenmerk, adres)
    make_productaanvraag(objecten, registry, productaanvraag_objecttype, stil_productaanvraagtype, kenmerk)
    zaak = aanvraag.productaanvraag_zaak(openzaak, registry, kenmerk)
    assert is_left_unconfirmed(zac_zaaktype.zac_as_admin(podiumd_env), podiumd_env.profile.urls["zac"], zaak)
    assert search(mailpit, f"to:{quoted(adres)}") == []


@pytest.mark.requires("openklant", "mailpit", "keycloak")
@pytest.mark.usefixtures("ontvangstbevestiging")
@pytest.mark.source(
    "podiumd-tests",
    "ZAC team's regression scenarios before PodiumD 4.10 (docs/research/zac-scenario-gaps.md, other-api).",
)
@pytest.mark.scenario("""
    Given ZAC mails an ontvangstbevestiging for the productaanvragen of a zaaktype
    And a productaanvraag of a type no zaaktype handles, whose submitter left an e-mail address in Open Klant
    When the behandelaar starts a zaak of that zaaktype from it in the Inbox productaanvragen
    Then the zaak has the indicatie that no bevestiging was sent
    And the submitter receives no mail
""")
def test_zaak_from_the_inbox_productaanvragen_gets_no_ontvangstbevestiging(
    zac: requests.Session,
    urls: dict[str, str],
    objecten: ApiClient,
    openzaak_productaanvraag: ApiClient,
    openklant: ApiClient,
    mailpit: ApiClient,
    registry: ResourceRegistry,
    productaanvraag_objecttype: str,
    zac_parameters: JsonObject,
) -> None:
    """ZAC links an inbox productaanvraag to the zaak it starts without mailing; the indicatie stays."""
    kenmerk = registry.tagged("inbox-bevestiging")
    adres = own_address(registry)
    aanvraag.clean_up_inbox_entries(zac, urls["zac"], registry, kenmerk)
    make_submission_contact(openklant, registry, kenmerk, adres)
    # As Open Formulieren sends it; without bijlagen ZAC 5.9.1 answers 500 (zac-36).
    make_productaanvraag(objecten, registry, productaanvraag_objecttype, kenmerk, kenmerk, bijlagen=[])
    entry = aanvraag.inbox_productaanvraag(zac, urls["zac"], kenmerk)
    body = zaak_body(zac_parameters, omschrijving=kenmerk, communicatiekanaal=E_FORMULIER)
    zaak = start_zaak(zac, urls["zac"], {**body, "inboxProductaanvraag": entry})
    clean_up_zaak(zac, urls["zac"], openzaak_productaanvraag, registry, zaak)
    assert BEVESTIGING_NIET_VERSTUURD in strings(zaak.get("indicaties"))
    assert wait.is_never(
        lambda: search(mailpit, f"to:{quoted(adres)}"), timeout=BEVESTIGING_WAIT, description=f"mail to {adres}"
    )
