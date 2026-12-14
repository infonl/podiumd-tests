"""Continuity: a stopped component answers no more, the others stay up and keep working, and it comes back.

Ported from TA regression 89, 124 and 144; the draaiboek's Continuïteit sheet. Each test scales a
component's main deployment to 0 and restores it afterwards.
"""

from __future__ import annotations

import time

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from playwright.sync_api import expect

from podiumd_tests import grafana as monitoring
from podiumd_tests import inway
from podiumd_tests import ita as ita_calls
from podiumd_tests import kcc
from podiumd_tests import mailpit as mails
from podiumd_tests import openformulieren as forms
from podiumd_tests import openinwoner as portal
from podiumd_tests import workloads
from podiumd_tests import zac as zac_app
from podiumd_tests import zac_bag
from podiumd_tests import zac_productaanvraag as aanvragen
from podiumd_tests.basisregistraties import BAG_DAM
from podiumd_tests.basisregistraties import EREBOS
from podiumd_tests.bootstrap.names import TEST_FORM
from podiumd_tests.bootstrap.steps import KCC
from podiumd_tests.components import COMPONENTS
from podiumd_tests.defects import DefectSymptomError
from podiumd_tests.defects import symptom
from podiumd_tests.pytest_plugin import requiring
from podiumd_tests.responses import UnexpectedStatusError
from podiumd_tests.responses import describe
from podiumd_tests.responses import expect_status
from podiumd_tests.responses import is_root_answering
from podiumd_tests.responses import is_server_error
from podiumd_tests.seed import openklant as klanten
from podiumd_tests.seed.objecten import clean_up_logboek
from podiumd_tests.seed.objecten import make_productaanvraag
from podiumd_tests.seed.objecten import objecttype_url
from podiumd_tests.seed.openzaak import make_zaak
from podiumd_tests.sources import CONTINUITEIT
from podiumd_tests.wait import wait_until
from podiumd_tests.zac_betrokkenen import make_person_initiator

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    import requests

    from playwright.sync_api import Page

    from podiumd_tests.bootstrap.keycloak import KeycloakUser
    from podiumd_tests.capabilities import Capabilities
    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.credentials import SecretResolver
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.openzaak import ZaaktypeParts
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [pytest.mark.integration, pytest.mark.destructive, pytest.mark.requires("cluster")]

INWONER, _ = portal.LOGINS["inwoner"]

REGISTRATION_TIMEOUT = 90
# ZAC's call to a down Open Klant: on Cilium the zero-endpoint Service black-holes the connection, so ZAC
# answers 500 only after its own upstream timeout, longer than the session's default 15 s.
DOWN_COMPONENT_TIMEOUT = 60
# The subject of the contact form questions (bootstrap openinwoner-openklant).
QUESTION_SUBJECT = "Algemene vraag"
# Open Inwoner's Mijn zaken retries its fetch of the zaken before it shows the failure.
FETCH_RETRY_TIMEOUT_MS = 180_000
# Time a failed mail gets to be sent again after the outage.
RETRY_TIMEOUT = 8 * 60
# Prometheus scrapes kube-state-metrics every 30 s.
SCRAPE_TIMEOUT = 120
# Open Formulieren retries a failed registration every 5 minutes.
REGISTRATION_RETRY_TIMEOUT = 12 * 60
# The inway reads the consumer list again once OpenBao answers.
INWAY_TIMEOUT = 60
STOPPED = ("openzaak", "openformulieren", "openklant", "opennotificaties", "openinwoner", "ita", "kiss", "zac", "omc")


@pytest.mark.parametrize("component", [requiring(c, c) for c in STOPPED])
@pytest.mark.tc("CONT-003", "CONT-004", "CONT-007", "CONT-012", "CONT-016", "CONT-020")
@pytest.mark.source(
    "TA regression/124-cluster-pod-recovery-multi.spec.ts",
    "Validates per component that it is reachable, fails while scaled to 0, and recovers once scaled back up.",
)
@pytest.mark.source(
    "TA regression/144-continuiteit-component-stop.spec.ts",
    "Really stops a component, checks how the other services behave, and starts it again.",
)
@pytest.mark.source(
    "TA regression/89-cluster-pod-recovery.spec.ts",
    "Validates that scaling a deployment to 0 stops its pod, scaling back up starts it, and the service is reachable again.",
)
@pytest.mark.source(CONTINUITEIT, "In de monitoring is zichtbaar welke component niet beschikbaar is.")
@pytest.mark.scenario("""
    Given the other components of the environment answer
    When a component is stopped
    Then the stopped component answers no more
    And every other component still answers
    And Prometheus shows it without available replicas, where Prometheus collects kube-state-metrics
    And the component answers again once it is started
""")
def test_stopped_component_harms_no_other(  # fixtures
    http: requests.Session,
    urls: dict[str, str],
    podiumd_env: Environment,
    caps: Capabilities,
    credentials: SecretResolver,
    component: str,
) -> None:
    """While the component is stopped its root fails, every other root answers and Prometheus shows 0 replicas."""
    others = [
        c
        for c in sorted(urls)
        if c != component and c in COMPONENTS and is_root_answering(http, urls[c], workloads.ROOT_TIMEOUT)
    ]
    grafana = monitoring.connected_grafana(http, urls["grafana"], credentials) if "grafana" in caps.present else None
    namespace, deployment = podiumd_env.profile.kube.namespace, podiumd_env.deployment_for(component)
    with workloads.component_down(podiumd_env, http, component):
        assert [c for c in others if not is_root_answering(http, urls[c], workloads.ROOT_TIMEOUT)] == []
        if grafana is not None and monitoring.available_replicas(grafana, namespace, deployment) is not None:
            wait_until(
                lambda: monitoring.available_replicas(grafana, namespace, deployment) == 0,
                timeout=SCRAPE_TIMEOUT,
                description=f"Prometheus shows {deployment} without available replicas",
            )


