"""Chains: changes in Open Zaak, Open Klant and Objecten reach subscribers through Open Notificaties.

Ported from TA regression 19, 25, 26, 27, 30, 33, 34, 37, 42, 45 and 46. Each test subscribes
callbacks of its own on the mock server (infra/mock-server) and matches the
notifications by their hoofdObject, so parallel tests and other subscribers do not interfere.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from podiumd_tests.bootstrap.names import ITA_OBJECTTYPES
from podiumd_tests.bootstrap.names import OPENZAAK_TEST_KANAAL
from podiumd_tests.bootstrap.names import TEST_CATALOGUS_RSIN
from podiumd_tests.json_data import section
from podiumd_tests.kube import MANAGE_PY
from podiumd_tests.mock_server import cloudevent
from podiumd_tests.mock_server import notification
from podiumd_tests.responses import url_host
from podiumd_tests.seed.objecten import make_object
from podiumd_tests.seed.objecten import objecttype_url
from podiumd_tests.seed.openklant import close_internetaak
from podiumd_tests.seed.openklant import make_internetaak
from podiumd_tests.seed.openklant import make_klantcontact
from podiumd_tests.seed.openklant import make_partij
from podiumd_tests.seed.opennotificaties import make_abonnement
from podiumd_tests.seed.opennotificaties import make_cloudevent_abonnement
from podiumd_tests.seed.openzaak import BESLUIT_VERWERKT
from podiumd_tests.seed.openzaak import DOCUMENT_GEREGISTREERD
from podiumd_tests.seed.openzaak import HANDELINGEN
from podiumd_tests.seed.openzaak import ZAAK_GEREGISTREERD
from podiumd_tests.seed.openzaak import cloudevents_off
from podiumd_tests.seed.openzaak import link_document
from podiumd_tests.seed.openzaak import make_document
from podiumd_tests.seed.openzaak import make_rol
from podiumd_tests.seed.openzaak import make_status
from podiumd_tests.seed.openzaak import make_substatus
from podiumd_tests.seed.openzaak import make_zaak
from podiumd_tests.seed.openzaak import registreer_document
from podiumd_tests.seed.openzaak import registreer_zaak
from podiumd_tests.seed.openzaak import run_handelingen
from podiumd_tests.seed.openzaak import verwerk_besluit
from podiumd_tests.sources import GEGEVENSLAAG
from podiumd_tests.sources import SUBSTATUS

if TYPE_CHECKING:
    from collections.abc import Callable

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.mock_server import Callback
    from podiumd_tests.seed.openzaak import ZaaktypeParts
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [
    pytest.mark.integration,
    pytest.mark.flow("notificaties"),
    pytest.mark.requires("openzaak", "opennotificaties"),
]

# Open Zaak and Open Klant send through a Celery task, and Open Notificaties delivers through another.
DELIVERY_TIMEOUT = 90
# The test catalogus's zaken and documenten only.
OWN = {"bronorganisatie": TEST_CATALOGUS_RSIN}


def notified(callback: Callback, match: Callable[[JsonObject], bool], description: str) -> JsonObject:
    """The body of the first matching notification the callback got."""
    return section(callback.wait_for(match, timeout=DELIVERY_TIMEOUT, description=description), "body")


@pytest.mark.source(
    "TA regression/25-abonnement-filter.spec.ts",
    "Only the subscriber whose abonnement filter matches the vertrouwelijkheidaanduiding gets the callback.",
)
@pytest.mark.scenario("""
    Given two subscribers in Open Notificaties, one for openbaar and one for vertrouwelijk zaken
    When an openbaar and a vertrouwelijk zaak are created in Open Zaak
    Then each subscriber gets the notification of its own zaak
    And the vertrouwelijk subscriber does not get the openbaar zaak
