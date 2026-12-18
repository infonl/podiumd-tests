"""Payments in Open Formulieren through Ogone (legacy) and Worldline, with podiumd-tests playing both providers.

A form with a price asks for a payment after it is completed. Open Formulieren creates the zaak
right away (ZGW pre-registration: its identificatie is the public reference); with the profile
setting of_wait_for_payment it adds the rest (rollen, status, documents) only once the payment completed.
"""

from __future__ import annotations

import secrets

from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import cast

import pytest

from podiumd_tests.bootstrap.names import OGONE_MERCHANT
from podiumd_tests.bootstrap.names import OGONE_STORE_KEY
from podiumd_tests.bootstrap.names import PREFIX
from podiumd_tests.bootstrap.names import WORLDLINE_MERCHANT
from podiumd_tests.bootstrap.names import WORLDLINE_STORE_KEY
from podiumd_tests.bootstrap.steps import NAW
from podiumd_tests.bootstrap.steps import NAW_DATA
from podiumd_tests.bootstrap.steps import ZGW_REGISTRATION
from podiumd_tests.defects import DefectSymptomError
from podiumd_tests.defects import symptom
from podiumd_tests.openformulieren import form_and_headers
from podiumd_tests.openformulieren import make_form
from podiumd_tests.openformulieren import productaanvraag_registration
from podiumd_tests.openformulieren import registered_zaken
from podiumd_tests.openformulieren import registration_state
from podiumd_tests.openformulieren import submit
from podiumd_tests.openformulieren import wait_for_registration
from podiumd_tests.payments import OGONE_ENDPOINT
from podiumd_tests.payments import WORLDLINE_REDIRECT
from podiumd_tests.payments import form_fields
from podiumd_tests.payments import ogone_feedback
from podiumd_tests.payments import ogone_return_url
from podiumd_tests.payments import ogone_shasign
from podiumd_tests.payments import payment_return
from podiumd_tests.payments import worldline_down
from podiumd_tests.payments import worldline_merchant
from podiumd_tests.payments import worldline_return_url
from podiumd_tests.payments import worldline_webhook
from podiumd_tests.responses import expect_status
from podiumd_tests.seed.objecten import productaanvragen
from podiumd_tests.sources import CONTINUITEIT
from podiumd_tests.sources import regressietestscript
from podiumd_tests.wait import wait_until
from podiumd_tests.workloads import component_versions
from podiumd_tests.zac_productaanvraag import productaanvraag_zaken

if TYPE_CHECKING:
    from collections.abc import Callable

    import requests

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [
    pytest.mark.integration,
    pytest.mark.flow("formulier-betaling"),
    pytest.mark.requires("openformulieren", "openzaak"),
]

REGISTRATION_TIMEOUT = 90
ZGW, PRODUCTAANVRAAG = "zgw", "productaanvraag"
# The fixtures of the productaanvraag objecttype and the productaanvraagtype ZAC starts zaken of.
AANVRAAG_FIXTURES = ("productaanvraag_objecttype", "productaanvraagtype")
PRICE = "12.50"
OGONE, WORLDLINE = "ogone-legacy", "worldline"
OGONE_REMOVED = (4,)
MERCHANTS = {OGONE: OGONE_MERCHANT, WORLDLINE: WORLDLINE_MERCHANT}
STEPS = {OGONE: "openformulieren-ogone", WORLDLINE: "openformulieren-worldline"}
type _Report = tuple[str, str]
# What the provider reports per outcome: Ogone's return URL and STATUS, Worldline's payment status.
OUTCOMES: dict[str, dict[str, _Report]] = {
    OGONE: {
        "paid": ("accept", "9"),
        "uncertain": ("exception", "92"),
        "refused": ("decline", "2"),
        "exception": ("exception", "52"),
        "cancelled": ("cancel", "1"),
        "failure": ("decline", "93"),
    },
    WORLDLINE: {
        "paid": ("", "CAPTURED"),
        "uncertain": ("", "PENDING_CAPTURE"),
        "exception": ("", "REJECTED"),
        "cancelled": ("", "CANCELLED_BY_CONSUMER"),
        "failure": ("", "CANCELLED"),
    },
}


