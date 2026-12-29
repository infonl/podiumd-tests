"""Open Notificaties: kanalen and abonnementen validation. Ported from TA regression 53."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from podiumd_tests.bootstrap.names import KANALEN
from podiumd_tests.bootstrap.omc import LISTEN_PATH
from podiumd_tests.defects import DefectSymptomError
from podiumd_tests.defects import symptom
from podiumd_tests.json_data import entries
from podiumd_tests.json_data import strings
from podiumd_tests.openinwoner import OI_MANUAL
from podiumd_tests.opennotificaties import CALLBACKS
from podiumd_tests.opennotificaties import expect_autorisaties_abonnement
from podiumd_tests.opennotificaties import expect_callbacks_accepted
from podiumd_tests.pytest_plugin import requiring
from podiumd_tests.seed.opennotificaties import CALLBACK_AUTH
from podiumd_tests.seed.opennotificaties import OI_WEBHOOK
from podiumd_tests.seed.opennotificaties import abonnement_body
from podiumd_tests.seed.opennotificaties import abonnementen
from podiumd_tests.seed.opennotificaties import delivery_statuses
from podiumd_tests.seed.opennotificaties import make_abonnement
from podiumd_tests.seed.opennotificaties import subscribed_kanalen
from podiumd_tests.seed.openzaak import make_applicatie
from podiumd_tests.wait import wait_until
from podiumd_tests.zac import NOTIFICATIES_PATH

if TYPE_CHECKING:
    from collections.abc import Callable

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.mock_server import Callback
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [pytest.mark.component, pytest.mark.flow("notificaties"), pytest.mark.requires("opennotificaties")]

# Per subscriber: its callback path and the kanalen it acts on. ZAC: its NotificationReceiver (zaken, zaaktypen,
# documenten; objecten for a productaanvraag). OMC: the zaak scenarios; its taak and bericht (objecten) and besluit
# scenarios are not used in PodiumD, whose estates subscribe it to zaken only.
SUBSCRIBERS = {
    "zac": (NOTIFICATIES_PATH, ("documenten", "objecten", "zaaktypen", "zaken")),
    "openinwoner": (OI_WEBHOOK, ("zaken",)),
    "omc": (LISTEN_PATH, ("zaken",)),
}
# Not strict: an estate that configures Open Inwoner's notifications service and its abonnement passes.
KNOWN_DEFECTS = {
    "openinwoner": pytest.mark.xfail(
        strict=False,
        raises=DefectSymptomError,
        reason="[podiumd-chart-69] podiumd 4.11.0 configures no notifications service in Open Inwoner, so it has no"
        " abonnement on kanaal zaken; no fix yet, IN-3843",
    ),
}
# Open Zaak publishes and Open Notificaties delivers through their Celery workers.
DELIVERY_TIMEOUT = 120
# Kanalen of OMC's taak, bericht and besluit scenarios, which PodiumD keeps off (helm-charts omc-BASICS.md).
OMC_KEPT_OFF = ("besluiten", "objecten")


@pytest.mark.requires("cluster")
@pytest.mark.parametrize(
    ("callback", "kanalen"),
    [requiring(c, *needs, marks=[KNOWN_DEFECTS[c]] if c in KNOWN_DEFECTS else ()) for c, needs in SUBSCRIBERS.items()],
)
@pytest.mark.source(
    "upstream infonl/dimpact-zaakafhandelcomponent src/main/kotlin/nl/info/zac/notification/NotificationReceiver.kt",
    "ZAC indexes zaken and documenten, follows zaaktype changes and starts a zaak from a productaanvraag object.",
)
@pytest.mark.source(
    "upstream Worth-NL/NotifyNL-OMC docs/aan-de-slag/stap-4-abonneren-op-events.md",
    "OMC needs an abonnement on kanaal zaken for its zaak scenarios, with callback /Events/Listen.",
)
@pytest.mark.source(
    OI_MANUAL,
    "14.10: the portal mails the inwoner about a status or document of a zaak it learns of on kanaal zaken.",
)
@pytest.mark.scenario("""
    Given ZAC, Open Inwoner or OMC is deployed
    When Open Notificaties' abonnementen are read
    Then an abonnement sends every kanaal the component acts on to the component's callback
