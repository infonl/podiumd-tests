"""ZAC: mail from a zaak (E-mail versturen, Bevestiging versturen, afhandelen, intake afronden) as ZAC's UI sends it.

The mails go to run-tagged addresses at Mailpit; cleanup deletes them.
"""

from __future__ import annotations

from datetime import date
from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import cast

import pytest

from podiumd_tests import zac_beheer
from podiumd_tests.basisregistraties import KVK_RECHTSVORMEN
from podiumd_tests.basisregistraties import KVK_TEST_NUMMER
from podiumd_tests.defects import DefectSymptomError
from podiumd_tests.defects import symptom
from podiumd_tests.json_data import entries
from podiumd_tests.json_data import section
from podiumd_tests.json_data import strings
from podiumd_tests.mailpit import delete_mails
from podiumd_tests.mailpit import quoted
from podiumd_tests.mailpit import received_message
from podiumd_tests.mailpit import search
from podiumd_tests.pdf import pdfa_problems
from podiumd_tests.pdf import verapdf_report
from podiumd_tests.responses import REFUSED
from podiumd_tests.responses import describe
from podiumd_tests.responses import expect_status
from podiumd_tests.responses import is_server_error
from podiumd_tests.seed.openzaak import CATALOGI
from podiumd_tests.wait import is_never
from podiumd_tests.workloads import expect_defect
from podiumd_tests.workloads import is_older_than
from podiumd_tests.zac import BEVESTIGING_NIET_VERSTUURD
from podiumd_tests.zac import INRICHTING_MANUAL
from podiumd_tests.zac import afhandelen
from podiumd_tests.zac import afronden_intake
from podiumd_tests.zac import change_zaakafhandelparameters
from podiumd_tests.zac import put_zaakafhandelparameters
from podiumd_tests.zac import read_zaak
from podiumd_tests.zac import send_mail
from podiumd_tests.zac import user_event
from podiumd_tests.zac import zaak_historie
from podiumd_tests.zac import zaak_mailtemplate
from podiumd_tests.zac_betrokkenen import wijzig_initiator
from podiumd_tests.zac_documents import stored_mail
from podiumd_tests.zac_documents import uploaded_document
from podiumd_tests.zac_documents import zaak_documents

if TYPE_CHECKING:
    from collections.abc import Callable

    import requests

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [
    pytest.mark.component,
    pytest.mark.requires("zac", "openzaak", "mailpit"),
    pytest.mark.source(
        "podiumd-tests",
        "ZAC team's regression scenarios before PodiumD 4.10 (docs/research/zac-scenario-gaps.md, documenten-mail).",
    ),
]

MAIL_TIMEOUT = 60
REPLY_TO = "antwoord@example.invalid"
# ZAC names an initiator that has only a KVK-nummer in mail templates from this release on (zac-47).
NAMES_KVK_ONLY_INITIATOR = (5, 11, 0)
# ZAC 5.14 (PZ-13560) refuses a mailtemplate koppeling without mailtemplate with 400 instead of 500.
GEEN_MAILTEMPLATE = (5, 14)
# The mails of the Mailgegevens that offer geen mailtemplate: Zaak ontvankelijk, Ontvangstbevestiging, Algemene e-mail.
GEEN_MAILTEMPLATE_MAILS = ("ZAAK_ONTVANKELIJK", "TAAK_ONTVANGSTBEVESTIGING", "ZAAK_ALGEMEEN")
# The options of the zaakafhandelparameters' afrondenMail.
AFHANDELMAIL_BESCHIKBAAR = ("BESCHIKBAAR_UIT", "BESCHIKBAAR_AAN")
NIET_BESCHIKBAAR = "NIET_BESCHIKBAAR"
# Fixture zac_taken_zaaktype: a throwaway zaaktype with the informatieobjecttype e-mail, one per run.
TAKEN_ZAAKTYPE = (pytest.mark.requires("pabc", "cluster"), pytest.mark.xdist_group("zac-taken-zaaktype"))

# ZAC refuses the delete of a linked mailtemplate from this version (zac-60).
LINKED_MAILTEMPLATE_REFUSED = (5, 14, 0)


def _titles(zac: requests.Session, zac_url: str, zaak: JsonObject) -> dict[str, object]:
    """The zaak's documents in ZAC: titel -> vertrouwelijkheidaanduiding."""
    return {
        str(item.get("titel")): item.get("vertrouwelijkheidaanduiding") for item in zaak_documents(zac, zac_url, zaak)
    }


