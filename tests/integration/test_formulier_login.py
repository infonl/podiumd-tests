"""Chain: a form submitted after a DigiD or eHerkenning login registers a zaak with that initiator; a cancelled login.

Ported from TA regression 158, 159 and 183. DigiD and eHerkenning are Keycloak's mock (wiring W1);
without a login Open Formulieren registers no initiator.
"""

from __future__ import annotations

import re

from typing import TYPE_CHECKING

import pytest

from playwright.sync_api import expect

from podiumd_tests.bootstrap.names import TEST_FORM
from podiumd_tests.bootstrap.steps import BEDRIJF
from podiumd_tests.bootstrap.steps import INWONER
from podiumd_tests.bootstrap.steps import NAW_DATA
from podiumd_tests.browser import browser_session
from podiumd_tests.browser import cancel_login
from podiumd_tests.browser import keycloak_login
from podiumd_tests.browser import leave_login_callback
from podiumd_tests.browser import refuse_cookies
from podiumd_tests.defects import symptom
from podiumd_tests.json_data import section
from podiumd_tests.openformulieren import OMSCHRIJVING
from podiumd_tests.openformulieren import login_url
from podiumd_tests.openformulieren import make_form
from podiumd_tests.openformulieren import productaanvraag_registration
from podiumd_tests.openformulieren import registered_zaak
from podiumd_tests.openformulieren import submit
from podiumd_tests.openformulieren import wait_for_registration
from podiumd_tests.seed.objecten import expect_kvk_vestiging_refused
from podiumd_tests.seed.objecten import forget_productaanvraag
from podiumd_tests.seed.openzaak import ZAKEN
from podiumd_tests.sources import regressietestscript
from podiumd_tests.zac import PRODUCTAANVRAAG_TIMEOUT
from podiumd_tests.zac_productaanvraag import added_rollen
from podiumd_tests.zac_productaanvraag import handled_zaak

if TYPE_CHECKING:
    from collections.abc import Callable

    from playwright.sync_api import Page

    from podiumd_tests.bootstrap.keycloak import KeycloakUser
    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [
    pytest.mark.integration,
    pytest.mark.flow("inwoner-login"),
    pytest.mark.ui,
    pytest.mark.core,
    pytest.mark.requires("openformulieren", "openzaak", "keycloak"),
]

REGISTRATION_TIMEOUT = 90
PRODUCTAANVRAAG = "productaanvraag"
# zgw: Open Formulieren registers the zaak; productaanvraag: through Objecten, from which ZAC starts the zaak.
ROUTES = [
    "zgw",
    pytest.param(PRODUCTAANVRAAG, marks=pytest.mark.requires("cluster", "objecten", "opennotificaties", "zac")),
]


def submit_after_login(
    request: pytest.FixtureRequest,
    page: Page,
    podiumd_env: Environment,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    method: str,
    user: KeycloakUser,
    route: str,
) -> list[JsonObject]:
    """Log in with method (digid_oidc, eherkenning_oidc) on a form of the route, submit it; the rollen of its zaak.

    Route zgw: the test form registers the zaak in Open Zaak. Route productaanvraag: a new form registers a
    productaanvraag with the logged-in user as initiator, of which ZAC starts a zaak of the BPMN test zaaktype.
    """
    slug, data = TEST_FORM, {"klacht_omschrijving": registry.tagged(f"{method}-klacht"), **NAW_DATA}
    if route == PRODUCTAANVRAAG:
        objecttype = request.getfixturevalue("productaanvraag_objecttype")
        aanvraagtype = request.getfixturevalue("bpmn_productaanvraagtype")
        slug = registry.tagged(f"aanvraag-{method.removesuffix('_oidc')}")
        data = {"omschrijving": slug}
        registration = productaanvraag_registration(podiumd_env, objecttype, aanvraagtype, login=method)
        make_form(podiumd_env, registry, slug, [OMSCHRIJVING], registration, (method,))
    base = podiumd_env.profile.urls["openformulieren"]
    page.goto(login_url(browser_session(page, podiumd_env), base, slug, method))
    keycloak_login(page, user.username, podiumd_env.credentials.get(user.store_key))
    leave_login_callback(page, base, "/callback")
    # The form's SDK in the page shares the session and overwrites it with its own requests,
    # which loses the submission the API calls below put in it (403).
    page.goto("about:blank")
    http = browser_session(page, podiumd_env)
    status = submit(podiumd_env, http, registry, slug, data, timeout=REGISTRATION_TIMEOUT, registers=False)
    if route == PRODUCTAANVRAAG:
        return aanvraag_rollen(request, podiumd_env, openzaak, registry, status)
    wait_for_registration(podiumd_env, str(status["submission"]), timeout=REGISTRATION_TIMEOUT)
    zaak = str(registered_zaak(podiumd_env, openzaak, registry, status)["url"])
    assert openzaak.list(f"{ZAKEN}/zaakinformatieobjecten", {"zaak": zaak})
    return openzaak.list(f"{ZAKEN}/rollen", {"zaak": zaak})


def aanvraag_rollen(
    request: pytest.FixtureRequest,
    podiumd_env: Environment,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    status: JsonObject,
) -> list[JsonObject]:
    """Return the rollen of the zaak ZAC starts for the submission's productaanvraag, once ZAC added them.

    A betrokkene that Objecten refuses fails the registration, a symptom of podiumd-chart-42.
    """
    zac = request.getfixturevalue("zac")
    kenmerk = str(status["publicReference"])
    forget_productaanvraag(request.getfixturevalue("objecten"), registry, kenmerk)
    with symptom():
        wait_for_registration(podiumd_env, str(status["submission"]), timeout=PRODUCTAANVRAAG_TIMEOUT)
    zaak = handled_zaak(zac, podiumd_env.profile.urls["zac"], openzaak, registry, kenmerk)
    added_rollen(openzaak, zaak)
    return openzaak.list(f"{ZAKEN}/rollen", {"zaak": str(zaak["url"])})


