"""Chain: Open Inwoner with Open Klant 2 as klantensysteem: questions, a profile e-mail address.

Ported from TA interaction 181 and 182 and regression 108, 109 and 179. Open Inwoner reaches Open
Klant with its own token (wiring W6); the contact flow sends questions to the KCC actor (W8).
"""

from __future__ import annotations

import itertools
import re

from datetime import datetime
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from playwright.sync_api import expect

from podiumd_tests import openinwoner as oi
from podiumd_tests.auth.keycloak_admin import user_email
from podiumd_tests.bootstrap.openinwoner import OPENKLANT2_CONFIG
from podiumd_tests.bootstrap.steps import BEDRIJF
from podiumd_tests.bootstrap.steps import INWONER
from podiumd_tests.bootstrap.steps import ITA_GROEP
from podiumd_tests.bootstrap.steps import KCC
from podiumd_tests.ita import answer_body
from podiumd_tests.ita import register_contactmoment
from podiumd_tests.json_data import entries
from podiumd_tests.json_data import section
from podiumd_tests.kcc import ita_detail_text
from podiumd_tests.kcc import kcc_login
from podiumd_tests.kcc import kiss_contactverzoeken
from podiumd_tests.kcc import kiss_partijen
from podiumd_tests.mailpit import forget_mails
from podiumd_tests.mailpit import quoted
from podiumd_tests.responses import expect_status
from podiumd_tests.seed import openklant as openklant_seed
from podiumd_tests.seed.objecten import clean_up_logboek
from podiumd_tests.seed.objecten import objecttype_url
from podiumd_tests.sources import regressietestscript
from podiumd_tests.wait import wait_until
from podiumd_tests.workloads import is_older_than
from podiumd_tests.workloads import solo_changed

if TYPE_CHECKING:
    from collections.abc import Callable

    import requests

    from playwright.sync_api import Locator
    from playwright.sync_api import Page

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.openzaak import ZaaktypeParts
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [
    pytest.mark.integration,
    pytest.mark.flow("portaal-vragen"),
    pytest.mark.ui,
    pytest.mark.core,
    pytest.mark.requires("openinwoner", "openklant", "keycloak"),
    # One inwoner asks every question: a list loaded in one test misses another's question meanwhile.
    pytest.mark.xdist_group("openinwoner-vragen"),
]

SUBJECT = "Algemene vraag"
# Open Inwoner's logins (W1), pages (W5) and Open Klant with the contact flow (W6, W8).
PORTAL_WIRING = ("openinwoner-oidc-mock", "openinwoner-cms-pages", "openinwoner-openklant")
# The kanaal of the KCC's answer, another than the question's.
ANSWER_KANAAL = "telefoon"
# The login attribute that identifies the partij of an inwoner or company in Open Klant.
PARTIJ_KEY = {"inwoner": "bsn", "bedrijf": "vestigingsnummer"}
# PodiumD 3.3.0 showed at most 25 questions.
MANY_QUESTIONS = 26
# Replies to this many questions take one worker about 3 s to look up, three times Open Inwoner's shortest budget.
INCOMPLETE_QUESTIONS = 40


def clean_up_question(podiumd_env: Environment, openklant: ApiClient, registry: ResourceRegistry, vraag: str) -> None:
    """Delete, at cleanup, the question's klantcontacten and the copy Open Inwoner mails to the contact address."""
    openklant_seed.clean_up_klantcontacten(openklant, registry, SUBJECT, vraag)
    forget_mails(podiumd_env, registry, quoted(vraag))


def question_in_open_klant(openklant: ApiClient, vraag: str) -> JsonObject:
    """The klantcontact Open Inwoner makes for the question, once it is there."""
    found = wait_until(
        lambda: openklant_seed.klantcontacten_about(openklant, SUBJECT, vraag),
        timeout=30,
        description=f"klantcontact {vraag}",
    )
    return found[0]