@pytest.mark.tc("CONT-048", "CONT-049")
@pytest.mark.requires("frankgateway", "openzaak", "openinwoner", "openformulieren", "zac", "keycloak")
@pytest.mark.source(
    "podiumd-tests", "Checks that a Frank!Gateway outway outage does not cascade: the apps' roots still answer."
)
@pytest.mark.source(
    CONTINUITEIT,
    "BAG niet beschikbaar, ZAC: zaken zonder BAG-koppeling werken ongestoord, een BAG-object geeft een storingsmelding.",
)
@pytest.mark.source(
    CONTINUITEIT,
    "BAG niet beschikbaar, Formulier: formulieren zonder locatieveld werken, er kan een zaak aangemaakt worden.",
)
@pytest.mark.scenario("""
    Given the apps of the environment answer
    When the Frank!Gateway outway, and with it the BAG, is stopped
    Then every app still answers
    And ZAC starts and opens a zaak without BAG object, but fails to look up a BAG adres
    And an anonymous form without location field becomes a zaak
""")
def test_frankgateway_outage_does_not_cascade(  # fixtures
    http: requests.Session,
    urls: dict[str, str],
    podiumd_env: Environment,
    zac: requests.Session,
    zac_zaak: Callable[..., JsonObject],
    openzaak: ApiClient,
    registry: ResourceRegistry,
    need_bootstrap: Callable[..., None],
) -> None:
    """While the Frank!Gateway outway is down the apps answer, ZAC and a form make zaken, a BAG lookup fails.

    The outway has no public host; the suite reaches it through a port-forward that a pod replacement breaks, so
    the outway's own recovery is confirmed by the rollout (scaled), not by re-reading its URL. The apps route
    BRP/KvK/BAG through the outway, but their roots do not depend on it.
    """
    need_bootstrap(*forms.KLACHT_STEPS)
    apps = [
        c
        for c in sorted(urls)
        if c in COMPONENTS and c != "frankgateway" and is_root_answering(http, urls[c], workloads.ROOT_TIMEOUT)
    ]
    with workloads.scaled(podiumd_env.kube, f"deployment/{podiumd_env.deployment_for('frankgateway')}", 0):
        assert [c for c in apps if not is_root_answering(http, urls[c], workloads.ROOT_TIMEOUT)] == []
        zaak = zac_zaak()
        assert zac_app.read_zaak(zac, urls["zac"], str(zaak["uuid"]))["identificatie"] == zaak["identificatie"]
        with pytest.raises(UnexpectedStatusError):
            zac_bag.bag_object(zac, urls["zac"], "ADRES", BAG_DAM)
        klacht_becomes_a_zaak(podiumd_env, openzaak, registry)


@pytest.mark.requires("inway")
@pytest.mark.source(
    "upstream Dimpact-Samenwerking/helm-charts charts/podiumd/docs/apps/frankgateway/frankgateway-aag-test-round-ontw-dim1.md",
    "B16: with OpenBao unreachable the inway serves the last-good consumer list up to stale_ttl.",
)
@pytest.mark.scenario("""
    Given an inway route that allows partner-a only, and partner-a admitted
    When OpenBao is stopped
    Then the inway still admits partner-a
    And refuses partner-b as not allowed and the unregistered partner-c as unknown, without a server error
    When OpenBao is started again
    Then the inway admits partner-a
""")
def test_inway_keeps_its_consumers_while_openbao_is_down(
    http: requests.Session,
    urls: dict[str, str],
    podiumd_env: Environment,
    credentials: SecretResolver,
    tmp_path: Path,
) -> None:
    """The inway decides from its cached or last-good consumer list while OpenBao has no pod: 200, 403, 401."""
    if inway.consumers_command(podiumd_env.profile) is None:
        pytest.skip(f"profile {podiumd_env.profile.name} has no {inway.CONSUMERS_COMMAND}: OpenBao is the owner's")
    missing = inway.missing_identities(credentials)
    if missing:
        pytest.skip(f"inway test identities missing: {', '.join(missing)}")
    openbao = workloads.component_workload(podiumd_env, "openbao")
    if openbao is None:
        pytest.skip(f"no OpenBao workload on {podiumd_env.profile.name}")
    url = urls["inway"] + inway.ECHO_PATH
    expected = {inway.ALLOWED: HTTPStatus.OK, "partner-b": HTTPStatus.FORBIDDEN, "partner-c": HTTPStatus.UNAUTHORIZED}
    certificates = {
        name: inway.identity_files(credentials.get(inway.secret_name(name)), name, tmp_path) for name in expected
    }

    def statuses(name: str) -> set[int]:
        return {status for status, _ in inway.answers(http, url, certificates[name])}

    # Fills the consumer cache of the workers the probes reach.
    assert statuses(inway.ALLOWED) == {HTTPStatus.OK}
    with workloads.scaled(podiumd_env.kube, openbao, 0):
        assert {name: statuses(name) for name in expected} == {name: {status} for name, status in expected.items()}
    wait_until(
        lambda: statuses(inway.ALLOWED) == {HTTPStatus.OK},
        timeout=INWAY_TIMEOUT,
        description="the inway admits partner-a after OpenBao is back",
    )