class Payer:
    """An anonymous inwoner who completes the payment form, and the provider for the payments they make."""

    def __init__(
        self, env: Environment, openzaak: ApiClient, registry: ResourceRegistry, form: tuple[str, str]
    ) -> None:
        backend, slug = form
        self.backend: str = backend
        self.env: Environment = env
        self.http: requests.Session = env.session()
        self.openzaak: ApiClient = openzaak
        data = {"omschrijving": slug, **NAW_DATA}
        self.status: JsonObject = submit(
            env, self.http, registry, slug, data, timeout=REGISTRATION_TIMEOUT, registers=False
        )
        # The zaken of the pre-registration, deleted with the submission.
        self.zaken: list[JsonObject] = registered_zaken(env, openzaak, registry, self.status)
        self._headers: dict[str, str] = form_and_headers(self.http, env.profile.urls["openformulieren"], slug)[1]

    @property
    def secret(self) -> str:
        """The test merchant's passphrase or secret."""
        return self.env.credentials.get(OGONE_STORE_KEY if self.backend == OGONE else WORLDLINE_STORE_KEY)

    @property
    def zaak(self) -> JsonObject:
        """The one zaak of the pre-registration."""
        assert len(self.zaken) == 1, f"submission {self.submission}: {len(self.zaken)} zaken"
        return self.zaken[0]

    @property
    def submission(self) -> str:
        """The submission's uuid."""
        return str(self.status["submission"])

    def start(self) -> requests.Response:
        """Start a payment of the submission; Open Formulieren's answer."""
        return self.http.post(str(self.status["paymentUrl"]), json={}, headers=self._headers)

    def request(self) -> JsonObject:
        """A new payment request: {type, url, data}, where Open Formulieren sends the browser."""
        return cast("JsonObject", expect_status(self.start(), HTTPStatus.OK).json())

    def pay(self, outcome: str) -> tuple[str, dict[str, str]]:
        """Pay; the provider reports the outcome. The payment's order reference, and what the form is told."""
        return_url, status = OUTCOMES[self.backend][outcome]
        request = self.request()
        if self.backend == OGONE:
            data = form_fields(request)
            url, reference = ogone_return_url(data, return_url, status, self.secret), data["ORDERID"]
        else:
            url, reference = worldline_return_url(self.env, str(request["url"]), status)
        return reference, payment_return(self.http, url)

    def confirm(self, reference: str) -> None:
        """The provider's webhook: the payment completed."""
        base = self.env.profile.urls["openformulieren"]
        if self.backend == OGONE:
            response = self.http.post(
                f"{base}/payment/{OGONE}/webhook", data=ogone_feedback(reference, "9", self.secret)
            )
        else:
            body, headers = worldline_webhook(reference, "CAPTURED", WORLDLINE_MERCHANT, self.secret)
            response = self.http.post(f"{base}/payment/{WORLDLINE}/webhook", data=body, headers=headers)
        expect_status(response, 200)

    def registration_status(self) -> str:
        """Open Formulieren's registration status of the submission."""
        return registration_state(self.env, self.submission)["status"]

    def registered(self) -> JsonObject:
        """The zaak once the registration finished: with status."""
        wait_for_registration(self.env, self.submission, timeout=REGISTRATION_TIMEOUT)
        return self.openzaak.get(str(self.zaak["url"]))


@pytest.fixture(name="route")
def fixture_route() -> str:
    """How the payment form registers: zgw, or productaanvraag where a test parametrizes route."""
    return ZGW