""")
@pytest.mark.check_env(
    "wiring", "subscribe the component's callback to the missing kanalen in Open Notificaties (abonnementen)"
)
def test_component_is_subscribed_to_the_kanalen_it_acts_on(
    podiumd_env: Environment, callback: str, kanalen: tuple[str, ...]
) -> None:
    """Each subscriber has abonnementen on its callback path covering the kanalen it acts on."""
    subscribed = subscribed_kanalen(abonnementen(podiumd_env), callback)
    with symptom():
        assert sorted(set(kanalen) - subscribed) == []


@pytest.mark.requires("cluster", "omc")
@pytest.mark.source(
    "upstream Dimpact-Samenwerking/helm-charts charts/podiumd/docs/apps/omc/omc-BASICS.md",
    "OMC's taskAssigned, messageReceived and decisionMade scenarios are not supported in PodiumD.",
)
@pytest.mark.scenario("""
    Given OMC is deployed for its zaak scenarios only
    When Open Notificaties' abonnementen are read
    Then no abonnement sends kanaal objecten or besluiten to OMC
""")
@pytest.mark.check_env(
    "wiring", "remove kanalen objecten and besluiten from OMC's abonnement until PodiumD supports those scenarios"
)
def test_omc_gets_no_kanaal_of_the_scenarios_podiumd_keeps_off(podiumd_env: Environment) -> None:
    """OMC's callback has no abonnement on objecten or besluiten, the kanalen of its unsupported scenarios."""
    subscribed = subscribed_kanalen(abonnementen(podiumd_env), LISTEN_PATH)
    assert sorted(subscribed & set(OMC_KEPT_OFF)) == []


@pytest.mark.parametrize("naam", sorted(KANALEN))
@pytest.mark.source(
    "TA regression/53-on-kanaal-validation.spec.ts",
    "A kanaal is found through the list filter on naam, with its filters.",
)
@pytest.mark.scenario("""
    Given the test bootstrap has added the kanalen the tests publish on
    When a client looks up a kanaal by naam in Open Notificaties
    Then the kanaal exists with the filters the tests use
""")
def test_kanaal_has_the_filters_tests_use(
    opennotificaties: ApiClient, need_bootstrap: Callable[..., None], naam: str
) -> None:
    """Each kanaal the tests publish on exists with its filters (bootstrap wiring opennotificaties-kanalen)."""
    need_bootstrap("opennotificaties-kanalen")
    found = opennotificaties.request("GET", "kanaal", 200, params={"naam": naam}).json()
    assert set(KANALEN[naam]) <= set(strings(entries(found)[0]["filters"]))


@pytest.mark.source(
    "TA regression/53-on-kanaal-validation.spec.ts", "Creating a kanaal with an existing name answers 400."
)
@pytest.mark.scenario("""
    Given Open Notificaties has a kanaal zaken
    When a client creates another kanaal named zaken
    Then Open Notificaties refuses it as invalid
""")
def test_kanaal_name_is_unique(opennotificaties: ApiClient) -> None:
    """A second kanaal named zaken is refused (TA reg-53a)."""
    opennotificaties.request("POST", "kanaal", 400, json={"naam": "zaken", "documentatieLink": "", "filters": []})


# Open Notificaties first calls the callback; only with a callback that refuses requests without
# auth and answers 204 with it does it get to validating kanalen and filters.
@pytest.mark.source(
    "TA regression/53-on-kanaal-validation.spec.ts", "An abonnement on a kanaal that does not exist is refused."
)
@pytest.mark.scenario("""
    Given a webhook that accepts Open Notificaties' callback check
    When a client creates an abonnement on a kanaal that does not exist
    Then Open Notificaties refuses it as invalid
""")
def test_abonnement_on_an_unknown_kanaal_is_refused(
    opennotificaties: ApiClient, registry: ResourceRegistry, callback: Callback
) -> None:
    """An abonnement on a kanaal that does not exist answers 400 (TA reg-53b)."""
    body = abonnement_body(callback.url, registry.tagged("geen-kanaal"), {})
    opennotificaties.request("POST", "abonnement", 400, json=body)