def asked_by(openklant: ApiClient, vraag: str) -> set[str]:
    """URLs of the partijen the question's klantcontact names as betrokkenen."""
    betrokkenen = openklant_seed.expanded(
        openklant, str(question_in_open_klant(openklant, vraag)["url"]), "hadBetrokkenen"
    )
    return {str(section(b, "wasPartij").get("url")) for b in betrokkenen}


def ask_in_mijn_vragen(page: Page, podiumd_env: Environment, vraag: str) -> Locator:
    """Log the inwoner in, ask the question in Mijn vragen; its card in the reloaded list."""
    mijn_vragen = podiumd_env.profile.urls["openinwoner"] + oi.MIJN_VRAGEN
    oi.portal_login(page, podiumd_env, "digid", INWONER, oi.MIJN_VRAGEN)
    page.locator('select[name="subject"]').select_option(label=SUBJECT)
    page.locator('textarea[name="question"]').fill(vraag)
    email = page.locator('form:has(textarea[name="question"]) input[name="email"]')
    if email.count():
        email.first.fill(user_email(INWONER.username))
    page.locator("#submit_question").click()
    expect(page.get_by_text("Vraag verstuurd", exact=False).or_(page.locator(".notification")).first).to_be_visible()
    # The list does not refresh after submitting.
    page.goto(mijn_vragen)
    card = page.locator(".card", has_text=vraag)
    expect(card).to_be_visible()
    return card


@pytest.mark.tc("OI-028", "OI-031", "OI-033")
@pytest.mark.source(
    "TA interaction/182-keten-contactformulier-mijn-vragen.spec.ts",
    "An inwoner asks a question through the portal's contact form and sees it in Mijn vragen.",
)
@pytest.mark.source(
    oi.OI_MANUAL,
    "9.1.2: a question becomes a klantcontact on the Mijn vragen kanaal, with an interne taak for the Mijn vragen"
    " actor.",
)
@pytest.mark.scenario("""
    Given an inwoner is logged in to Open Inwoner with DigiD
    When the inwoner asks a question in Mijn vragen
    Then Mijn vragen lists the question as unanswered
    And Open Klant has the question as a klantcontact of the inwoner, on the portal's kanaal for questions
    And its interne taak is assigned to the actor the portal gives questions to
""")
def test_question_shows_in_mijn_vragen(
    page: Page,
    podiumd_env: Environment,
    openklant: ApiClient,
    registry: ResourceRegistry,
    need_bootstrap: Callable[..., None],
) -> None:
    """A question asked in Mijn vragen becomes a klantcontact with a taak in Open Klant, listed unanswered (TA int-182)."""
    need_bootstrap(INWONER.name, *PORTAL_WIRING)
    vraag = registry.tagged("vraag")
    clean_up_question(podiumd_env, openklant, registry, vraag)
    card = ask_in_mijn_vragen(page, podiumd_env, vraag)
    expect(card).to_contain_text("Onbeantwoord")
    bsn = INWONER.attributes["bsn"][0]
    assert asked_by(openklant, vraag) & set(openklant_seed.partijen_of(openklant, bsn)), (
        "the question is not the inwoner's"
    )
    settings = oi.openklant_settings(podiumd_env, "mijn_vragen_kanaal", "mijn_vragen_actor")
    question = question_in_open_klant(openklant, vraag)
    assert question["kanaal"] == settings["mijn_vragen_kanaal"]
    taken = openklant_seed.expanded(openklant, str(question["url"]), "leiddeTotInterneTaken")
    actoren = [[str(actor.get("uuid")) for actor in entries(taak.get("toegewezenAanActoren"))] for taak in taken]
    assert actoren == [[settings["mijn_vragen_actor"]]]