def _stored_mail(zac: requests.Session, zac_url: str, zaak: JsonObject, message: JsonObject) -> JsonObject:
    """The zaak's document of the mail (stored_mail); checks it is a PDF/A."""
    stored, pdf = stored_mail(zac, zac_url, zaak, message)
    assert pdfa_problems(pdf) == [], message.get("Subject")
    return stored


def _attachments(message: JsonObject) -> list[object]:
    """The file names of the Mailpit message's attachments."""
    return [item.get("FileName") for item in entries(message.get("Attachments"))]


@pytest.mark.tc("ZAC-034")
@pytest.mark.scenario("""
    Given a zaak in ZAC with a document
    When the behandelaar mails it with the document attached and a reply-to address
    And keeps the mail as a vertrouwelijk document
    Then the mail arrives from ZAC's afzender with the reply-to address and the attachment
    And the zaaknummer and omschrijving in its subject and text are filled in
    And the zaak has the mail as a vertrouwelijk PDF/A-2b and PDF/UA with embedded fonts
""")
def test_email_with_an_attachment_arrives_and_is_kept_on_the_zaak(
    zac: requests.Session,
    urls: dict[str, str],
    zac_zaak: Callable[..., JsonObject],
    zac_mail: Callable[..., JsonObject],
    mailpit: ApiClient,
    registry: ResourceRegistry,
) -> None:
    """E-mail versturen with bijlagen, replyTo and createDocumentFromMail; variables resolved; PDF/A stored."""
    zaak = zac_zaak()
    document = uploaded_document(zac, urls["zac"], zaak, registry)
    body = zac_mail(
        zaak,
        replyTo=REPLY_TO,
        bijlagen=document["uuid"],
        createDocumentFromMail=True,
        vertrouwelijkheidaanduiding="VERTROUWELIJK",
    )
    expect_status(send_mail(zac, urls["zac"], zaak, body), HTTPStatus.OK, HTTPStatus.NO_CONTENT)
    message = received_message(mailpit, registry, timeout=MAIL_TIMEOUT, to=str(body["ontvanger"]))
    assert message.get("Subject") == f"Zaak {zaak['identificatie']}"
    assert f"Over zaak {zaak['identificatie']}: {zaak['omschrijving']}" in str(message.get("HTML"))
    assert section(message, "From").get("Address") == body["verzender"]
    assert [item.get("Address") for item in entries(message.get("ReplyTo"))] == [REPLY_TO]
    assert _attachments(message) == [document["bestandsnaam"]]
    assert _stored_mail(zac, urls["zac"], zaak, message)["vertrouwelijkheidaanduiding"] == "VERTROUWELIJK"


@pytest.mark.source(
    "external ForumStandaardisatie/pdfchecker",
    "Government PDFs are checked for PDF/UA with veraPDF; ZAC's mail PDF claims PDF/A-2b and PDF/UA-1.",
)
@pytest.mark.usefixtures("verapdf")
@pytest.mark.scenario("""
    Given a zaak in ZAC
    When the behandelaar mails it and keeps the mail as a document
    Then veraPDF finds the kept mail compliant with PDF/A-2b and PDF/UA-1, which it claims
""")
def test_kept_mail_passes_verapdf(
    zac: requests.Session,
    urls: dict[str, str],
    zac_zaak: Callable[..., JsonObject],
    zac_mail: Callable[..., JsonObject],
    mailpit: ApiClient,
    registry: ResourceRegistry,
) -> None:
    """veraPDF finds the PDF of a mail ZAC kept compliant with the PDF/A-2b and PDF/UA-1 it claims."""
    zaak = zac_zaak()
    body = zac_mail(zaak, createDocumentFromMail=True)
    expect_status(send_mail(zac, urls["zac"], zaak, body), HTTPStatus.OK, HTTPStatus.NO_CONTENT)
    message = received_message(mailpit, registry, timeout=MAIL_TIMEOUT, to=str(body["ontvanger"]))
    _, pdf = stored_mail(zac, urls["zac"], zaak, message)
    assert verapdf_report(pdf) == {"2b": [], "ua1": []}