@pytest.mark.tc("ARCH-019", "OF-003")
@pytest.mark.source(
    "TA regression/183-of-digid-zaak-rol.spec.ts",
    "A DigiD-logged-in inwoner's form registers a zaak with a BSN initiator role and the form's PDF report as document.",
)
@pytest.mark.source(
    regressietestscript("Formulier"),
    "Gebruiker is ingelogd met DigiD. Zaak wordt gekoppeld aan de persoon (initator)",
)
@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.scenario("""
    Given an inwoner logs in with DigiD to a form in Open Formulieren
    And the form registers a zaak in Open Zaak, or a productaanvraag from which ZAC starts the zaak
    When the inwoner submits the form
    Then the zaak's initiator is the inwoner, by BSN
    And a zaak the form registers itself gets the form as document
""")
def test_digid_submission_has_the_inwoner_as_initiator(
    request: pytest.FixtureRequest,
    page: Page,
    podiumd_env: Environment,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    need_bootstrap: Callable[..., None],
    route: str,
) -> None:
    """The zaak of a DigiD submission has a natuurlijk-persoon initiator with the inwoner's BSN (TA reg-183)."""
    need_bootstrap("openformulieren-oidc-mock", INWONER.name)
    rollen = submit_after_login(request, page, podiumd_env, openzaak, registry, "digid_oidc", INWONER, route)
    initiators = [r for r in rollen if r.get("betrokkeneType") == "natuurlijk_persoon"]
    assert [section(r, "betrokkeneIdentificatie").get("inpBsn") for r in initiators] == [INWONER.attributes["bsn"][0]]


@pytest.mark.tc("ARCH-020", "INT-007", "OF-004")
@pytest.mark.source(
    "TA regression/158-of-eherkenning-vestiging.spec.ts",
    "An eHerkenning submission is attributed to the vestiging within the KvK entity.",
)
@pytest.mark.source(
    "TA regression/159-of-zaak-keten.spec.ts",
    "A completed eHerkenning submission creates a zaak in Open Zaak with the company's KvK as initiator.",
)
@pytest.mark.source(regressietestscript("Formulier"), "Een formulier kan namens een bedrijf worden ingeschoten")
@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.scenario("""
    Given a company logs in with eHerkenning to a form in Open Formulieren
    And the form registers a zaak in Open Zaak, or a productaanvraag from which ZAC starts the zaak
    When the company submits the form
    Then the zaak's initiator is the company's vestiging, by KvK and vestigingsnummer
    And a zaak the form registers itself gets the form as document
""")
def test_eherkenning_submission_has_the_vestiging_as_initiator(
    request: pytest.FixtureRequest,
    page: Page,
    podiumd_env: Environment,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    need_bootstrap: Callable[..., None],
    route: str,
) -> None:
    """The zaak of an eHerkenning submission has the company's vestiging as initiator (TA reg-158, reg-159)."""
    need_bootstrap("openformulieren-oidc-mock", BEDRIJF.name)
    vestiging = {
        "kvkNummer": BEDRIJF.attributes["kvk"][0],
        "vestigingsNummer": BEDRIJF.attributes["vestigingsnummer"][0],
    }
    if route == PRODUCTAANVRAAG:
        objecttype = request.getfixturevalue("productaanvraag_objecttype")
        expect_kvk_vestiging_refused(request, request.getfixturevalue("objecttypen"), objecttype, [vestiging])
    rollen = submit_after_login(request, page, podiumd_env, openzaak, registry, "eherkenning_oidc", BEDRIJF, route)
    initiators = [section(r, "betrokkeneIdentificatie") for r in rollen if r.get("omschrijvingGeneriek") == "initiator"]
    assert [{key: i.get(key) for key in vestiging} for i in initiators] == [vestiging]


@pytest.mark.source(
    "external RWS/keycloak-saml-identiteitsaanbieders cancel_response.xml",
    "A user who cancels at DigiD or eHerkenning returns to the form with a 'cancelled' message.",
)
@pytest.mark.parametrize("service", ["DigiD", "eHerkenning"])
@pytest.mark.scenario("""
    Given an inwoner or company opens the test form in Open Formulieren
    And starts to log in with DigiD or eHerkenning
    When the user cancels at DigiD or eHerkenning
    Then the form's start page says the login was cancelled
    And offers the login again
""")
def test_cancelled_login_returns_to_the_form_with_a_message(
    page: Page, podiumd_env: Environment, need_bootstrap: Callable[..., None], service: str
) -> None:
    """A cancel at the identity provider ends on the form's start page with its 'geannuleerd' message."""
    need_bootstrap("openformulieren-form", "openformulieren-oidc-mock")
    page.goto(f"{podiumd_env.profile.urls['openformulieren']}/{TEST_FORM}/")
    refuse_cookies(page)
    login = page.get_by_role("link", name=f"Inloggen met {service}")
    login.click()
    cancel_login(page)
    expect(page.get_by_role("alert")).to_contain_text(re.compile(f"inloggen met {service} geannuleerd", re.IGNORECASE))
    expect(login).to_be_visible()
