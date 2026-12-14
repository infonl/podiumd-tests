"""Chain: an externe taak in Objecten shows in the inwoner's Mijn taken block in Open Inwoner."""

from __future__ import annotations

import re

from datetime import UTC
from datetime import datetime
from datetime import timedelta
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest

from playwright.sync_api import expect

from podiumd_tests import openinwoner as oi
from podiumd_tests.bootstrap.bpmn import uuid_of
from podiumd_tests.bootstrap.names import OBJECTEN_STORE_KEY
from podiumd_tests.bootstrap.steps import IDENTITIES
from podiumd_tests.json_data import section
from podiumd_tests.seed.objecten import ANY_OBJECT
from podiumd_tests.seed.objecten import make_granted_objecttype
from podiumd_tests.seed.objecten import make_object
from podiumd_tests.seed.objecten import objecttype_url
from podiumd_tests.sources import EXTERNE_TAAK
from podiumd_tests.zgw_services import ServiceReference
from podiumd_tests.zgw_services import service_key

if TYPE_CHECKING:
    from collections.abc import Callable

    from playwright.sync_api import Locator
    from playwright.sync_api import Page

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [
    pytest.mark.integration,
    pytest.mark.ui,
    pytest.mark.requires("openinwoner", "objecten", "keycloak", "cluster"),
]

INWONER = IDENTITIES[0]
# The Objecten service Open Inwoner reads externe taken through.
OI_OBJECTS_SERVICE = ServiceReference("objectsapiclient.ObjectsAPIServiceConfiguration", "objects_api_client_config")
# A card of the block whose status is not open.
COMPLETED = re.compile(r"\bcard--completed\b")


def formulier_taak(bsn: str, titel: str, formulier: str) -> dict[str, object]:
    """Return the data of an open externe formulier taak of the DigiD inwoner, as Open Inwoner reads it."""
    legal_subject = {"identifierType": "bsn", "identifier": bsn}
    return {
        "titel": titel,
        "status": "open",
        "soort": "externformulier",
        "verwerker_taak_id": str(uuid4()),
        "eigenaar": "podiumd-tests",
        "betrokkene": {
            "source": "digid",
            "levelOfAssurance": "urn:oasis:names:tc:SAML:2.0:ac:classes:MobileTwoFactorContract",
            "authorizee": {"legalSubject": legal_subject},
        },
        "portaalformulier": {"formulier": {"soort": "url", "value": formulier}},
        "verloopdatum": (datetime.now(tz=UTC) + timedelta(days=14)).isoformat(),
    }


@pytest.fixture(name="open_taak")
def fixture_open_taak(
    podiumd_env: Environment,
    objecten: ApiClient,
    registry: ResourceRegistry,
    need_bootstrap: Callable[..., None],
) -> tuple[str, JsonObject]:
    """An open externe formulier taak of the inwoner in its own objecttype, and a page with Mijn taken for it."""
    need_bootstrap(INWONER.name, "openinwoner-oidc-mock", "openinwoner-cms-pages")
    reader = service_key(podiumd_env, "openinwoner", OI_OBJECTS_SERVICE)
    if not reader:
        pytest.skip(f"Open Inwoner on {podiumd_env.profile.name} has no Objects API service with an API key")
    writer = podiumd_env.credentials.get(OBJECTEN_STORE_KEY)
    objecttype = objecttype_url(
        podiumd_env, make_granted_objecttype(podiumd_env, registry, ANY_OBJECT, [writer], [reader])
    )
    titel = registry.tagged("taak")
    data = formulier_taak(INWONER.attributes["bsn"][0], titel, f"https://formulier.example.invalid/{titel}")
    taak = make_object(objecten, registry, objecttype, data)
    slug = registry.tagged("taken")
    block = {"title": "Mijn taken", "object_type_dimpact": uuid_of(objecttype)}
    plugin = {"slot": "content", "type": "TasksPlugin", "fields": block}
    oi.add_page(
        podiumd_env, registry, {"slug": slug, "title": slug, "template": "cms/fullwidth.html", "plugin": plugin}
    )
    return slug, taak


def expect_taak(card: Locator, status: str, *, completed: bool) -> None:
    """Wait until the taak's card shows the status; check that it is marked completed or not."""
    expect(card).to_contain_text(f"Status: {status}", timeout=oi.LIST_TIMEOUT_MS)
    (expect(card).to_have_class if completed else expect(card).not_to_have_class)(COMPLETED)


# Adds a page with the Mijn taken block to every inwoner's navigation.
@pytest.mark.destructive
@pytest.mark.source(
    EXTERNE_TAAK, "Het portaal toont de open externe taken van de inwoner met een link naar het formulier."
)
@pytest.mark.source(
    "podiumd-tests",
    "Integration team, 2026-12-10: a done taak stays in Mijn taken; the inwoner does not see the verloopdatum.",
)
@pytest.mark.scenario("""
    Given an open externe formulier taak in Objecten for the inwoner
    And a portal page with the Mijn taken block for its objecttype
    When the inwoner logs in with DigiD and opens the page
    Then the block shows the taak's titel and status, linked to the formulier with the taak as initial data
    And the block does not show the taak's verloopdatum
    When the taak is done
    Then the block still shows it, with its new status and marked completed
""")
def test_mijn_taken_shows_the_inwoners_externe_taak(
    page: Page, podiumd_env: Environment, objecten: ApiClient, open_taak: tuple[str, JsonObject]
) -> None:
    """Mijn taken lists the inwoner's externe formulier taak from Objecten, open and after it is done."""
    slug, taak = open_taak
    record = section(taak, "record")
    data = section(record, "data")
    oi.portal_login(page, podiumd_env, "digid", INWONER, f"/{slug}/")
    card = page.locator("a.card", has_text=str(data["titel"]))
    expect_taak(card, "open", completed=False)
    formulier = section(section(data, "portaalformulier"), "formulier")["value"]
    expect(card).to_have_attribute("href", f"{formulier}?initial_data_reference={taak['uuid']}")
    verloopdatum = datetime.fromisoformat(str(data["verloopdatum"]))
    for shown in (oi.dutch_date(verloopdatum), f"{verloopdatum:%d-%m-%Y}"):
        expect(card).not_to_contain_text(shown)

    done = {
        "typeVersion": record["typeVersion"],
        "startAt": record["startAt"],
        "data": {**data, "status": "uitgevoerd"},
    }
    objecten.patch(str(taak["url"]), {"record": done})
    page.reload()
    expect_taak(card, "uitgevoerd", completed=True)