""")
def test_kenmerk_filter_selects_the_subscriber(
    openzaak: ApiClient,
    opennotificaties: ApiClient,
    registry: ResourceRegistry,
    test_zaaktype: JsonObject,
    new_callback: Callable[..., Callback],
) -> None:
    """Only the subscriber whose filter matches the vertrouwelijkheidaanduiding gets the zaak (TA reg-25)."""
    openbaar, vertrouwelijk = new_callback(), new_callback()
    for callback, va in ((openbaar, "openbaar"), (vertrouwelijk, "vertrouwelijk")):
        make_abonnement(opennotificaties, registry, callback.url, "zaken", {**OWN, "vertrouwelijkheidaanduiding": va})
    zaaktype = str(test_zaaktype["url"])
    open_zaak = make_zaak(openzaak, registry, zaaktype, vertrouwelijkheidaanduiding="openbaar")
    notified(openbaar, notification("zaken", "zaak", "create", open_zaak["url"]), "the openbaar zaak")
    # A later zaak for the other subscriber: once it arrived, the first one would have too.
    secret = make_zaak(openzaak, registry, zaaktype, vertrouwelijkheidaanduiding="vertrouwelijk")
    notified(vertrouwelijk, notification("zaken", "zaak", "create", secret["url"]), "the vertrouwelijk zaak")
    assert not any(notification("zaken", "zaak", "create", open_zaak["url"])(e) for e in vertrouwelijk.received())


@pytest.mark.core
@pytest.mark.source(
    "TA regression/19-notificaties-e2e.spec.ts",
    "A zaak created in Open Zaak is published through Open Notificaties and reaches the webhook receiver.",
)
@pytest.mark.source(
    "TA regression/26-multi-subscriber.spec.ts", "One zaak event reaches two independent subscribers on kanaal zaken."
)
@pytest.mark.scenario("""
    Given two subscribers on kanaal zaken in Open Notificaties
    When a zaak is created in Open Zaak
    Then both subscribers get the same notification
    And it names the zaak and its zaaktype
""")
def test_every_subscriber_gets_the_notification(
    openzaak: ApiClient,
    opennotificaties: ApiClient,
    registry: ResourceRegistry,
    test_zaaktype: JsonObject,
    new_callback: Callable[..., Callback],
) -> None:
    """Two subscribers on kanaal zaken (as ZAC and the portal) get the same create notification (TA reg-19, 26)."""
    callbacks = [new_callback(), new_callback()]
    for callback in callbacks:
        make_abonnement(opennotificaties, registry, callback.url, "zaken", OWN)
    zaak = make_zaak(openzaak, registry, str(test_zaaktype["url"]))
    match = notification("zaken", "zaak", "create", zaak["url"])
    first, second = (notified(c, match, "the zaak's create notification") for c in callbacks)
    core = ("kanaal", "resource", "actie", "hoofdObject", "resourceUrl", "kenmerken")
    assert {k: first[k] for k in core} == {k: second[k] for k in core}
    assert first["resourceUrl"] == zaak["url"]
    assert section(first, "kenmerken")["zaaktype"] == test_zaaktype["url"]


@pytest.mark.source(
    "TA regression/27-status-event-keten.spec.ts",
    "A subscriber on kanaal zaken gets both the zaak-create and the status-create event.",
)
@pytest.mark.source(SUBSTATUS, "Open Zaak announces a new substatus on kanaal zaken, so a portal can show it.")
@pytest.mark.source(
    "TA regression/30-rol-event.spec.ts", "Adding a rol to a zaak publishes a rol-create event on kanaal zaken."
)
@pytest.mark.source(
    "TA regression/33-zaak-update-event.spec.ts", "A PATCH on a zaak publishes a partial_update event on kanaal zaken."
)
@pytest.mark.source(
    "TA regression/34-zio-events.spec.ts",
    "Linking a document to a zaak publishes a zaakinformatieobject-create event on kanaal zaken.",
)
@pytest.mark.source(
    "TA regression/46-rol-delete-event.spec.ts", "Deleting a rol publishes a destroy event on kanaal zaken."
)
@pytest.mark.scenario("""
    Given a subscriber on kanaal zaken in Open Notificaties
    When a zaak in Open Zaak gets a status, a substatus, a rol, a change and a document, and loses the rol
    Then the subscriber gets a notification of each change, naming the changed object