def form_starts(podiumd_env: Environment, http: requests.Session, registry: ResourceRegistry) -> None:
    """Open Formulieren starts a submission of the test form; cleanup deletes it."""
    submission, _ = forms.start_submission(http, podiumd_env.profile.urls["openformulieren"], TEST_FORM)
    forms.forget_submission(podiumd_env, registry, str(submission["id"]))


def klacht_becomes_a_zaak(podiumd_env: Environment, openzaak: ApiClient, registry: ResourceRegistry) -> None:
    """An anonymous inwoner submits the test form and it is registered as a zaak; cleanup deletes both."""
    sent = forms.send_klacht(podiumd_env, registry, timeout=REGISTRATION_TIMEOUT)
    assert forms.klacht_zaak(podiumd_env, openzaak, registry, sent, timeout=REGISTRATION_TIMEOUT)["url"]


@pytest.mark.requires("openzaak", "openformulieren", "openinwoner", "kiss", "zac", "keycloak")
@pytest.mark.tc("CONT-025", "CONT-026", "CONT-027", "CONT-028", "CONT-029")
@pytest.mark.source("draaiboek CONT-025", "With Open Zaak unavailable, Open Formulieren works undisturbed.")
@pytest.mark.source(
    "draaiboek CONT-026",
    "With Open Zaak unavailable, the portal shows no zaken but a user-friendly message that the zaaksysteem is down.",
)
@pytest.mark.source("draaiboek CONT-028", "With Open Zaak unavailable, ZAC cannot start handling a new zaak.")
@pytest.mark.source(CONTINUITEIT, "Open Zaak niet beschikbaar, Contact: geen zaakdata bij klanten/bedrijven (haal).")
@pytest.mark.source(
    CONTINUITEIT,
    "Open Zaak niet beschikbaar, ZAC gedurende behandeling: alle schrijffuncties leiden tot een foutmelding.",
)
@pytest.mark.scenario("""
    Given a zaak in ZAC and an inwoner logged in to Open Inwoner with DigiD
    When Open Zaak is stopped
    Then Open Formulieren still starts a form
    And Mijn zaken says that not all zaken could be fetched
    And KISS fails to look up the zaak but itself keeps answering
    And ZAC refuses a new zaak and a change to the zaak but itself keeps answering
""")
def test_without_open_zaak_the_apps_say_so(  # fixtures
    page: Page,
    http: requests.Session,
    podiumd_env: Environment,
    zac: requests.Session,
    zac_parameters: JsonObject,
    zac_zaak: Callable[..., JsonObject],
    kiss_session: Callable[[KeycloakUser], requests.Session],
    registry: ResourceRegistry,
    need_bootstrap: Callable[..., None],
) -> None:
    """Without Open Zaak: forms start, Mijn zaken and KISS say the zaken cannot be fetched, ZAC refuses writes."""
    need_bootstrap("openformulieren-form", INWONER.name, *portal.MIJN_ZAKEN_WIRING)
    zaak, zac_url = zac_zaak(), podiumd_env.profile.urls["zac"]
    kiss, kiss_url = kiss_session(KCC), podiumd_env.profile.urls["kiss"]
    portal.portal_login(page, podiumd_env, "digid", INWONER, "/")
    with workloads.component_down(podiumd_env, http, "openzaak"):
        form_starts(podiumd_env, http, registry)
        response = page.goto(f"{podiumd_env.profile.urls['openinwoner']}/mijn-zaken/")
        assert response is not None, "Mijn zaken fails"
        assert response.status < HTTPStatus.INTERNAL_SERVER_ERROR, "Mijn zaken fails"
        # Mijn zaken loads the zaken after the page, and retries twice before it gives up.
        expect(page.get_by_text("Niet alle zaken konden worden opgehaald")).to_be_visible(
            timeout=FETCH_RETRY_TIMEOUT_MS
        )
        lookup = kcc.kiss_get(kiss, kiss_url, f"{kcc.KISS_ZAKEN}/zaken", identificatie=str(zaak["identificatie"]))
        assert not lookup.ok, describe(lookup)
        assert is_root_answering(http, kiss_url, workloads.ROOT_TIMEOUT), "KISS itself fails"
        body = zac_app.zaak_body(zac_parameters, omschrijving=registry.tagged("geen-oz"))
        refused = zac.post(f"{zac_url}/rest/zaken/zaak", json=body)
        assert refused.status_code >= HTTPStatus.BAD_REQUEST
        changed = zac_app.wijzig_zaak(zac, zac_url, zaak, toelichting=registry.tagged("geen-oz"))
        assert changed.status_code >= HTTPStatus.BAD_REQUEST, describe(changed)
        assert is_root_answering(zac, zac_url, workloads.ROOT_TIMEOUT), "ZAC itself fails"