@pytest.mark.source(
    "TA regression/53-on-kanaal-validation.spec.ts",
    "An abonnement with an unknown attribute in its filters answers 400.",
)
@pytest.mark.scenario("""
    Given a webhook that accepts Open Notificaties' callback check
    When a client creates an abonnement on kanaal zaken filtering on an attribute the kanaal lacks
    Then Open Notificaties refuses it as invalid
""")
def test_abonnement_with_an_unknown_filter_is_refused(
    opennotificaties: ApiClient, registry: ResourceRegistry, callback: Callback
) -> None:
    """An abonnement filtering on an attribute the kanaal lacks answers 400 (TA reg-53d)."""
    body = abonnement_body(callback.url, "zaken", {"onbekend_kenmerk": registry.tagged("waarde")})
    opennotificaties.request("POST", "abonnement", 400, json=body)


@pytest.mark.source(
    "podiumd-tests", "Creating an abonnement makes Open Notificaties check its callback with the abonnement's auth."
)
@pytest.mark.scenario("""
    Given a webhook that accepts Open Notificaties' callback check
    When a client creates an abonnement on kanaal zaken with that webhook as callback
    Then Open Notificaties calls the webhook once without auth
    And once with the abonnement's auth
""")
def test_abonnement_calls_its_callback_with_its_auth(
    opennotificaties: ApiClient, registry: ResourceRegistry, callback: Callback
) -> None:
    """Creating an abonnement checks the callback: once without auth, once with the abonnement's auth."""
    make_abonnement(opennotificaties, registry, callback.url, "zaken", {})
    # Later entries are notificaties about zaken that parallel tests create on kanaal zaken.
    assert [entry["authorization"] for entry in callback.received()[:2]] == [None, CALLBACK_AUTH]


@pytest.mark.xfail(
    strict=True,
    reason="[open-notificaties-1] Open Notificaties: an unreachable callback URL makes POST /abonnement answer 500 "
    "(requests ConnectionError in nrc/api/validators.py) instead of a 400; not yet reported upstream",
)
@pytest.mark.source(
    "TA regression/53-on-kanaal-validation.spec.ts",
    "Abonnement validation refuses an invalid abonnement with 400 instead of an error.",
)
@pytest.mark.scenario("""
    When a client creates an abonnement on kanaal zaken with a callback that cannot be reached
    Then Open Notificaties refuses it as invalid
""")
def test_abonnement_with_an_unreachable_callback_is_refused(
    opennotificaties: ApiClient, registry: ResourceRegistry
) -> None:
    """A callback that cannot be reached is a validation error."""
    body = abonnement_body(f"https://{registry.tagged('callback')}.example.invalid/webhook", "zaken", {})
    opennotificaties.request("POST", "abonnement", 400, json=body)


@pytest.mark.requires("cluster", "openzaak")
@pytest.mark.source(
    "upstream maykinmedia/commonground-api-common vng_api_common/notifications/api/views.py",
    "An app's callback on kanaal autorisaties refreshes its cached applicatie when Open Zaak announces a change.",
)
@pytest.mark.scenario("""
    Given Open Notificaties has an abonnement on kanaal autorisaties with its own callback
    When a client creates an applicatie in Open Zaak's Autorisaties API
    Then Open Notificaties delivers the notificatie about it to its own callback
    And its own callback accepts it
""")
def test_open_notificaties_accepts_the_autorisatie_change_it_delivers(
    request: pytest.FixtureRequest,
    podiumd_env: Environment,
    openzaak_autorisaties: ApiClient,
    registry: ResourceRegistry,
) -> None:
    """Open Notificaties' own callback answers 2xx to the notificatie about a new applicatie."""
    expect_autorisaties_abonnement(request, podiumd_env)
    applicatie = str(make_applicatie(openzaak_autorisaties, registry)["url"])
    statuses = wait_until(
        lambda: delivery_statuses(podiumd_env, CALLBACKS, resource_url=applicatie),
        timeout=DELIVERY_TIMEOUT,
        description=f"Open Notificaties' delivery about applicatie {applicatie} to ...{CALLBACKS}",
    )
    expect_callbacks_accepted(request, statuses)