""")
def test_zaak_changes_are_notified_with_their_resource(
    openzaak: ApiClient,
    opennotificaties: ApiClient,
    registry: ResourceRegistry,
    callback: Callback,
    parts: ZaaktypeParts,
) -> None:
    """Status, substatus, rol, update, document link and rol removal each reach kanaal zaken (TA reg-27, 30, 33, 34, 46)."""
    make_abonnement(opennotificaties, registry, callback.url, "zaken", OWN)
    zaak = make_zaak(openzaak, registry, parts.zaaktype)
    status = make_status(openzaak, zaak, str(parts.statustypen[0]["url"]))
    substatus = make_substatus(openzaak, zaak, registry.tagged("substatus"))
    rol = make_rol(openzaak, registry, zaak, parts.roltypen["initiator"], inpBsn="999990019")
    openzaak.patch(str(zaak["url"]), {"toelichting": registry.tagged("gewijzigd")})
    koppeling = link_document(openzaak, registry, zaak, make_document(openzaak, registry, parts.informatieobjecttype))
    openzaak.delete(str(rol["url"]))
    expected = [
        ("status", "create", status["url"]),
        ("substatus", "create", substatus["url"]),
        ("rol", "create", rol["url"]),
        ("zaak", "partial_update", zaak["url"]),
        ("zaakinformatieobject", "create", koppeling["url"]),
        ("rol", "destroy", rol["url"]),
    ]
    for resource, actie, url in expected:
        body = notified(callback, notification("zaken", resource, actie, zaak["url"]), f"{resource} {actie}")
        assert body["resourceUrl"] == url


def received_cloudevent(callback: Callback, event_type: str, subject: object) -> JsonObject:
    """The first CloudEvent of this type about subject (a uuid) the callback got."""
    entry = callback.wait_for(cloudevent(event_type, str(subject)), timeout=DELIVERY_TIMEOUT, description=event_type)
    return section(entry, "body")


@pytest.mark.requires("cluster")
@pytest.mark.source(GEGEVENSLAAG, "In Open Notificaties an abonnement can take CloudEvents instead of notificaties.")
@pytest.mark.scenario("""
    Given a subscriber on kanaal zaken in Open Notificaties that takes CloudEvents
    When a zaak is registered in Open Zaak, suspended, extended, updated and closed
    Then the subscriber gets a CloudEvent of the new zaak, of each status and of the resultaat
    And each names Open Zaak as its source and the zaak as its hoofdObject
""")
def test_cloudevent_subscriber_gets_the_zaak_notificaties(
    podiumd_env: Environment,
    openzaak: ApiClient,
    opennotificaties: ApiClient,
    registry: ResourceRegistry,
    callback: Callback,
    closable: ZaaktypeParts,
) -> None:
    """Open Notificaties delivers Open Zaak's notificaties as CloudEvents such as nl.overheid.zaken.zaak.create."""
    make_abonnement(opennotificaties, registry, callback.url, "zaken", OWN, cloudevents=True)
    created = registreer_zaak(
        openzaak, registry, closable, make_document(openzaak, registry, closable.informatieobjecttype)
    )
    zaak = section(created, "zaak")
    answers = run_handelingen(openzaak, registry, zaak, closable)
    expected = [
        ("zaak", zaak),
        ("resultaat", section(answers["zaak_afsluiten"], "resultaat")),
        *(("status", section(answer, "status")) for answer in (created, *answers.values())),
    ]
    source = podiumd_env.variable("openzaak", "NOTIFICATIONS_SOURCE")
    for resource, made in expected:
        event = received_cloudevent(callback, f"nl.overheid.zaken.{resource}.create", made["uuid"])
        assert (event["source"], section(event, "data")["hoofdObject"]) == (source, zaak["url"]), resource


@pytest.mark.requires("cluster")
@pytest.mark.source(GEGEVENSLAAG, "Open Zaak sends a CloudEvent for each of its handelingen.")
@pytest.mark.scenario("""
    Given Open Zaak sends CloudEvents of its own
    And a subscriber in Open Notificaties on Open Zaak's zaak, document and besluit events
    When a zaak is registered, gets a document and a besluit, and is suspended, extended, updated and closed
    Then the subscriber gets the CloudEvent of each handeling about its zaak, document or besluit, from Open Zaak
""")
def test_handelingen_send_their_cloudevents(
    podiumd_env: Environment,
    openzaak: ApiClient,
    opennotificaties: ApiClient,
    registry: ResourceRegistry,
    callback: Callback,
    closable: ZaaktypeParts,
) -> None:
    """Each handeling's CloudEvent arrives with its zaak, document or besluit as subject and Open Zaak as source."""
    reason = cloudevents_off(podiumd_env)
    if reason:
        pytest.skip(reason)
    filters = ("nl.overheid.zaken.zaak-", DOCUMENT_GEREGISTREERD, BESLUIT_VERWERKT)
    make_cloudevent_abonnement(opennotificaties, registry, callback.url, *filters)
    created = registreer_zaak(
        openzaak, registry, closable, make_document(openzaak, registry, closable.informatieobjecttype)
    )
    zaak = section(created, "zaak")
    document = section(
        registreer_document(openzaak, registry, zaak, closable.informatieobjecttype), "enkelvoudiginformatieobject"
    )
    besluit = section(verwerk_besluit(openzaak, registry, zaak, closable.besluittype, document), "besluit")
    run_handelingen(openzaak, registry, zaak, closable)
    expected = [
        (DOCUMENT_GEREGISTREERD, document["uuid"]),
        (BESLUIT_VERWERKT, besluit["uuid"]),
        *((event_type, zaak["uuid"]) for event_type in (ZAAK_GEREGISTREERD, *HANDELINGEN.values())),
    ]
    source = podiumd_env.variable("openzaak", "NOTIFICATIONS_SOURCE")
    for event_type, subject in expected:
        assert received_cloudevent(callback, event_type, subject)["source"] == source, event_type