type Route = tuple[Callable[[], JsonObject], Callable[[JsonObject], JsonObject]]


def klacht_route(request: pytest.FixtureRequest, env: Environment, registry: ResourceRegistry) -> Route:
    """Send the test form with a klacht, and return its status; its zaak is the one it registered in Open Zaak."""
    request.getfixturevalue("need_bootstrap")(*forms.KLACHT_STEPS)
    openzaak: ApiClient = request.getfixturevalue("openzaak")

    def send() -> JsonObject:
        session, submission, status_url = forms.send_klacht(env, registry, timeout=REGISTRATION_TIMEOUT)
        return forms.submission_result(session, status_url, submission, timeout=REGISTRATION_TIMEOUT)

    # The zaak takes over the reference Open Formulieren confirmed the form with.
    return send, lambda status: forms.registered_zaak(env, openzaak, registry, status)


def aanvraag_route(request: pytest.FixtureRequest, env: Environment, registry: ResourceRegistry) -> Route:
    """Send a new form that registers a productaanvraag in Objecten; its zaak is the one ZAC starts for it."""
    http: requests.Session = request.getfixturevalue("http")
    objecten: ApiClient = request.getfixturevalue("objecten")
    openzaak: ApiClient = request.getfixturevalue("openzaak_productaanvraag")
    registration = forms.productaanvraag_registration(
        env, request.getfixturevalue("productaanvraag_objecttype"), request.getfixturevalue("productaanvraagtype")
    )
    data = {"omschrijving": registry.tagged("aanvraag-storing")}

    def send() -> JsonObject:
        return aanvragen.submit_form_aanvraag(
            env, http, objecten, registry, registration, [forms.OMSCHRIJVING], data, registers=False
        )

    return send, lambda status: aanvragen.productaanvraag_zaak(openzaak, registry, str(status["publicReference"]))


ROUTES = {"openzaak": klacht_route, "objecten": aanvraag_route}


@pytest.mark.parametrize(
    "component",
    [
        requiring(
            "openzaak",
            "openzaak",
            marks=[
                pytest.mark.source(
                    CONTINUITEIT,
                    "Open Zaak niet beschikbaar, Formulier: ingevulde formulieren blijven in een queue en leiden"
                    " alsnog tot zaken zodra Open Zaak weer beschikbaar is.",
                )
            ],
        ),
        requiring(
            "objecten",
            "objecten",
            marks=[
                pytest.mark.requires("opennotificaties", "zac"),
                pytest.mark.source(
                    "podiumd-tests",
                    "Objecten down while Open Formulieren registers a productaanvraag: the aanvraag becomes a zaak"
                    " once Objecten is back.",
                ),
            ],
        ),
    ],
)
@pytest.mark.tc("CONT-024")
@pytest.mark.requires("openzaak", "openformulieren")
@pytest.mark.scenario("""
    Given Open Zaak or Objecten is stopped
    When an anonymous inwoner submits a form that registers a klacht as zaak in Open Zaak, or a productaanvraag in Objecten
    Then Open Formulieren confirms the form with a reference
    And Open Formulieren registers the form once the component is started again
    And the klacht is a zaak with that reference, or ZAC starts a zaak for the productaanvraag
""")
def test_form_sent_during_an_outage_becomes_a_zaak_later(
    request: pytest.FixtureRequest,
    http: requests.Session,
    podiumd_env: Environment,
    registry: ResourceRegistry,
    component: str,
) -> None:
    """A form whose registration target is down becomes a zaak through Open Formulieren's retry once it is back."""
    send, zaak_of = ROUTES[component](request, podiumd_env, registry)
    with workloads.component_down(podiumd_env, http, component):
        status = send()
    forms.wait_for_registration(
        podiumd_env, str(status["submission"]), timeout=REGISTRATION_RETRY_TIMEOUT, retried=True
    )
    assert zaak_of(status)["url"]