@pytest.mark.scenario("""
    Given a zaak in ZAC
    When the behandelaar mails it without keeping the mail as a document
    Then the mail arrives
    And the zaak has no new document
""")
def test_email_without_keeping_it_adds_no_document(
    zac: requests.Session,
    urls: dict[str, str],
    zac_zaak: Callable[..., JsonObject],
    zac_mail: Callable[..., JsonObject],
    mailpit: ApiClient,
    registry: ResourceRegistry,
) -> None:
    """E-mail versturen without createDocumentFromMail leaves the zaak's documents as they were."""
    zaak = zac_zaak()
    before = _titles(zac, urls["zac"], zaak)
    body = zac_mail(zaak)
    expect_status(send_mail(zac, urls["zac"], zaak, body), HTTPStatus.OK, HTTPStatus.NO_CONTENT)
    received_message(mailpit, registry, timeout=MAIL_TIMEOUT, to=str(body["ontvanger"]))
    assert _titles(zac, urls["zac"], zaak) == before


@pytest.mark.source(
    "ZAC src/e2e/bdd/@zaak/@cmmn/documenten-en-ontvangstbevestiging.feature",
    "A behandelaar adds a document and confirms receipt.",
)
@pytest.mark.tc("ZAC-034")
@pytest.mark.scenario("""
    Given a new zaak in ZAC with a document, which shows that no ontvangstbevestiging was sent
    When the behandelaar sends the ontvangstbevestiging with the document attached
    Then the mail arrives with the attachment, and the indication is gone
    And the zaak has the mail as an openbaar PDF/A, and its historie shows it
    And a second ontvangstbevestiging is refused
""")
def test_ontvangstbevestiging_is_sent_once_and_clears_the_indicatie(
    zac: requests.Session,
    urls: dict[str, str],
    zac_zaak: Callable[..., JsonObject],
    zac_mail: Callable[..., JsonObject],
    mailpit: ApiClient,
    registry: ResourceRegistry,
) -> None:
    """Bevestiging versturen with bijlagen clears ONTVANGSTBEVESTIGING_NIET_VERSTUURD, stores the mail, and works once.

    ZAC's dialog always stores the mail; its historie line is the GEKOPPELD zaakinformatieobject of that document.
    """
    zaak = zac_zaak()
    assert BEVESTIGING_NIET_VERSTUURD in strings(read_zaak(zac, urls["zac"], str(zaak["uuid"])).get("indicaties"))
    document = uploaded_document(zac, urls["zac"], zaak, registry)
    body = zac_mail(
        zaak, onderwerp="Ontvangstbevestiging {ZAAK_NUMMER}", bijlagen=document["uuid"], createDocumentFromMail=True
    )
    expect_status(send_mail(zac, urls["zac"], zaak, body, acknowledge=True), HTTPStatus.OK, HTTPStatus.NO_CONTENT)
    message = received_message(mailpit, registry, timeout=MAIL_TIMEOUT, to=str(body["ontvanger"]))
    assert _attachments(message) == [document["bestandsnaam"]]
    subject = f"Ontvangstbevestiging {zaak['identificatie']}"
    assert _stored_mail(zac, urls["zac"], zaak, message)["vertrouwelijkheidaanduiding"] == "OPENBAAR"
    historie = [(line.get("actie"), line.get("nieuweWaarde")) for line in zaak_historie(zac, urls["zac"], zaak)]
    assert ("GEKOPPELD", subject) in historie
    assert BEVESTIGING_NIET_VERSTUURD not in strings(read_zaak(zac, urls["zac"], str(zaak["uuid"])).get("indicaties"))
    expect_status(send_mail(zac, urls["zac"], zaak, body, acknowledge=True), *REFUSED)


@pytest.fixture(scope="session", name="afronden_mail")
def fixture_afronden_mail(request: pytest.FixtureRequest) -> str | None:
    """The test's afrondenMail option for zac_taken_zaaktype, made before the test's ZAC login; None: the estate's."""
    if request.param:
        # ZAC reads the rights on a zaaktype from PABC at login.
        request.getfixturevalue("zac_taken_zaaktype")
    return cast("str | None", request.param)