@pytest.mark.tc("OI-074")
@pytest.mark.source(
    "TA regression/109-portaal-vraag-stellen-bedrijf.spec.ts",
    "A company logged in with eHerkenning can ask the gemeente a question through the portal's contact form.",
)
@pytest.mark.source(
    "TA regression/108-probe-contactform.spec.ts", "Probes the portal's contact form page for a logged-in user."
)
@pytest.mark.scenario("""
    Given a company is logged in to Open Inwoner with eHerkenning
    When the company sends a question with the contact form
    Then Open Klant has the question as a klantcontact of the company's vestiging
""")
def test_company_question_reaches_open_klant(
    page: Page,
    podiumd_env: Environment,
    openklant: ApiClient,
    registry: ResourceRegistry,
    need_bootstrap: Callable[..., None],
) -> None:
    """After an eHerkenning login, the contact form sends the question to Open Klant as the vestiging's (TA reg-108, reg-109)."""
    need_bootstrap(BEDRIJF.name, *PORTAL_WIRING)
    vestiging = BEDRIJF.attributes["vestigingsnummer"][0]
    vraag = registry.tagged("bedrijfsvraag")
    clean_up_question(podiumd_env, openklant, registry, vraag)
    oi.portal_login(page, podiumd_env, "eherkenning", BEDRIJF, "/contactformulier/")
    form = page.locator("#contactmoment-form")
    form.locator('select[name="subject"]').select_option(label=SUBJECT)
    form.locator('textarea[name="question"]').fill(vraag)
    form.get_by_role("button", name="Verzenden").click()
    assert asked_by(openklant, vraag) & set(openklant_seed.partijen_of(openklant, vestiging)), (
        "the question is not the vestiging's"
    )


@pytest.mark.tc("OI-038", "OI-079")
@pytest.mark.source(
    "draaiboek OI-038, OI-079",
    "A user can submit a contact request anonymously (not logged in); it is registered in the source system.",
)
@pytest.mark.scenario("""
    Given an inwoner who is not logged in to Open Inwoner
    When the inwoner sends a question with the contact form, with a name and e-mail address
    Then Open Klant has the question with that name and e-mail address
    And the question is linked to no partij
""")
def test_anonymous_question_reaches_open_klant(
    page: Page,
    podiumd_env: Environment,
    openklant: ApiClient,
    registry: ResourceRegistry,
    need_bootstrap: Callable[..., None],
) -> None:
    """Without a login, the contact form sends the question to Open Klant with the name and e-mail address, no partij."""
    need_bootstrap("openinwoner-cms-pages", "openinwoner-openklant")
    vraag = registry.tagged("anonieme-vraag")
    adres = f"{vraag}@example.invalid"
    clean_up_question(podiumd_env, openklant, registry, vraag)
    oi.ask_anonymously(page, podiumd_env, SUBJECT, vraag, adres)
    betrokkene = openklant_seed.expanded(
        openklant, str(question_in_open_klant(openklant, vraag)["url"]), "hadBetrokkenen"
    )[0]
    assert betrokkene["wasPartij"] is None, "an anonymous question is linked to a partij"
    assert betrokkene["volledigeNaam"] == "Anoniem Test"
    assert [openklant.get(str(a["url"]))["adres"] for a in entries(betrokkene["digitaleAdressen"])] == [adres]


def _logged_in_with_questions(
    page: Page,
    podiumd_env: Environment,
    openklant: ApiClient,
    registry: ResourceRegistry,
    who: str,
    tag: str,
    count: int,
) -> set[str]:
    """Log the inwoner or company in and give its partij count questions in Open Klant; their texts."""
    identity, method = oi.LOGINS[who]
    oi.portal_login(page, podiumd_env, method, identity, oi.MIJN_VRAGEN)
    partijen = openklant_seed.partijen_of(openklant, identity.attributes[PARTIJ_KEY[who]][0])
    assert len(partijen) == 1, f"{who} has {len(partijen)} partijen in Open Klant"
    partij = {"uuid": partijen[0].rsplit("/", 1)[-1]}
    for number in range(count):
        question = openklant_seed.make_klantcontact(
            openklant, registry, kanaal="contactformulier", onderwerp=SUBJECT, inhoud=f"{tag}-{number}"
        )
        openklant_seed.make_betrokkene(openklant, registry, question, partij)
    oi.forget_questions(podiumd_env, partij["uuid"])
    return {f"{tag}-{number}" for number in range(count)}