@pytest.mark.parametrize("component", [requiring(c, c) for c in ("openklant", "opennotificaties")])
@pytest.mark.requires("openformulieren", "openzaak")
@pytest.mark.tc("CONT-030", "CONT-031", "CONT-035", "CONT-036")
@pytest.mark.source("draaiboek CONT-031", "With Open Klant unavailable, Open Formulieren works undisturbed.")
@pytest.mark.source("draaiboek CONT-036", "With Open Notificaties unavailable, Open Formulieren works undisturbed.")
@pytest.mark.source(
    CONTINUITEIT, "Open Klant niet beschikbaar, Formulier: een ingevuld formulier leidt tot een anonieme zaak."
)
@pytest.mark.source(
    CONTINUITEIT, "Open Notificaties niet beschikbaar, Formulier: een ingevuld formulier leidt tot een zaak."
)
@pytest.mark.scenario("""
    Given Open Formulieren has a test form
    When Open Klant or Open Notificaties is stopped
    Then an anonymous inwoner submits the form
    And it is registered as a zaak
""")
def test_forms_become_zaken_without_open_klant_or_open_notificaties(
    http: requests.Session,
    podiumd_env: Environment,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    need_bootstrap: Callable[..., None],
    component: str,
) -> None:
    """An anonymous form submitted while Open Klant or Open Notificaties is down is registered as a zaak."""
    need_bootstrap(*forms.KLACHT_STEPS)
    with workloads.component_down(podiumd_env, http, component):
        klacht_becomes_a_zaak(podiumd_env, openzaak, registry)


@pytest.mark.requires("objecten", "openformulieren", "openzaak", "openinwoner", "kiss", "zac", "keycloak")
@pytest.mark.tc("CONT-040", "CONT-041", "CONT-042", "CONT-043", "CONT-044")
@pytest.mark.source(
    "draaiboek CONT-042",
    "With Objecten unavailable, a field that searches Objecten fails but the portal keeps working.",
)
@pytest.mark.source(
    "draaiboek CONT-043",
    "With Objecten unavailable, a field that searches Objecten fails but the Contact (KISS) keeps working.",
)
@pytest.mark.source(
    "draaiboek CONT-044",
    "With Objecten unavailable, a field that searches Objecten fails but the zaak handling (ZAC) keeps working.",
)
@pytest.mark.source(
    CONTINUITEIT,
    "Overige Objecten niet beschikbaar, (gepubliceerd) Formulier: een veld dat Objecten zoekt werkt niet, verder"
    " ongestoorde werking.",
)
@pytest.mark.scenario("""
    Given Objecten is stopped
    When an inwoner logs in to Mijn zaken with DigiD
    Then Mijn zaken opens
    And an anonymous form without Objecten field becomes a zaak
    And KISS answers
    And ZAC starts a new zaak
""")
def test_without_objecten_forms_portal_kiss_and_zac_work(  # fixtures
    page: Page,
    http: requests.Session,
    urls: dict[str, str],
    podiumd_env: Environment,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    zac_zaak: Callable[..., JsonObject],
    need_bootstrap: Callable[..., None],
) -> None:
    """Without Objecten: Mijn zaken and KISS answer, a form becomes a zaak and ZAC starts a zaak."""
    need_bootstrap(INWONER.name, *portal.MIJN_ZAKEN_WIRING, *forms.KLACHT_STEPS)
    with workloads.component_down(podiumd_env, http, "objecten"):
        portal.portal_login(page, podiumd_env, "digid", INWONER, portal.MIJN_ZAKEN)
        klacht_becomes_a_zaak(podiumd_env, openzaak, registry)
        assert not is_server_error(http.get(f"{urls['kiss']}/", timeout=workloads.ROOT_TIMEOUT)), (
            "KISS fails without Objecten"
        )
        assert zac_zaak()["identificatie"]


@pytest.mark.requires("openformulieren", "mailpit")
@pytest.mark.tc("CONT-062")
@pytest.mark.xfail(
    strict=True,
    raises=DefectSymptomError,
    reason="[open-formulieren-2] Open Formulieren 3.5.5 and 4.0.2 queue mail with django_yubin but schedule no retry_emails: a mail that fails"
    " during an SMTP outage stays failed and is never sent; not yet reported upstream",
)
@pytest.mark.source(
    "draaiboek CONT-062",
    "With the mail server unavailable, Open Formulieren's mail is queued and sent once the outage is over.",
)
@pytest.mark.scenario("""
    Given a form in Open Formulieren that registers by e-mail
    And the mail server is stopped
    When an inwoner submits the form
    And the mail server is started again
    Then the registration mail arrives
""")
def test_form_mail_is_sent_after_a_mail_outage(
    http: requests.Session, podiumd_env: Environment, mailpit: ApiClient, registry: ResourceRegistry
) -> None:
    """A form registered by e-mail while the mail server is down is mailed once it is back."""
    slug = registry.tagged("mailstoring")
    address = f"{slug}@example.invalid"
    field = {"type": "textfield", "key": "omschrijving", "label": "Omschrijving"}
    forms.make_form(podiumd_env, registry, slug, [field], {"backend": "email", "options": {"to_emails": [address]}})
    registry.add(
        f"queued mails to {address}", lambda: mails.mail_queue(podiumd_env, "openformulieren", "delete", address)
    )
    with workloads.component_down(podiumd_env, http, "mailpit"):
        forms.submit(
            podiumd_env, http, registry, slug, {"omschrijving": slug}, timeout=REGISTRATION_TIMEOUT, registers=False
        )
    with symptom():
        assert slug in mails.received(mailpit, registry, timeout=RETRY_TIMEOUT, to=address)