@pytest.mark.source(
    "TA regression/34-zio-events.spec.ts", "Creating a document publishes an event on kanaal documenten."
)
@pytest.mark.scenario("""
    Given a subscriber on kanaal documenten in Open Notificaties
    When a document is created in Open Zaak
    Then the subscriber gets a notification about the document
""")
def test_document_is_notified_on_kanaal_documenten(
    openzaak: ApiClient,
    opennotificaties: ApiClient,
    registry: ResourceRegistry,
    callback: Callback,
    parts: ZaaktypeParts,
) -> None:
    """A new document reaches kanaal documenten, apart from the zaken (TA reg-34)."""
    make_abonnement(opennotificaties, registry, callback.url, "documenten", OWN)
    document = make_document(openzaak, registry, parts.informatieobjecttype)
    match = notification("documenten", "enkelvoudiginformatieobject", "create", document["url"])
    notified(callback, match, "the document's create notification")


@pytest.mark.requires("openklant")
@pytest.mark.source(
    "TA regression/37-ok2-partij-events.spec.ts",
    "Creating and changing a partij in Open Klant publish events on kanaal partijen.",
)
@pytest.mark.scenario("""
    Given a subscriber on kanaal partijen in Open Notificaties
    When a partij is created and changed in Open Klant
    Then the subscriber gets a notification of both
""")
def test_partij_changes_are_notified(
    openklant: ApiClient, opennotificaties: ApiClient, registry: ResourceRegistry, callback: Callback
) -> None:
    """Creating and changing a partij reach kanaal partijen (TA reg-37)."""
    make_abonnement(opennotificaties, registry, callback.url, "partijen", {})
    partij = make_partij(openklant, registry)
    openklant.patch(str(partij["url"]), {"indicatieActief": False})
    for actie in ("create", "partial_update"):
        notified(callback, notification("partijen", "partij", actie, partij["url"]), f"partij {actie}")


@pytest.mark.requires("openklant")
@pytest.mark.source(
    "TA regression/45-internetaak-event.spec.ts",
    "Creating an internetaak and changing its status publish events on kanaal internetaken.",
)
@pytest.mark.scenario("""
    Given a subscriber on kanaal internetaken in Open Notificaties
    When an internetaak is created and completed in Open Klant
    Then the subscriber gets a notification of both
""")
def test_internetaak_changes_are_notified(
    openklant: ApiClient, opennotificaties: ApiClient, registry: ResourceRegistry, callback: Callback
) -> None:
    """Creating an internetaak and completing it reach kanaal internetaken (TA reg-45)."""
    make_abonnement(opennotificaties, registry, callback.url, "internetaken", {})
    taak = make_internetaak(openklant, registry, make_klantcontact(openklant, registry), [])
    close_internetaak(openklant, taak)
    for actie in ("create", "partial_update"):
        notified(callback, notification("internetaken", "internetaak", actie, taak["url"]), f"internetaak {actie}")


@pytest.mark.source(
    "TA regression/42-notif-retry.spec.ts",
    "Open Notificaties retries delivery to a subscriber that first answers 500, so the event arrives eventually.",
)
@pytest.mark.scenario("""
    Given a subscriber in Open Notificaties that refuses its first notification
    When a zaak is created in Open Zaak
    Then Open Notificaties delivers the notification again
    And the subscriber accepts it the second time
""")
def test_failed_delivery_is_retried(
    openzaak: ApiClient,
    opennotificaties: ApiClient,
    registry: ResourceRegistry,
    test_zaaktype: JsonObject,
    new_callback: Callable[..., Callback],
) -> None:
    """A subscriber that answers 500 gets the notification again and then accepts it (TA reg-42)."""
    callback = new_callback(answer="fail-first")
    # A vertrouwelijkheidaanduiding no other test uses: another test's notification must not take the 500.
    only = {**OWN, "vertrouwelijkheidaanduiding": "beperkt_openbaar"}
    make_abonnement(opennotificaties, registry, callback.url, "zaken", only)
    zaak = make_zaak(openzaak, registry, str(test_zaaktype["url"]), vertrouwelijkheidaanduiding="beperkt_openbaar")
    match = notification("zaken", "zaak", "create", zaak["url"])
    callback.wait_for(lambda e: match(e) and e.get("status") == 204, timeout=DELIVERY_TIMEOUT, description="redelivery")
    assert [e.get("status") for e in callback.received() if match(e)] == [500, 204]


