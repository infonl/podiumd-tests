"""Chain: a gemeente chooses who informs the burger of a zaak: the portal (Open Inwoner), the bronsysteem (OMC) or both.

Open Zaak → Open Notificaties → OMC → Notify (the mock server), and → Open Inwoner (abonnement: bootstrap wiring
openinwoner-notifications, or the environment owner's) → Mailpit. The portal's choice is per zaaktype: its statustype and informatieobjecttype
configuration in Open Inwoner. Open Inwoner mails no first status, so each test sets a second one.
"""

from __future__ import annotations

import uuid

from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest

from podiumd_tests.bootstrap.oi_notifications import oi_notifications_missing
from podiumd_tests.bootstrap.omc import notify_mock_missing
from podiumd_tests.mailpit import forget_mails
from podiumd_tests.mailpit import own_address
from podiumd_tests.mailpit import quoted
from podiumd_tests.mailpit import received_message
from podiumd_tests.mailpit import search
from podiumd_tests.omc import EMAIL
from podiumd_tests.omc import MAIL_TIMEOUT
from podiumd_tests.omc import make_inwoner_zaak
from podiumd_tests.omc import notify_request
from podiumd_tests.openinwoner import OI_MANUAL
from podiumd_tests.openinwoner import OI_TESTSCRIPT
from podiumd_tests.openinwoner import PORTAAL
from podiumd_tests.openinwoner import action_deadline
from podiumd_tests.openinwoner import configure_zaaktype
from podiumd_tests.openinwoner import make_account
from podiumd_tests.openinwoner import notification_outcome
from podiumd_tests.seed.catalogi import ZaaktypeTypes
from podiumd_tests.seed.catalogi import make_published_zaaktype
from podiumd_tests.seed.openzaak import link_document
from podiumd_tests.seed.openzaak import make_document
from podiumd_tests.seed.openzaak import make_status
from podiumd_tests.seed.openzaak import zaaktype_parts
from podiumd_tests.wait import wait_until

if TYPE_CHECKING:
    from collections.abc import Callable

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.openzaak import ZaaktypeParts
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [
    pytest.mark.integration,
    pytest.mark.flow("portaal-notificaties"),
    pytest.mark.requires("openinwoner", "omc", "openzaak", "openklant", "opennotificaties", "mailpit"),
]

# A status between the first and the eindstatus; informeren on each.
TYPES = ("Ontvangen", "In behandeling", "Afgehandeld")


@dataclass(frozen=True)
class InwonerZaak:
    """A zaak with its first status, whose initiator has a portal account and a digitaal adres in Open Klant."""

    parts: ZaaktypeParts
    zaak: JsonObject
    adres: str


@pytest.fixture(name="inwoner_zaak")
def fixture_inwoner_zaak(  # fixtures
    podiumd_env: Environment,
    need_bootstrap: Callable[..., None],
    openzaak: ApiClient,
    openklant: ApiClient,
    registry: ResourceRegistry,
    selectielijst_zaaktype: JsonObject,
    parts: ZaaktypeParts,
) -> Callable[..., InwonerZaak]:
    """make(portal, ...): a zaak of a new zaaktype for which the portal's notifications are on or off.

    informeren: the statustypen inform the initiator; action_required: each status asks the initiator to act;
    voorkeur: the initiator's account wants zaak notifications.
    """
    need_bootstrap("openinwoner-zgw-group", "omc-abonnement", "infra-mock-server")
    reason = oi_notifications_missing(podiumd_env) or notify_mock_missing(podiumd_env)
    if reason:
        pytest.skip(reason)

    def make(
        *, portal: bool, informeren: bool = True, action_required: bool = False, voorkeur: bool = True
    ) -> InwonerZaak:
        types = ZaaktypeTypes(
            statustypen=TYPES, informeren=informeren, informatieobjecttypen=(parts.informatieobjecttype,)
        )
        zaaktype = make_published_zaaktype(podiumd_env, openzaak, registry, selectielijst_zaaktype, types)
        statustype = {"action_required": action_required}
        configure_zaaktype(podiumd_env, registry, str(zaaktype["identificatie"]), notify=portal, statustype=statustype)
        own = zaaktype_parts(openzaak, zaaktype)
        adres = own_address(registry)
        forget_mails(podiumd_env, registry, f"to:{quoted(adres)}")
        zaak, bsn = make_inwoner_zaak(openzaak, openklant, registry, own, adres)
        make_account(podiumd_env, registry, bsn, adres, notifications=voorkeur)
        first = make_status(openzaak, zaak, str(own.statustypen[0]["url"]))
        # Open Inwoner skips the initial status only while it is the zaak's sole status; handled later, it would
        # report the next status, and the next status's own notification becomes a duplicate.
        portal_outcome(podiumd_env, str(first["url"]))
        return InwonerZaak(own, zaak, adres)

    return make