@pytest.fixture(name="own_merchant")
def fixture_own_merchant() -> bool:  # noqa: FNE005  # named as the fixture
    """Whether the form pays through a Worldline merchant of the test's own, where a test parametrizes own_merchant."""
    return False


@pytest.fixture(name="payment_form")
def fixture_payment_form(  # fixtures
    request: pytest.FixtureRequest,
    podiumd_env: Environment,
    registry: ResourceRegistry,
    need_bootstrap: Callable[..., None],
    route: str,
    own_merchant: bool,  # noqa: FBT001  # a fixture
) -> tuple[str, str]:
    """The payment backend (the test's parameter), and the slug of a form with a price paid through its merchant.

    The merchant is the backend's bootstrap merchant, or with own_merchant the merchant's pspid is the form's slug.
    """
    if not podiumd_env.profile.is_allowed("of_wait_for_payment"):
        pytest.skip("profile setting of_wait_for_payment is off: Open Formulieren registers before the payment")
    backend = str(request.param)
    version = component_versions(podiumd_env, ["openformulieren"]).get("openformulieren")
    if backend == OGONE and version is not None and version >= OGONE_REMOVED:
        pytest.skip("Open Formulieren 4.0 removed the Ogone (legacy) payment plugin")
    need_bootstrap(
        "openformulieren-zgw-group", "openzaak-of-autorisatie", "openformulieren-payment-wait", STEPS[backend]
    )
    slug = registry.tagged(f"betaling-{secrets.token_hex(3)}")
    field = {"type": "textfield", "key": "omschrijving", "label": "Omschrijving"}
    merchant = MERCHANTS[backend]
    if own_merchant:
        merchant = slug
        worldline_merchant(podiumd_env, registry, merchant)
    payment = {"backend": backend, "merchant": merchant, "price": PRICE}
    registration = ZGW_REGISTRATION
    if route == PRODUCTAANVRAAG:
        objecttype, aanvraagtype = (request.getfixturevalue(name) for name in AANVRAAG_FIXTURES)
        registration = productaanvraag_registration(podiumd_env, objecttype, aanvraagtype)
    make_form(podiumd_env, registry, slug, [field, *NAW], registration, payment=payment)
    return backend, slug


@pytest.mark.parametrize(
    "payment_form",
    [
        pytest.param(OGONE, id=OGONE, marks=pytest.mark.tc("OF-021", "INT-008")),
        pytest.param(WORLDLINE, id=WORLDLINE, marks=pytest.mark.tc("OF-054")),
    ],
    indirect=True,
)
@pytest.mark.source("draaiboek OF-021", "A form can carry a payment: the form shows an Ogone payment option.")
@pytest.mark.source("draaiboek INT-008", "Integration check of the Ogone payment provider.")
@pytest.mark.source("draaiboek OF-054", "A form can carry a payment: the form shows a Worldline payment option.")
@pytest.mark.scenario("""
    Given a form in Open Formulieren with a price, paid through a payment provider
    When an inwoner completes the form
    Then Open Formulieren sends the inwoner to the provider with the price of 12.50 euro
    And the registration waits for the payment
    And the zaak in Open Zaak has no status and is not yet paid
""")
def test_form_asks_for_a_payment(
    podiumd_env: Environment, openzaak: ApiClient, registry: ResourceRegistry, payment_form: tuple[str, str]
) -> None:
    """The completed form sends the inwoner to the provider with the price; unpaid, it stops there.

    Ogone gets a form signed for the merchant; Worldline a hosted checkout.
    """
    payer = Payer(podiumd_env, openzaak, registry, payment_form)
    request = payer.request()
    if payer.backend == OGONE:
        data = form_fields(request)
        assert (request["type"], request["url"]) == ("post", OGONE_ENDPOINT)
        assert (data["PSPID"], data["AMOUNT"], data["CURRENCY"]) == (PREFIX, "1250", "EUR")
        assert data["SHASIGN"] == ogone_shasign(data, payer.secret)
    else:
        assert request["type"] == "get"
        assert str(request["url"]).startswith(WORLDLINE_REDIRECT)
    assert payer.registration_status() == "pending"
    assert (payer.zaak["status"], payer.zaak["betalingsindicatie"]) == (None, "nog_niet")