@pytest.mark.tc("OI-040", "OI-050", "OI-081")
@pytest.mark.parametrize("who", ["bedrijf", "inwoner"])
@pytest.mark.source(
    "draaiboek OI-040, OI-081", "Since PodiumD 3.3.0: more than 25 contactmomenten are shown correctly."
)
@pytest.mark.source(
    oi.PORTAAL,
    "nav PodiumD v3.3.0: meer dan 25 contactmomenten worden correct weergegeven (Contacten van bedrijf inzien)",
)
@pytest.mark.scenario("""
    Given an inwoner or a company's vestiging with 26 questions in Open Klant
    When the inwoner or company pages through Mijn vragen in Open Inwoner
    Then every one of the 26 questions is listed
""")
def test_mijn_vragen_shows_more_than_one_page_of_questions(  # fixtures and a parameter
    page: Page,
    podiumd_env: Environment,
    openklant: ApiClient,
    registry: ResourceRegistry,
    need_bootstrap: Callable[..., None],
    who: str,
) -> None:
    """Mijn vragen lists every question of the inwoner or vestiging, also beyond the 25th."""
    need_bootstrap(oi.LOGINS[who][0].name, *PORTAL_WIRING)
    mijn_vragen = podiumd_env.profile.urls["openinwoner"] + oi.MIJN_VRAGEN
    tag = registry.tagged("veel-vragen")
    expected = _logged_in_with_questions(page, podiumd_env, openklant, registry, who, tag, MANY_QUESTIONS)

    def walk() -> set[str]:
        """The tagged questions on all pages; 9 per page, and a page number past the last answers 404."""
        shown: set[str] = set()
        for number in itertools.count(1):
            response = page.goto(f"{mijn_vragen}?page={number}")
            if response and response.status == HTTPStatus.NOT_FOUND:
                break
            cards = " ".join(page.locator(".card", has_text=tag).all_inner_texts())
            shown.update(re.findall(rf"{re.escape(tag)}-\d+", cards))
        assert shown == expected, f"missing {sorted(expected - shown)}"
        return shown

    # Other tests add and delete questions of this inwoner meanwhile; that shifts the pages during a walk.
    wait_until(walk, timeout=60, description=f"every {tag} question in Mijn vragen")


@pytest.mark.destructive
@pytest.mark.requires("cluster")
@pytest.mark.source(
    oi.OI_TESTSCRIPT,
    "F5 Laat het ophalen van een of meer reacties binnen een gesprek mislukken. Open 'Mijn vragen'. De lijst toont"
    " een melding dat het overzicht onvolledig is.",
)
@pytest.mark.scenario("""
    Given an inwoner with 40 questions in Open Klant
    And Open Inwoner may look the replies to questions up for 1 second only
    When the inwoner opens Mijn vragen
    Then the page warns that not all questions could be fetched, and offers to try again
""")
def test_mijn_vragen_warns_when_replies_are_missing(
    page: Page,
    podiumd_env: Environment,
    openklant: ApiClient,
    registry: ResourceRegistry,
    need_bootstrap: Callable[..., None],
) -> None:
    """Mijn vragen warns that the overview is incomplete when looking the replies up runs out of time."""
    need_bootstrap(INWONER.name, *PORTAL_WIRING)
    mijn_vragen = podiumd_env.profile.urls["openinwoner"] + oi.MIJN_VRAGEN
    tag = registry.tagged("onvolledig")
    _logged_in_with_questions(page, podiumd_env, openklant, registry, "inwoner", tag, INCOMPLETE_QUESTIONS)
    warning = page.locator(".notification", has_text="Niet alle vragen konden worden opgehaald")

    def is_warned() -> bool:
        # Each Open Inwoner process caches its configuration for 5 s; an incomplete overview is not cached.
        page.goto(mijn_vragen)
        return warning.count() > 0

    # One worker for at most 1 s, where the replies of INCOMPLETE_QUESTIONS take about 3 s.
    fields: dict[str, object] = {"vragen_fetch_timeout": 1, "vragen_num_workers": 1}
    with solo_changed(podiumd_env.kube, podiumd_env.deployment_for("openinwoner"), OPENKLANT2_CONFIG, fields):
        wait_until(is_warned, timeout=30, description="the incomplete-overview warning in Mijn vragen")
        expect(warning.get_by_text("Opnieuw proberen")).to_be_visible()