# Objecten names a PATCH partial_update, a PUT update.
CHANGES = ("update", "partial_update")


@pytest.mark.requires("objecten", "cluster")
@pytest.mark.source(
    "upstream maykinmedia/objects-api docs/api/_assets/objects-api.postman_collection.json",
    "Create object: Objecten publishes the new object on Open Notificaties' kanaal objecten.",
)
@pytest.mark.source(
    "POO Externe Taak POC: JSON Schema en End-to-End Flow Demonstratie",
    "A form updates the task's object; Objecten's notification of the update is what the task's creator acts on.",
)
@pytest.mark.source(
    "upstream maykinmedia/open-object src/objects/tests/v2/test_notifications_send.py",
    "test_send_notif_delete_object: deleting an object is notified on kanaal objecten.",
)
@pytest.mark.source(
    "Jira DS-7388",
    "The objectType kenmerk of Objecten's notification names the objecttype at Objecten's own address.",
)
@pytest.mark.scenario("""
    Given a subscriber on kanaal objecten in Open Notificaties
    When an object is created in Objecten
    Then the subscriber gets a notification that names the object's objecttype at Objecten's address
    When the object's data is changed
    Then the subscriber gets a notification of the change of that object
    When the object is deleted
    Then the subscriber gets a notification of its deletion
""")
def test_object_is_notified_on_kanaal_objecten(
    podiumd_env: Environment,
    objecten: ApiClient,
    opennotificaties: ApiClient,
    registry: ResourceRegistry,
    callback: Callback,
) -> None:
    """A new, a changed and a deleted object reach kanaal objecten, the new one with its objecttype as kenmerk.

    Open Formulieren's objects API registration and the productaanvraag chain depend on it.
    """
    make_abonnement(opennotificaties, registry, callback.url, "objecten", {})
    afdeling = objecttype_url(podiumd_env, ITA_OBJECTTYPES[0])
    created = make_object(objecten, registry, afdeling, {"identificatie": registry.tagged("afdeling"), "naam": "x"})
    body = notified(
        callback, notification("objecten", "object", "create", created["url"]), "the object's create notification"
    )
    kenmerk = str(section(body, "kenmerken").get("objectType"))
    assert (kenmerk, url_host(kenmerk)) == (afdeling, url_host(podiumd_env.profile.urls["objecten"]))
    record = section(created, "record")
    changed = {
        "typeVersion": record["typeVersion"],
        "startAt": record["startAt"],
        "data": {**section(record, "data"), "naam": "y"},
    }
    objecten.patch(str(created["url"]), {"record": changed})
    notified(
        callback,
        lambda entry: any(notification("objecten", "object", actie, created["url"])(entry) for actie in CHANGES),
        "the object's change notification",
    )
    objecten.delete(str(created["url"]))
    notified(
        callback, notification("objecten", "object", "destroy", created["url"]), "the object's delete notification"
    )


@pytest.mark.requires("cluster")
@pytest.mark.source(
    "upstream open-zaak/open-zaak docs/installation/post_install.rst",
    "After installation, `manage.py send_test_notification` shows that Open Zaak publishes on Open Notificaties.",
)
@pytest.mark.scenario("""
    Given a subscriber on kanaal test in Open Notificaties
    When Open Zaak sends its test notification
    Then Open Zaak reports the notification as sent
    And the subscriber gets the test notification
""")
def test_open_zaak_test_notification_reaches_a_subscriber(
    podiumd_env: Environment,
    opennotificaties: ApiClient,
    registry: ResourceRegistry,
    callback: Callback,
    need_bootstrap: Callable[..., None],
) -> None:
    """Open Zaak's send_test_notification publishes with its own credentials and Open Notificaties delivers it."""
    need_bootstrap("opennotificaties-kanalen")
    make_abonnement(opennotificaties, registry, callback.url, OPENZAAK_TEST_KANAAL, {})
    deployment = podiumd_env.deployment_for("openzaak")
    output = podiumd_env.kube.exec(deployment, "python", MANAGE_PY, "send_test_notification", timeout=120)
    assert "Notification successfully sent" in output
    # The command's fixed hoofdObject and resource.
    notified(
        callback, notification(OPENZAAK_TEST_KANAAL, "test", "create", "https://example.com"), "the test notification"
    )