@pytest.mark.parametrize(
    "payment_form",
    [
        pytest.param(OGONE, id=OGONE, marks=pytest.mark.tc("OF-027")),
        pytest.param(WORLDLINE, id=WORLDLINE, marks=pytest.mark.tc("OF-060")),
    ],
    indirect=True,
)
@pytest.mark.source(
    "draaiboek OF-027", "A zaak is created after a successful payment in Ogone's test environment (status 9)."
)
@pytest.mark.source(
    "draaiboek OF-060", "A zaak is created after a successful payment in Worldline's test environment (status 9)."
)
@pytest.mark.scenario("""
    Given an inwoner completed a form in Open Formulieren with a price
    When the payment provider reports the payment as paid
    Then the form tells the inwoner the payment is completed
    And the zaak in Open Zaak gets a status
""")
def test_paid_form_registers_a_zaak(
    podiumd_env: Environment, openzaak: ApiClient, registry: ResourceRegistry, payment_form: tuple[str, str]
) -> None:
    """Once paid, the form shows the payment completed, and the zaak is registered."""
    payer = Payer(podiumd_env, openzaak, registry, payment_form)
    _, told = payer.pay("paid")
    assert told["of_payment_status"] == "completed"
    assert payer.registered()["status"]


@pytest.mark.parametrize(
    ("payment_form", "outcome", "told_status"),
    [
        pytest.param(OGONE, "uncertain", "processing", id="ogone-uncertain", marks=pytest.mark.tc("OF-025")),
        pytest.param(OGONE, "refused", "failed", id="ogone-refused", marks=pytest.mark.tc("OF-026")),
        pytest.param(OGONE, "exception", "processing", id="ogone-exception", marks=pytest.mark.tc("OF-028")),
        pytest.param(OGONE, "cancelled", "failed", id="ogone-cancelled", marks=pytest.mark.tc("OF-023", "OF-029")),
        pytest.param(OGONE, "failure", "failed", id="ogone-failure", marks=pytest.mark.tc("OF-030")),
        pytest.param(WORLDLINE, "uncertain", "processing", id="worldline-uncertain", marks=pytest.mark.tc("OF-059")),
        pytest.param(WORLDLINE, "exception", "failed", id="worldline-exception", marks=pytest.mark.tc("OF-061")),
        pytest.param(
            WORLDLINE, "cancelled", "failed", id="worldline-cancelled", marks=pytest.mark.tc("OF-056", "OF-062")
        ),
        pytest.param(WORLDLINE, "failure", "failed", id="worldline-failure", marks=pytest.mark.tc("OF-063")),
    ],
    indirect=["payment_form"],
)
@pytest.mark.source(
    "draaiboek OF-023, OF-025, OF-026, OF-028, OF-029, OF-030",
    "An uncertain, refused, failed or cancelled Ogone payment gives the user a message or the payment page, and no zaak.",
)
@pytest.mark.source(
    "draaiboek OF-056, OF-059, OF-061, OF-062, OF-063",
    "An uncertain, failed or cancelled Worldline payment gives the user a message or the payment page, and no zaak.",
)
@pytest.mark.scenario("""
    Given an inwoner completed a form in Open Formulieren with a price
    When the payment provider reports the payment as uncertain, refused, failed or cancelled
    Then the form tells the inwoner the payment is processing or failed
    And after a failed payment the inwoner can start a new payment
    And the registration keeps waiting
""")
def test_unpaid_form_tells_the_inwoner_and_registers_nothing(
    podiumd_env: Environment,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    payment_form: tuple[str, str],
    outcome: str,
    told_status: str,
) -> None:
    """The form is told the payment's status, to show a message or the payment again; the registration waits.

    After a failed payment the inwoner can start a new one.
    """
    payer = Payer(podiumd_env, openzaak, registry, payment_form)
    _, told = payer.pay(outcome)
    assert told["of_payment_status"] == told_status
    if told_status == "failed":
        assert payer.request()["url"]
    assert payer.registration_status() == "pending"