def _taak_of_kcc_groep(
    podiumd_env: Environment,
    openklant: ApiClient,
    objecten: ApiClient,
    registry: ResourceRegistry,
    question: JsonObject,
) -> JsonObject:
    """The question's taak, also assigned to the KCC user's groep: ITA shows a detail only to an assigned groep."""
    taak = openklant_seed.expanded(openklant, str(question["url"]), "leiddeTotInterneTaken")[0]
    clean_up_logboek(objecten, registry, objecttype_url(podiumd_env, "Activiteitenlog"), str(taak["uuid"]))
    groep = openklant_seed.make_actor(openklant, registry, "organisatorische_eenheid", ITA_GROEP, "grp")
    openklant.patch(
        str(taak["url"]), {"toegewezenAanActoren": [*entries(taak["toegewezenAanActoren"]), {"uuid": groep["uuid"]}]}
    )
    return taak


def _answer(
    ita: requests.Session,
    ita_url: str,
    openklant: ApiClient,
    registry: ResourceRegistry,
    question: JsonObject,
    taak: JsonObject,
    antwoorden: list[str],
    kanaal: str,
    *,
    close: bool,
) -> str:
    """Answer the question in ITA on a kanaal once per antwoord, the last closing its taak or not; the inwoner's partij."""
    betrokkene = openklant_seed.expanded(openklant, str(question["url"]), "hadBetrokkenen")[0]
    partij = str(section(betrokkene, "wasPartij")["uuid"])
    for number, antwoord in enumerate(antwoorden, start=1):
        openklant_seed.clean_up_klantcontacten(openklant, registry, antwoord)
        body = openklant_seed.klantcontact_body(
            registry, kanaal=kanaal, onderwerp=antwoord, inhoud=f"Antwoord {antwoord}"
        )
        # ITA links the answer to this partij; Mijn vragen lists only klantcontacten of the inwoner's partij.
        last = number == len(antwoorden)
        register_contactmoment(ita, ita_url, answer_body(taak, body, partij), close=close and last)
    return partij


def _expect_answered(page: Page, podiumd_env: Environment, vraag: str, antwoorden: list[str], status: str) -> None:
    """Mijn vragen shows the question with the status (a regex), and its page every answer."""
    page.context.clear_cookies()
    oi.portal_login(page, podiumd_env, "digid", INWONER, oi.MIJN_VRAGEN)
    card = page.locator(".card", has_text=vraag)
    expect(card).to_contain_text(re.compile(status))
    if "Afgehandeld" not in status:
        expect(card).not_to_contain_text("Afgehandeld")
    card.locator("a").first.click()
    for antwoord in antwoorden:
        expect(page.locator("main")).to_contain_text(f"Antwoord {antwoord}")


def _kcc_finds_question(
    page: Page, podiumd_env: Environment, vraag: str, taak: JsonObject
) -> tuple[requests.Session, str]:
    """KISS lists the taak among the inwoner's contactverzoeken and ITA shows the question; ITA's session and URL."""
    page.context.clear_cookies()
    kiss, kiss_url = kcc_login(page, podiumd_env, "kiss"), podiumd_env.profile.urls["kiss"]
    klanten = kiss_partijen(kiss, kiss_url, {"bsn": INWONER.attributes["bsn"][0]})
    assert [taak["uuid"] in kiss_contactverzoeken(kiss, kiss_url, klant) for klant in klanten] == [True]
    page.context.clear_cookies()
    ita = kcc_login(page, podiumd_env, "ita")
    ita_url = podiumd_env.profile.urls["ita"]
    assert vraag in ita_detail_text(ita, ita_url, taak)
    return ita, ita_url