@pytest.mark.source(
    "PZW Acc testen Groningen PZ-9369",
    "The zaakafhandelparameters make the afhandelmail beschikbaar and standaard uit or aan, or niet beschikbaar.",
)
@pytest.mark.parametrize(
    "afronden_mail",
    [
        pytest.param(None, id="estate-zaaktype"),
        *(pytest.param(option, id=option.lower(), marks=TAKEN_ZAAKTYPE) for option in AFHANDELMAIL_BESCHIKBAAR),
        pytest.param(
            NIET_BESCHIKBAAR,
            id=NIET_BESCHIKBAAR.lower(),
            marks=(
                *TAKEN_ZAAKTYPE,
                pytest.mark.xfail(
                    strict=True,
                    raises=DefectSymptomError,
                    reason="[zac-52] ZAC 5.9.1 sends the afhandelmail of ZAAK_AFHANDELEN with mail data although the"
                    " zaaktype's afrondenMail is NIET_BESCHIKBAAR; not yet reported upstream",
                ),
            ),
        ),
    ],
    indirect=True,
)
@pytest.mark.scenario("""
    Given a zaak in behandeling of a zaaktype whose afhandelmail is beschikbaar (uit or aan), niet beschikbaar, or as set
    When the behandelaar opens afhandelen, ZAC gives the dialog that setting of the zaaktype
    When the behandelaar afhandelt the zaak with a resultaat and the afhandelmail
    Then the zaak is closed
    And the afhandelmail arrives with the zaak's variables filled in, kept on the zaak as an openbaar PDF/A
    And when niet beschikbaar, ZAC refuses the afhandelmail or sends none
""")
def test_afhandelmail_arrives_as_the_zaakafhandelparameters_offer_it(  # fixtures
    request: pytest.FixtureRequest,
    zac: requests.Session,
    urls: dict[str, str],
    zac_zaak: Callable[..., JsonObject],
    zac_mail: Callable[..., JsonObject],
    mailpit: ApiClient,
    registry: ResourceRegistry,
    afronden_mail: str | None,
) -> None:
    """ZAAK_AFHANDELEN with restMailGegevens of mailtemplate ZAAK_AFGEHANDELD, as ZAC's afhandelen dialog sends it.

    The dialog reads afrondenMail from the zaak's zaaktype and offers no mail for NIET_BESCHIKBAAR.
    """
    zac_url = urls["zac"]
    if afronden_mail is None:
        zaak = zac_zaak()
    else:
        zaaktype = section(request.getfixturevalue("zac_taken_zaaktype"), "zaaktype")
        change_zaakafhandelparameters(zac, zac_url, str(zaaktype["uuid"]), registry, afrondenMail=afronden_mail)
        zaak = request.getfixturevalue("zac_taken_zaak")()
        offered = section(section(read_zaak(zac, zac_url, str(zaak["uuid"])), "zaaktype"), "zaakafhandelparameters")
        assert offered.get("afrondenMail") == afronden_mail
    template = zaak_mailtemplate(zac, zac_url, zaak, "ZAAK_AFGEHANDELD")
    if template is None:
        pytest.skip("ZAC has no mailtemplate ZAAK_AFGEHANDELD: add one in ZAC's beheer of mailtemplates")
    afronden_intake(zac, zac_url, zaak)
    body = zac_mail(zaak, onderwerp=template["onderwerp"], body=template["body"], createDocumentFromMail=True)
    response = afhandelen(zac, zac_url, zaak, restMailGegevens=body)
    if afronden_mail == NIET_BESCHIKBAAR:
        _refuses_or_sends_no_mail(response, mailpit, registry, str(body["ontvanger"]))
        return
    expect_status(response, HTTPStatus.OK, HTTPStatus.NO_CONTENT)
    assert read_zaak(zac, zac_url, str(zaak["uuid"]))["isOpen"] is False
    message = received_message(mailpit, registry, timeout=MAIL_TIMEOUT, to=str(body["ontvanger"]))
    assert "{" not in f"{message.get('Subject')}{message.get('HTML')}"
    assert _stored_mail(zac, zac_url, zaak, message)["vertrouwelijkheidaanduiding"] == "OPENBAAR"


def _refuses_or_sends_no_mail(
    response: requests.Response, mailpit: ApiClient, registry: ResourceRegistry, address: str
) -> None:
    """Check that ZAC refused the mail data or sent no mail to the address."""
    statuses = (HTTPStatus.OK, HTTPStatus.NO_CONTENT, HTTPStatus.BAD_REQUEST, HTTPStatus.FORBIDDEN, HTTPStatus.CONFLICT)
    if expect_status(response, *statuses).status_code >= HTTPStatus.BAD_REQUEST:
        return
    query = f"to:{quoted(address)}"
    registry.add(f"mails {query}", lambda: delete_mails(mailpit, query))
    with symptom():
        assert is_never(lambda: search(mailpit, query), timeout=MAIL_TIMEOUT, description=f"a mail to {address}")