@pytest.mark.requires("zac", "objecten", "openklant", "mailpit", "keycloak")
@pytest.mark.tc("CONT-061")
@pytest.mark.usefixtures("ontvangstbevestiging")
@pytest.mark.xfail(
    strict=True,
    raises=DefectSymptomError,
    reason="[zac-3] ZAC 5.4.5 and 5.9.1 send mail directly over SMTP: during an outage it logs 'Failed to send mail' and drops it,"
    " without a queue or a retry; PZ-13091",
)
@pytest.mark.source(
    "draaiboek CONT-061", "With the mail server unavailable, ZAC's mail is queued and sent once the outage is over."
)
@pytest.mark.scenario("""
    Given the mail server is stopped
    When a productaanvraag with the inwoner's e-mail address makes ZAC start a zaak
    And ZAC fails to send the ontvangstbevestiging
    And the mail server is started again
    Then the ontvangstbevestiging with the zaaknummer arrives
""")
def test_zac_mail_is_sent_after_a_mail_outage(
    http: requests.Session,
    podiumd_env: Environment,
    objecten: ApiClient,
    openklant: ApiClient,
    openzaak_productaanvraag: ApiClient,
    mailpit: ApiClient,
    registry: ResourceRegistry,
    productaanvraagtype: str,
    productaanvraag_objecttype: str,
) -> None:
    """ZAC's ontvangstbevestiging for a zaak started while the mail server is down is mailed once it is back."""
    kenmerk = registry.tagged("zac-mailstoring")
    adres = f"{kenmerk}@example.invalid"
    klanten.make_submission_contact(openklant, registry, kenmerk, adres)
    zac = podiumd_env.deployment_for("zac")
    with workloads.component_down(podiumd_env, http, "mailpit"):
        make_productaanvraag(objecten, registry, productaanvraag_objecttype, productaanvraagtype, kenmerk)
        zaak = aanvragen.productaanvraag_zaak(openzaak_productaanvraag, registry, kenmerk)
        # ZAC sends the mail after it started the zaak; keep the mail server down until it tried.
        tried = f"Failed to send mail with subject 'Ontvangstbevestiging van zaak {zaak['identificatie']}"
        wait_until(
            lambda: tried in podiumd_env.kube.logs(zac, since="10m", container="zac"),
            timeout=zac_app.PRODUCTAANVRAAG_TIMEOUT,
            description=f"ZAC's failed mail for {zaak['identificatie']}",
        )
    with symptom():
        assert str(zaak["identificatie"]) in mails.received(mailpit, registry, timeout=RETRY_TIMEOUT, to=adres)


@pytest.mark.requires("openklant", "zac", "keycloak")
@pytest.mark.tc("CONT-034")
@pytest.mark.source(
    "draaiboek CONT-034",
    "With Open Klant unavailable, a zaak cannot be handled and the employee sees a user-friendly error message.",
)
@pytest.mark.scenario("""
    Given a zaak in ZAC with a person as initiator
    When Open Klant is stopped
    Then ZAC fails to open the zaak with a server error
    And ZAC itself keeps answering
    And ZAC opens the zaak again once Open Klant is back
""")
def test_without_open_klant_a_zaak_with_a_person_cannot_be_opened(
    http: requests.Session, podiumd_env: Environment, zac: requests.Session, zac_zaak: Callable[..., JsonObject]
) -> None:
    """Without Open Klant ZAC cannot open a zaak whose initiator is a person, and ZAC itself stays up.

    ZAC reads the initiator's contact details from Open Klant through the edge (openklant.local). Its own answer
    is 500 with the generic message "msg.error.server.generic". When Open Klant is scaled down, ZAC's call may
    instead hang until the edge's read timeout and return 504 (observed on minikube; the exact cause is not
    established). Either outcome means the zaak does not open. Once Open Klant is back the zaak opens again.
    """
    zaak = zac_zaak()
    zac_url = podiumd_env.profile.urls["zac"]

    make_person_initiator(zac, zac_url, zaak, EREBOS)
    with workloads.component_down(podiumd_env, http, "openklant"):
        opened = zac.get(f"{zac_url}/rest/zaken/zaak/{zaak['uuid']}", timeout=DOWN_COMPONENT_TIMEOUT)
        assert opened.status_code in {HTTPStatus.INTERNAL_SERVER_ERROR, HTTPStatus.GATEWAY_TIMEOUT}, describe(opened)
        if opened.status_code == HTTPStatus.INTERNAL_SERVER_ERROR:
            assert opened.json().get("message") == "msg.error.server.generic"
        assert is_root_answering(zac, zac_url, workloads.ROOT_TIMEOUT), "ZAC itself fails without Open Klant"
    assert zac_app.read_zaak(zac, zac_url, str(zaak["uuid"]))["identificatie"] == zaak["identificatie"]