@pytest.mark.parametrize(
    "payment_form",
    [
        pytest.param(OGONE, id=OGONE, marks=pytest.mark.tc("OF-025")),
        pytest.param(WORLDLINE, id=WORLDLINE, marks=pytest.mark.tc("OF-059")),
    ],
    indirect=True,
)
@pytest.mark.source("draaiboek OF-025", "An Ogone payment with status 92 'payment uncertain' is handled.")
@pytest.mark.source("draaiboek OF-059", "A Worldline payment with status 92 'payment uncertain' is handled.")
@pytest.mark.scenario("""
    Given an inwoner completed a form in Open Formulieren with a price
    When the payment provider reports the payment as uncertain
    And the provider later confirms the payment
    Then the form first tells the inwoner the payment is processing
    And the zaak in Open Zaak gets a status after the confirmation
""")
def test_uncertain_payment_registers_once_the_provider_confirms_it(
    podiumd_env: Environment, openzaak: ApiClient, registry: ResourceRegistry, payment_form: tuple[str, str]
) -> None:
    """After an uncertain payment, the provider's webhook reports it completed: then the zaak is registered."""
    payer = Payer(podiumd_env, openzaak, registry, payment_form)
    reference, told = payer.pay("uncertain")
    assert told["of_payment_status"] == "processing"
    payer.confirm(reference)
    assert payer.registered()["status"]


@pytest.mark.parametrize(
    "route",
    [
        pytest.param(
            ZGW,
            marks=pytest.mark.xfail(
                strict=True,
                raises=DefectSymptomError,
                reason="[open-formulieren-5] Open Formulieren's (3.5.5, 3.5.8, 4.0.2) ZGW registration creates the zaak"
                " when the form is completed, before the payment (pre-registration), also with"
                " wait_for_payment_to_register; the draaiboek expects no zaak",
            ),
        ),
        pytest.param(PRODUCTAANVRAAG, marks=pytest.mark.requires("objecten", "opennotificaties", "zac")),
    ],
)
@pytest.mark.parametrize("payment_form", [OGONE, WORLDLINE], indirect=True)
@pytest.mark.tc("OF-022")
@pytest.mark.source("draaiboek OF-022", "A form that is not paid does not end up as a zaak in ZAC.")
@pytest.mark.source(regressietestscript("Formulier"), "Een niet betaald formulier komt niet terecht in ZAC")
@pytest.mark.scenario("""
    Given a form in Open Formulieren with a price that registers a zaak, or a productaanvraag for ZAC
    When an inwoner completes the form without paying
    Then no zaak exists in Open Zaak
    And no productaanvraag exists in Objecten, from which ZAC would start one
""")
def test_unpaid_form_leaves_no_zaak(
    request: pytest.FixtureRequest,
    podiumd_env: Environment,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    payment_form: tuple[str, str],
    route: str,
) -> None:
    """A completed form that is not paid creates no zaak and no productaanvraag, so ZAC shows none."""
    payer = Payer(podiumd_env, openzaak, registry, payment_form)
    if route == PRODUCTAANVRAAG:
        kenmerk = str(payer.status["publicReference"])
        assert payer.registration_status() == "pending"
        assert productaanvragen(request.getfixturevalue("objecten"), kenmerk) == []
        assert productaanvraag_zaken(request.getfixturevalue("openzaak_productaanvraag"), kenmerk) == []
    with symptom():
        assert [zaak["identificatie"] for zaak in payer.zaken] == []