@pytest.mark.parametrize("close", [True, False], ids=["closed", "open"])
@pytest.mark.tc("ITA-030", "ITA-031", "ITA-032", "OI-050")
@pytest.mark.requires("ita", "objecten", "kiss")
@pytest.mark.source(
    "draaiboek ITA-030",
    "A contact request submitted through the portal shows all recorded information on its detail page in ITA.",
)
@pytest.mark.source(
    "TA interaction/181-keten-ita-contactmoment-portaal-beantwoord.spec.ts",
    "A contactmoment the KCC registers in ITA shows the inwoner's question as answered, with the answer, in Mijn vragen.",
)
@pytest.mark.source(
    oi.OI_MANUAL, "9.1.2: Mijn vragen fetches questions and answers of every kanaal, not only the Mijn vragen kanaal."
)
@pytest.mark.source(
    "upstream klantinteractie-servicesysteem/KISS-frontend docs/decision-record/contactverzoeken.md",
    "A klantcontact with an interne taak is a contactverzoek, listed on the klant's Contactverzoeken tab.",
)
@pytest.mark.source(
    regressietestscript("ITA"),
    "A contactmoment in ITA without closing answers the portal's contactverzoek: the portal shows it answered.",
)
@pytest.mark.source(oi.OI_TESTSCRIPT, "F2 Open een vraag met meerdere antwoorden.")
@pytest.mark.source(
    oi.OI_TESTSCRIPT, "F3 Verwerk alle interne taken van een vraag. Controleer de status vóór en na de laatste taak."
)
@pytest.mark.scenario("""
    Given an inwoner asked a question in Mijn vragen, with a second interne taak when it is to be closed
    And the question's taak is assigned to the KCC medewerker's groep
    When the KCC medewerker looks the inwoner up by BSN in KISS
    Then KISS lists the question among the inwoner's contactverzoeken
    When the KCC medewerker opens it in ITA
    Then its detail page shows the question's text
    When the KCC medewerker answers it twice by telephone in ITA, the second time closing the taak or not
    Then Mijn vragen shows the question as answered, not afgehandeld, and its detail every answer
    And the taak stays open in Open Klant unless closed
    When the second interne taak is verwerkt too
    Then Mijn vragen shows the question as afgehandeld
""")
def test_question_answered_in_ita_shows_as_answered(  # fixtures and a parameter
    page: Page,
    podiumd_env: Environment,
    openklant: ApiClient,
    objecten: ApiClient,
    registry: ResourceRegistry,
    need_bootstrap: Callable[..., None],
    close: bool,  # noqa: FBT001  # a parameter
) -> None:
    """KISS lists an inwoner's question; the KCC user sees it in ITA and answers it; Mijn vragen shows the answer."""
    need_bootstrap(INWONER.name, KCC.name, "openklant-actor-kcc", "objecten-medewerker-kcc", *PORTAL_WIRING)
    case, status = ("gesloten", "verwerkt") if close else ("open", "te_verwerken")
    vraag = registry.tagged(f"ita-vraag-{case}")
    clean_up_question(podiumd_env, openklant, registry, vraag)
    ask_in_mijn_vragen(page, podiumd_env, vraag)
    question = question_in_open_klant(openklant, vraag)
    taak = _taak_of_kcc_groep(podiumd_env, openklant, objecten, registry, question)
    # A closed question is afgehandeld only once all its interne taken are verwerkt.
    tweede = openklant_seed.make_internetaak(openklant, registry, question, []) if close else None
    antwoorden = [registry.tagged(f"ita-antwoord-{case}-{number}") for number in (1, 2)]
    ita, ita_url = _kcc_finds_question(page, podiumd_env, vraag, taak)
    # Open Inwoner before 2.5.0 lists only klantcontacten on its Mijn vragen kanaal and knows no Afgehandeld.
    older = is_older_than(podiumd_env, "openinwoner", (2, 5, 0))
    kanaal = question["kanaal"] if older else ANSWER_KANAAL
    partij = _answer(ita, ita_url, openklant, registry, question, taak, antwoorden, str(kanaal), close=close)
    oi.forget_questions(podiumd_env, partij)
    _expect_answered(page, podiumd_env, vraag, antwoorden, "Beantwoord")
    assert openklant.get(str(taak["url"]))["status"] == status
    if tweede:
        openklant_seed.close_internetaak(openklant, tweede)
        oi.forget_questions(podiumd_env, partij)
        _expect_answered(page, podiumd_env, vraag, antwoorden, "Beantwoord|Afgehandeld" if older else "Afgehandeld")