def _intake_mail(  # the zaak, its mail and Mailpit
    zac: requests.Session,
    zac_url: str,
    zaak: JsonObject,
    zac_mail: Callable[..., JsonObject],
    mailpit: ApiClient,
    registry: ResourceRegistry,
    mailtemplate: str,
    *,
    ontvankelijk: bool,
) -> JsonObject:
    """Finish the intake with the mail of the mailtemplate, as ZAC's intake afronden dialog sends it; the mail."""
    template = zaak_mailtemplate(zac, zac_url, zaak, mailtemplate)
    if template is None:
        pytest.skip(f"ZAC has no mailtemplate {mailtemplate}: add one in ZAC's beheer of mailtemplates")
    body = zac_mail(zaak, onderwerp=template["onderwerp"], body=template["body"], createDocumentFromMail=True)
    fields = {"zaakOntvankelijk": ontvankelijk, "resultaatToelichting": "podiumd-tests", "restMailGegevens": body}
    response = user_event(zac, zac_url, str(zaak["uuid"]), "INTAKE_AFRONDEN", **fields)
    expect_status(response, HTTPStatus.OK, HTTPStatus.NO_CONTENT)
    return received_message(mailpit, registry, timeout=MAIL_TIMEOUT, to=str(body["ontvanger"]))


@pytest.mark.parametrize(
    ("ontvankelijk", "mailtemplate"),
    [
        pytest.param(
            True,
            "ZAAK_ONTVANKELIJK",
            id="ontvankelijk",
            # Not strict: an estate that edited its ZAAK_ONTVANKELIJK mailtemplate hides the defect.
            marks=pytest.mark.xfail(
                strict=False,
                raises=DefectSymptomError,
                reason="[zac-18] ZAC 5.9.1's default ZAAK_ONTVANKELIJK mailtemplate uses {zaaknummer} and "
                "{zaaktypenaam}, which ZAC does not fill in; not yet reported upstream",
            ),
        ),
        pytest.param(False, "ZAAK_NIET_ONTVANKELIJK", id="niet-ontvankelijk"),
    ],
)
@pytest.mark.scenario("""
    Given a new zaak in ZAC, in the intake
    When the behandelaar finishes the intake, ontvankelijk or not, with the mail of its mailtemplate
    Then the mail arrives, with the zaak's data filled in and no variable names
    And the zaak has the mail as a definitief, openbaar PDF/A
    And the zaak stays open only when ontvankelijk
""")
def test_intake_mail_arrives_and_is_kept_as_a_definitief_pdf(  # the zaak, its mail and Mailpit
    zac: requests.Session,
    urls: dict[str, str],
    zac_zaak: Callable[..., JsonObject],
    zac_mail: Callable[..., JsonObject],
    mailpit: ApiClient,
    registry: ResourceRegistry,
    ontvankelijk: bool,  # noqa: FBT001  # a parameter of the test
    mailtemplate: str,
) -> None:
    """INTAKE_AFRONDEN with restMailGegevens of the mailtemplate, as ZAC's intake afronden dialog sends it."""
    zaak = zac_zaak()
    message = _intake_mail(zac, urls["zac"], zaak, zac_mail, mailpit, registry, mailtemplate, ontvankelijk=ontvankelijk)
    stored = _stored_mail(zac, urls["zac"], zaak, message)
    assert (stored["status"], stored["vertrouwelijkheidaanduiding"]) == ("definitief", "OPENBAAR")
    assert read_zaak(zac, urls["zac"], str(zaak["uuid"]))["isOpen"] is ontvankelijk
    with symptom():
        assert "{" not in f"{message.get('Subject')}{message.get('HTML')}"


@pytest.mark.scenario("""
    Given a zaak in ZAC
    When the behandelaar sends a mail without choosing a vertrouwelijkheidaanduiding
    Then ZAC refuses it
""")
def test_email_needs_a_vertrouwelijkheidaanduiding(
    zac: requests.Session,
    urls: dict[str, str],
    zac_zaak: Callable[..., JsonObject],
    zac_mail: Callable[..., JsonObject],
) -> None:
    """E-mail versturen without vertrouwelijkheidaanduiding answers 400."""
    zaak = zac_zaak()
    body = zac_mail(zaak, vertrouwelijkheidaanduiding=None)
    expect_status(send_mail(zac, urls["zac"], zaak, body), HTTPStatus.BAD_REQUEST)