def portal_outcome(env: Environment, resource_url: str) -> JsonObject:
    """Open Inwoner's record of the notification about the resource, once it handled it (notification_outcome)."""

    def handled() -> JsonObject | None:
        outcome = notification_outcome(env, resource_url)
        return outcome if outcome and outcome["status"] in {"success", "failed", "skipped"} else None

    return wait_until(handled, timeout=MAIL_TIMEOUT, interval=2, description=f"Open Inwoner handles {resource_url}")


@pytest.mark.tc("OI-043")
@pytest.mark.parametrize(
    ("portal", "informeren", "voorkeur", "skipped"),
    [
        pytest.param(False, True, True, "'notify_status_change' is False", id="zaaktype"),
        pytest.param(
            True,
            False,
            True,
            "status_type.informeren is false",
            id="statustype",
            marks=pytest.mark.source(
                OI_MANUAL, "14.10.1: without the eSuite workaround, StatusType.informeren decides who is notified."
            ),
        ),
        pytest.param(
            True,
            True,
            False,
            "no users have case notifications enabled",
            id="voorkeur",
            marks=[
                pytest.mark.tc("OI-048"),
                pytest.mark.source(PORTAAL, "Notificaitevoorkeur mogelijkheid uit kunnnen schakelen"),
            ],
        ),
    ],
)
@pytest.mark.source("draaiboek OI-043", "A gemeente can choose to notify through the bronsysteem only.")
@pytest.mark.scenario("""
    Given a zaak whose initiator has a portal account and an e-mail address in Open Klant
    And the portal's mail is off for its zaaktype or for the initiator, or its statustypen inform nobody
    When the zaak gets its next status
    Then OMC asks Notify to send the zaak-updated e-mail when the statustype informs
    And the portal handles the change without sending a mail
""")
def test_portal_does_not_mail_a_status_it_does_not_report(
    podiumd_env: Environment,
    openzaak: ApiClient,
    mailpit: ApiClient,
    inwoner_zaak: Callable[..., InwonerZaak],
    portal: bool,  # noqa: FBT001  # a parameter
    informeren: bool,  # noqa: FBT001  # a parameter
    voorkeur: bool,  # noqa: FBT001  # a parameter
    skipped: str,
) -> None:
    """With the portal's notifications off for the zaaktype, informeren off or the inwoner's preference off, no mail."""
    made = inwoner_zaak(portal=portal, informeren=informeren, voorkeur=voorkeur)
    status = make_status(openzaak, made.zaak, str(made.parts.statustypen[1]["url"]))
    if informeren:
        # Without informeren OMC stops too (test_status_without_informeren_is_not_mailed).
        notify_request(podiumd_env, EMAIL, made.adres, "NOTIFY_TEMPLATEID_EMAIL_ZAAKUPDATE")
    outcome = portal_outcome(podiumd_env, str(status["url"]))
    assert skipped in str(outcome["output"] or outcome["error"])
    assert search(mailpit, f"to:{quoted(made.adres)}") == []