def _ask_on_zaak(
    page: Page,
    podiumd_env: Environment,
    openklant: ApiClient,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    parts: ZaaktypeParts,
    vraag: str,
) -> JsonObject:
    """Log the inwoner in, ask the question on a new zaak's status page; its klantcontact in Open Klant."""
    zaak = oi.portal_zaak(openzaak, registry, parts)
    openklant_seed.clean_up_object_klantcontacten(openklant, registry, str(zaak["uuid"]))
    oi.open_zaak_status(page, podiumd_env, zaak)
    oi.ask_about_zaak(page, vraag)
    found = wait_until(
        lambda: openklant_seed.object_klantcontacten(openklant, str(zaak["uuid"])),
        timeout=30,
        description=f"klantcontact about zaak {zaak['uuid']}",
    )
    return openklant.get(found[0])


@pytest.mark.tc("OI-031", "OI-035", "ZAC-067")
@pytest.mark.requires("zac", "openzaak")
@pytest.mark.parametrize("where", ["mijn-vragen", "zaak"])
@pytest.mark.source("draaiboek ZAC-067", "The portal can submit contact requests, and they arrive in ZAC.")
@pytest.mark.source(
    oi.PORTAAL,
    "Een burger kan een vraag stellen naar aanleiding van een zaak: contactverzoek in het bronsysteem (ZAC),"
    " gerelateerd aan de zaak",
)
@pytest.mark.scenario("""
    Given an inwoner is logged in to Open Inwoner with DigiD
    When the inwoner asks a question in Mijn vragen or on a zaak in Mijn zaken
    Then ZAC lists the question among the inwoner's contactmomenten
""")
def test_question_from_the_portal_shows_in_zac(  # fixtures and a parameter
    page: Page,
    podiumd_env: Environment,
    openklant: ApiClient,
    openzaak: ApiClient,
    zac: requests.Session,
    registry: ResourceRegistry,
    parts: ZaaktypeParts,
    need_bootstrap: Callable[..., None],
    where: str,
) -> None:
    """A question the inwoner asks in Mijn vragen or on a zaak is among the inwoner's contactmomenten in ZAC.

    ZAC shows a klantcontact's onderwerp as its text, and pages over partijen, not contactmomenten:
    the inwoner's one partij is page 0.
    """
    need_bootstrap(INWONER.name, *PORTAL_WIRING, *oi.MIJN_ZAKEN_WIRING, "openinwoner-zaaktype-config")
    vraag = registry.tagged(f"zac-vraag-{where}")
    if where == "zaak":
        question = _ask_on_zaak(page, podiumd_env, openklant, openzaak, registry, parts, vraag)
    else:
        clean_up_question(podiumd_env, openklant, registry, vraag)
        ask_in_mijn_vragen(page, podiumd_env, vraag)
        question = question_in_open_klant(openklant, vraag)
    # ZAC shows no inhoud: the question's klantcontact is the one with its onderwerp and plaatsgevondenOp.
    asked = datetime.fromisoformat(str(question["plaatsgevondenOp"]))
    query = {"bsn": INWONER.attributes["bsn"][0], "page": 0}
    found = zac.put(f"{podiumd_env.profile.urls['zac']}/rest/klanten/contactmomenten", json=query)
    contactmomenten = entries(expect_status(found, HTTPStatus.OK).json()["resultaten"])
    assert any(
        c.get("tekst") == question["onderwerp"] and datetime.fromisoformat(str(c["registratiedatum"])) == asked
        for c in contactmomenten
    ), f"no question {question['onderwerp']!r} of {asked:%H:%M:%S.%f} among {contactmomenten}"