@pytest.mark.scenario("""
    Given a zaak in ZAC without an initiator
    When the behandelaar mails it with the zaaktype, the registratiedatum, the generic zaaktype omschrijving,
    And a zaakdata field and the initiator as variables in its text
    Then the mail has the zaak's values in their place
    And its salutation names no one
""")
def test_mail_fills_in_the_zaak_variables(
    zac: requests.Session,
    urls: dict[str, str],
    zac_zaak: Callable[..., JsonObject],
    zac_mail: Callable[..., JsonObject],
    openzaak: ApiClient,
    mailpit: ApiClient,
    registry: ResourceRegistry,
) -> None:
    """ZAAKTYPE_OMSCHRIJVING(_GENERIEK), ZAAK_REGISTRATIEDATUM and ZAAKDATA resolve; ZAAK_INITIATOR becomes empty."""
    zaak = zac_zaak()
    variables = (
        "{ZAAKTYPE_OMSCHRIJVING}|{ZAAK_REGISTRATIEDATUM}|{ZAAKTYPE_OMSCHRIJVING_GENERIEK}|{ZAAKDATA:zaaktypeUUID}"
    )
    body = zac_mail(zaak, body=f"<p>Beste {{ZAAK_INITIATOR}},</p><p>{variables}</p>")
    expect_status(send_mail(zac, urls["zac"], zaak, body), HTTPStatus.OK, HTTPStatus.NO_CONTENT)
    message = received_message(mailpit, registry, timeout=MAIL_TIMEOUT, to=str(body["ontvanger"]))
    zaaktype = section(zaak, "zaaktype")
    in_openzaak = openzaak.get(f"{urls['openzaak']}/{CATALOGI}/zaaktypen/{zaaktype['uuid']}")
    registratiedatum = date.fromisoformat(str(zaak["registratiedatum"]))
    values = (
        zaaktype["omschrijving"],
        f"{registratiedatum:%d-%m-%Y}",
        in_openzaak.get("omschrijvingGeneriek") or "",
        zaaktype["uuid"],
    )
    assert f"<p>Beste ,</p><p>{'|'.join(map(str, values))}</p>" in str(message.get("HTML"))


@pytest.mark.source(
    "PZW Sprint 82 PZ-13037",
    "A rechtspersoon initiator with only a KVK-nummer is recognised in a mailsjabloon (ZAC #7406).",
)
@pytest.mark.scenario("""
    Given a zaak whose initiator is a bedrijf known only by its KVK-nummer
    When the behandelaar sends a mail that names the initiator
    Then the mail names the bedrijf
""")
def test_mail_names_an_initiator_with_only_a_kvk_nummer(  # fixtures
    request: pytest.FixtureRequest,
    podiumd_env: Environment,
    zac: requests.Session,
    urls: dict[str, str],
    zac_zaak: Callable[..., JsonObject],
    zac_mail: Callable[..., JsonObject],
    mailpit: ApiClient,
    registry: ResourceRegistry,
) -> None:
    """{ZAAK_INITIATOR} is the name of a rechtspersoon initiator that has only a KVK-nummer."""
    expect_defect(
        request,
        podiumd_env,
        "zac",
        lambda version: version < NAMES_KVK_ONLY_INITIATOR,
        reason="[zac-47] ZAC before 5.11.0 leaves {ZAAK_INITIATOR} empty for a rechtspersoon with only a KVK-nummer;"
        " PZ-13037, fixed in ZAC 5.11.0 (#7406)",
    )
    zaak = zac_zaak()
    initiator = {"type": "RSIN", "kvkNummer": KVK_TEST_NUMMER}
    expect_status(wijzig_initiator(zac, urls["zac"], zaak, initiator, None), HTTPStatus.OK)
    body = zac_mail(zaak, body="<p>Beste {ZAAK_INITIATOR},</p>")
    expect_status(send_mail(zac, urls["zac"], zaak, body), HTTPStatus.OK, HTTPStatus.NO_CONTENT)
    message = received_message(mailpit, registry, timeout=MAIL_TIMEOUT, to=str(body["ontvanger"]))
    with symptom():
        assert f"<p>Beste {KVK_RECHTSVORMEN['bv'].naam},</p>" in str(message.get("HTML"))