@pytest.mark.tc("CONT-032")
@pytest.mark.requires("openklant", "openinwoner", "keycloak")
@pytest.mark.source(
    CONTINUITEIT,
    "Open Klant niet beschikbaar, Portaal: een burger kan wel inloggen, maar krijgt een melding dat er door een storing"
    " tijdelijk niets zichtbaar is.",
)
@pytest.mark.scenario("""
    Given Open Klant is stopped
    When an inwoner logs in to Open Inwoner with DigiD
    Then the login succeeds
    And the start page, Mijn zaken and Mijn profiel open without a server error
""")
def test_without_open_klant_the_inwoner_logs_in_to_the_portal(
    page: Page, http: requests.Session, podiumd_env: Environment, need_bootstrap: Callable[..., None]
) -> None:
    """Without Open Klant the inwoner logs in to Open Inwoner and its pages answer without a server error."""
    need_bootstrap(INWONER.name, *portal.MIJN_ZAKEN_WIRING)
    oi_url = podiumd_env.profile.urls["openinwoner"]
    with workloads.component_down(podiumd_env, http, "openklant"):
        portal.portal_login(page, podiumd_env, "digid", INWONER, "/")
        failing = {}
        for path in ("/", portal.MIJN_ZAKEN, "/mijn-profiel/"):
            response = page.goto(oi_url + path)
            if response is None or response.status >= HTTPStatus.INTERNAL_SERVER_ERROR or "/login" in page.url:
                failing[path] = (response.status if response else None, page.url)
        assert failing == {}


@pytest.mark.tc("CONT-033")
@pytest.mark.requires("openklant", "openzaak", "kiss", "keycloak")
@pytest.mark.source(
    "podiumd-tests",
    "KISS saves every contactmoment in Open Klant; no source test stops Open Klant while a KCC medewerker saves one.",
)
@pytest.mark.source(
    CONTINUITEIT,
    "Open Klant niet beschikbaar, Contact: zaakdata kan op zaaknummer gevonden worden, maar niet op persoon.",
)
@pytest.mark.scenario("""
    Given the KCC medewerker is logged in to KISS
    And a zaak in Open Zaak
    When Open Klant is stopped
    Then KISS refuses to save a contactmoment, so the medewerker sees it was not saved
    And KISS finds the zaak by its zaaknummer
    And KISS saves a contactmoment again once Open Klant is back
""")
def test_kiss_refuses_a_contactmoment_while_open_klant_is_down(  # fixtures
    http: requests.Session,
    page: Page,
    podiumd_env: Environment,
    openklant: ApiClient,
    openzaak: ApiClient,
    parts: ZaaktypeParts,
    registry: ResourceRegistry,
    need_bootstrap: Callable[..., None],
    record_property: Callable[[str, object], None],
) -> None:
    """KISS refuses a contactmoment it cannot save in Open Klant but finds a zaak by zaaknummer; it saves one after."""
    need_bootstrap(KCC.name)
    kiss, kiss_url = kcc.kcc_login(page, podiumd_env, "kiss"), podiumd_env.profile.urls["kiss"]
    zaak = make_zaak(openzaak, registry, parts.zaaktype)
    unsaved = klanten.klantcontact_body(registry, onderwerp=registry.tagged("open-klant-down"))
    klanten.clean_up_klantcontacten(openklant, registry, str(unsaved["onderwerp"]))
    with workloads.component_down(podiumd_env, http, "openklant"):
        asked = time.monotonic()
        response = kcc.post_kiss_klantcontact(kiss, kiss_url, unsaved)
        record_property("answer_seconds", round(time.monotonic() - asked, 1))
        assert not response.ok, describe(response)
        found = kcc.kiss_zaken(kiss, kiss_url, identificatie=str(zaak["identificatie"]))
        assert [z.get("uuid") for z in found] == [zaak["uuid"]]
    saved = kcc.kiss_klantcontact(kiss, kiss_url, openklant, registry, klanten.klantcontact_body(registry))
    assert saved["uuid"]
    assert klanten.klantcontacten_about(openklant, str(unsaved["onderwerp"])) == []