@pytest.mark.tc("OI-041", "OI-044")
@pytest.mark.parametrize(
    "action_required",
    [
        pytest.param(False, id="status"),
        pytest.param(
            True,
            id="actie-nodig",
            marks=pytest.mark.source(
                OI_MANUAL,
                "14.10.2: a status with Actie nodig mails that the inwoner must act, by today plus the action"
                " deadline (15 days by default, 14.3.1).",
            ),
        ),
    ],
)
@pytest.mark.source("draaiboek OI-044", "A gemeente can choose to notify through both the portal and the bronsysteem.")
@pytest.mark.source(
    OI_TESTSCRIPT,
    "D2 Open bij een installatie met ZGW-notificaties de notificatierecords in de beheeromgeving: het nieuwe record"
    " heeft een UUID als sleutel.",
)
@pytest.mark.source(
    OI_TESTSCRIPT, "F14 Bekijk een verwerkte notificatie in de beheeromgeving: de uitkomst staat op het record."
)
@pytest.mark.scenario("""
    Given a zaaktype whose status changes the portal reports, with or without Actie nodig
    And a zaak of it whose initiator has a portal account and an e-mail address in Open Klant
    When the zaak gets its next status
    Then OMC asks Notify to send the zaak-updated e-mail
    And the portal mails the initiator that the zaak was updated
    And with Actie nodig the mail asks for documents by today plus 15 days
    And the portal's record of the notification has a UUID and says it mailed one user
""")
def test_portal_and_omc_both_inform(
    podiumd_env: Environment,
    openzaak: ApiClient,
    mailpit: ApiClient,
    registry: ResourceRegistry,
    inwoner_zaak: Callable[..., InwonerZaak],
    action_required: bool,  # noqa: FBT001  # a parameter
) -> None:
    """With the portal's notifications on for the zaaktype, both OMC and the portal inform of a status change."""
    made = inwoner_zaak(portal=True, action_required=action_required)
    status = make_status(openzaak, made.zaak, str(made.parts.statustypen[1]["url"]))
    notify_request(podiumd_env, EMAIL, made.adres, "NOTIFY_TEMPLATEID_EMAIL_ZAAKUPDATE")
    message = received_message(mailpit, registry, timeout=MAIL_TIMEOUT, to=made.adres)
    html = str(message["HTML"])
    assert str(made.zaak["identificatie"]) in html
    assert ("(actie vereist)" in str(message["Subject"])) is action_required
    if action_required:
        assert action_deadline() in html
    outcome = portal_outcome(podiumd_env, str(status["url"]))
    assert uuid.UUID(str(outcome["id"]))
    assert (outcome["status"], "emailed_users=1" in str(outcome["output"])) == ("success", True), outcome


@pytest.mark.tc("OI-042")
@pytest.mark.source("draaiboek OI-042", "The portal notifies the burger of a new document on their zaak.")
@pytest.mark.scenario("""
    Given a zaaktype whose new documents the portal reports
    And a zaak of it whose initiator has a portal account
    When a definitive, public document is added to the zaak
    Then the portal mails the initiator that the zaak was updated
""")
def test_new_document_mails_through_the_portal(
    openzaak: ApiClient,
    mailpit: ApiClient,
    registry: ResourceRegistry,
    inwoner_zaak: Callable[..., InwonerZaak],
) -> None:
    """A definitive, public document on the zaak makes the portal mail the initiator."""
    made = inwoner_zaak(portal=True)
    document = make_document(openzaak, registry, made.parts.informatieobjecttype, status="definitief")
    link_document(openzaak, registry, made.zaak, document)
    message = received_message(mailpit, registry, timeout=MAIL_TIMEOUT, to=made.adres)
    assert str(made.zaak["identificatie"]) in str(message["HTML"])