@pytest.mark.source(
    INRICHTING_MANUAL, "Mailtemplates: a template of one's own that a zaaktype links can no longer be deleted."
)
@pytest.mark.source(
    "PZW Sprint 85 PZ-13560",
    "ZAC 5.14: Mailgegevens with geen mailtemplate for Zaak ontvankelijk, Ontvangstbevestiging and Algemene e-mail "
    "save, and ZAC then uses the default mailtemplate.",
)
@pytest.mark.requires("pabc", "cluster")
@pytest.mark.xdist_group("zac-eigen-zaaktype")
@pytest.mark.scenario("""
    Given a zaaktype whose zaakafhandelparameters link a mailtemplate of their own for the algemene e-mail
    When the behandelaar starts E-mail versturen on a zaak of that zaaktype
    Then ZAC offers that mailtemplate, and on a zaak of another zaaktype its default one
    When the behandelaar sends the mail of that mailtemplate
    Then the mail arrives with its onderwerp and text
    When the beheerder deletes the linked mailtemplate
    Then ZAC refuses it and keeps the mailtemplate
    When the beheerder saves geen mailtemplate for each mail
    Then ZAC saves it, refuses a koppeling without mailtemplate, and offers each mail's default mailtemplate
""")
def test_zaakafhandelparameters_choose_the_mailtemplate(  # fixtures
    request: pytest.FixtureRequest,
    zac: requests.Session,
    urls: dict[str, str],
    podiumd_env: Environment,
    zac_eigen_zaaktype: JsonObject,
    zac_eigen_zaak: Callable[[], JsonObject],
    zac_zaak: Callable[..., JsonObject],
    zac_mail: Callable[..., JsonObject],
    mailpit: ApiClient,
    registry: ResourceRegistry,
) -> None:
    """GET mailtemplates/<mail> gives the zaakafhandelparameters' mailtemplateKoppeling, else the default; a linked
    mailtemplate is not deleted."""
    expect_defect(
        request,
        podiumd_env,
        "zac",
        lambda version: version < LINKED_MAILTEMPLATE_REFUSED,
        reason="[zac-60] ZAC before 5.14.0 answers 500 to the delete of a linked mailtemplate (foreign key"
        " fk_id_mail_template) instead of a 4xx; fixed in ZAC 5.14.0 (#8133)",
    )
    zac_url = urls["zac"]
    template = zac_beheer.create_mailtemplate(zac, zac_url, registry)
    uuid = str(section(zac_eigen_zaaktype, "zaaktype")["uuid"])
    zac_beheer.link_mailtemplate(zac, zac_url, uuid, template, registry)
    zaak = zac_eigen_zaak()
    offered = zaak_mailtemplate(zac, zac_url, zaak, "ZAAK_ALGEMEEN")
    assert (offered or {}).get("id") == template["id"]
    elsewhere = zaak_mailtemplate(zac, zac_url, zac_zaak(), "ZAAK_ALGEMEEN")
    assert (elsewhere or {}).get("id") != template["id"]

    body = zac_mail(zaak, onderwerp=template["onderwerp"], body=template["body"])
    expect_status(send_mail(zac, zac_url, zaak, body), HTTPStatus.OK, HTTPStatus.NO_CONTENT)
    message = received_message(mailpit, registry, timeout=MAIL_TIMEOUT, to=str(body["ontvanger"]))
    assert message.get("Subject") == f"podiumd-tests {zaak['identificatie']}"
    assert str(template["body"]) in str(message.get("HTML"))

    response = zac.delete(f"{zac_url}{zac_beheer.MAILTEMPLATES}/{template['id']}")
    assert zac_beheer.mailtemplate(zac, zac_url, template).status_code == HTTPStatus.OK, describe(response)
    with symptom():
        assert not is_server_error(response), describe(response)

    if is_older_than(podiumd_env, "zac", GEEN_MAILTEMPLATE):
        return
    geen = change_zaakafhandelparameters(zac, zac_url, uuid, registry, **{zac_beheer.KOPPELINGEN: []})
    zonder = put_zaakafhandelparameters(zac, zac_url, {**geen, zac_beheer.KOPPELINGEN: [{}]})
    assert zonder.status_code == HTTPStatus.BAD_REQUEST, describe(zonder)
    for mail in GEEN_MAILTEMPLATE_MAILS:
        assert (zaak_mailtemplate(zac, zac_url, zaak, mail) or {}).get("defaultMailtemplate") is True, mail