@pytest.mark.xfail(
    strict=True,
    raises=DefectSymptomError,
    reason="[open-formulieren-4] with wait_for_payment_to_register on, Open Formulieren (3.5.5, 3.5.8, 4.0.2) skips its payment status update"
    " (update_submission_payment_status), so the pre-registered zaak stays betalingsindicatie nog_niet after"
    " the payment; not yet reported upstream",
)
@pytest.mark.parametrize("payment_form", [OGONE, WORLDLINE], indirect=True)
@pytest.mark.tc("OF-024")
@pytest.mark.source(
    "draaiboek OF-024",
    "The exact status of the payment (successful, uncertain, partial) is visible at the zaak in ZAC.",
)
@pytest.mark.scenario("""
    Given an inwoner completed a form in Open Formulieren with a price
    When the payment provider reports the payment as paid
    Then the zaak in Open Zaak is marked fully paid
""")
def test_zaak_of_a_paid_form_is_marked_paid(
    podiumd_env: Environment, openzaak: ApiClient, registry: ResourceRegistry, payment_form: tuple[str, str]
) -> None:
    """The zaak of a paid form shows it is fully paid, which ZAC displays."""
    payer = Payer(podiumd_env, openzaak, registry, payment_form)
    payer.pay("paid")
    zaak = payer.registered()
    with symptom():
        wait_until(
            lambda: openzaak.get(str(zaak["url"]))["betalingsindicatie"] == "geheel",
            timeout=REGISTRATION_TIMEOUT,
            description=f"zaak {zaak['identificatie']} marked fully paid",
        )


@pytest.mark.tc("CONT-060")
@pytest.mark.xfail(
    raises=DefectSymptomError,
    reason="[open-formulieren-10] Open Formulieren 4.0.10 answers the payment start with HTTP 500 'Failed to retrieve"
    " redirect URL from payment provider' while Worldline is unavailable; not yet reported upstream",
)
@pytest.mark.parametrize("own_merchant", [True])
@pytest.mark.parametrize("payment_form", [WORLDLINE], indirect=True)
@pytest.mark.source(
    "draaiboek CONT-060",
    "With the payment provider unavailable, the user gets a message and can pay later; the zaak shows it is not paid.",
)
@pytest.mark.source(
    CONTINUITEIT,
    "Formulier: Betalingen kunnen niet verricht worden, de gebruiker krijgt een gebruiksvriendelijke melding, er wordt"
    " een optie tot achteraf betalen gegeven. De zaak wordt wel aangemaakt, waarbij in het zaakafhandelsysteem"
    " duidelijk is dat er nog niet betaald is.",
)
@pytest.mark.scenario("""
    Given a form in Open Formulieren with a price, paid through Worldline
    And Worldline is down
    When an inwoner completes the form and starts the payment
    Then Open Formulieren answers that the payment provider gave no payment page, without a server error
    And the zaak in Open Zaak has no status and is not yet paid
    When Worldline is back and the inwoner starts the payment again and pays
    Then the zaak gets a status
""")
def test_payment_can_be_made_once_the_provider_is_back(
    podiumd_env: Environment, openzaak: ApiClient, registry: ResourceRegistry, payment_form: tuple[str, str]
) -> None:
    """While Worldline is down the payment cannot start and the registration waits; once it is back, it can."""
    payer = Payer(podiumd_env, openzaak, registry, payment_form)
    with worldline_down(podiumd_env, payment_form[1]):
        refused = payer.start()
    assert "payment provider" in str(refused.json().get("detail")), (refused.status_code, refused.text)
    assert payer.registration_status() == "pending"
    assert (payer.zaak["status"], payer.zaak["betalingsindicatie"]) == (None, "nog_niet")
    _, told = payer.pay("paid")
    assert told["of_payment_status"] == "completed"
    assert payer.registered()["status"]
    with symptom():
        assert refused.status_code < HTTPStatus.INTERNAL_SERVER_ERROR, (refused.status_code, refused.text)