@pytest.mark.requires("openinwoner", "openklant", "mailpit")
@pytest.mark.tc("CONT-063")
@pytest.mark.source(
    "draaiboek CONT-063",
    "With the mail server unavailable, the portal's mail is queued and sent once the outage is over.",
)
@pytest.mark.scenario("""
    Given the mail server is stopped
    When an anonymous inwoner sends a question with the contact form of Open Inwoner
    Then Open Inwoner confirms the question
    And its mail stays unsent in Open Inwoner's mail queue
    And the mail arrives once the mail server is back and the queue is retried
""")
def test_portal_mail_waits_in_the_queue_during_a_mail_outage(
    page: Page,
    http: requests.Session,
    podiumd_env: Environment,
    openklant: ApiClient,
    mailpit: ApiClient,
    registry: ResourceRegistry,
    need_bootstrap: Callable[..., None],
) -> None:
    """A contact form question during a mail outage is taken; its mail waits in Open Inwoner's queue and goes out after.

    Open Inwoner's beat retries the queue every hour; the test runs that retry itself once the server is back.
    """
    need_bootstrap("openinwoner-cms-pages", "openinwoner-openklant")
    vraag = registry.tagged("portaal-mailstoring")
    klanten.clean_up_klantcontacten(openklant, registry, QUESTION_SUBJECT, vraag)
    registry.add(f"queued mails about {vraag}", lambda: mails.mail_queue(podiumd_env, "openinwoner", "delete", vraag))
    about_vraag = mails.quoted(vraag)
    mails.forget_mails(podiumd_env, registry, about_vraag)
    with workloads.component_down(podiumd_env, http, "mailpit"):
        portal.ask_anonymously(page, podiumd_env, QUESTION_SUBJECT, vraag, f"{vraag}@example.invalid")
        expect(
            page.get_by_text("Vraag verstuurd", exact=False).or_(page.locator(".notification")).first
        ).to_be_visible()
        statuses = wait_until(
            lambda: [
                s
                for s in mails.mail_queue(podiumd_env, "openinwoner", "status", vraag)
                if s in {"Mislukt", "Verzonden"}
            ],
            timeout=REGISTRATION_TIMEOUT,
            description=f"Open Inwoner's attempt to mail {vraag}",
        )
        assert "Verzonden" not in statuses
    mails.mail_queue(podiumd_env, "openinwoner", "retry", vraag)
    wait_until(
        lambda: mailpit.get("search", {"query": about_vraag}).get("messages"),
        timeout=REGISTRATION_TIMEOUT,
        description=f"mail about {vraag} in Mailpit",
    )


@pytest.mark.requires("ita", "openklant", "objecten", "mailpit", "keycloak")
@pytest.mark.tc("CONT-064")
@pytest.mark.xfail(
    strict=True,
    raises=DefectSymptomError,
    reason="[ita-1] ITA 3.3.2 and 3.3.4 send mail straight over SMTP: during an outage it logs the SmtpException, still answers 200"
    " and drops the mail, without a queue or a retry; not yet reported upstream",
)
@pytest.mark.source(
    "draaiboek CONT-064",
    "With the mail server unavailable, Contact's (ITA) mail is queued and sent once the outage is over.",
)
@pytest.mark.scenario("""
    Given the KCC medewerker is logged in to ITA and has taken a contactverzoek
    And the mail server is stopped
    When the KCC medewerker forwards the contactverzoek to a groep
    And the mail server is started again
    Then the groep receives the mail about the forwarded contactverzoek
""")
def test_ita_mail_is_sent_after_a_mail_outage(
    page: Page,
    http: requests.Session,
    podiumd_env: Environment,
    openklant: ApiClient,
    objecten: ApiClient,
    mailpit: ApiClient,
    registry: ResourceRegistry,
    need_bootstrap: Callable[..., None],
) -> None:
    """ITA's mail to the groep a contactverzoek is forwarded to during a mail outage is sent once the server is back."""
    need_bootstrap(KCC.name, "openklant-actor-kcc")
    ita = kcc.kcc_login(page, podiumd_env, "ita")
    ita_url = podiumd_env.profile.urls["ita"]
    groep = ita_calls.make_eenheid(podiumd_env, objecten, openklant, registry, "Groep", with_mailbox=True)
    adres = ita_calls.mailbox(groep)
    klantcontact = klanten.make_klantcontact(openklant, registry)
    taak = klanten.make_internetaak(openklant, registry, klantcontact, [])
    clean_up_logboek(objecten, registry, objecttype_url(podiumd_env, "Activiteitenlog"), str(taak["uuid"]))
    mails.forget_mails(podiumd_env, registry, f"to:{mails.quoted(adres)}")
    ita_calls.assign_to_me(ita, ita_url, taak)
    with workloads.component_down(podiumd_env, http, "mailpit"):
        forward = ita.post(f"{ita_url}/api/internetaken/{taak['uuid']}/forward", json={"groep": groep})
        expect_status(forward, HTTPStatus.OK, HTTPStatus.NO_CONTENT)
    # CronJob ita-nieuw-cv-notify mails the same address and body as "Nieuw contactverzoek - <nummer>".
    subject = f"Contactverzoek Doorgestuurd - {klantcontact['nummer']}"
    with symptom():
        assert mails.received(mailpit, registry, timeout=RETRY_TIMEOUT, to=adres, subject=subject)
