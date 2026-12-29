"""Open Notificaties test data; every factory registers its deleter."""

from __future__ import annotations

from typing import TYPE_CHECKING
from typing import cast

from podiumd_tests.django_snippets import run_snippet
from podiumd_tests.json_data import entries
from podiumd_tests.wait import wait_until

if TYPE_CHECKING:
    from collections.abc import Iterable
    from collections.abc import Sequence

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.registry import ResourceRegistry

DELETE_TIMEOUT = 30
# What Open Notificaties sends as Authorization to the callback; the receiver records it.
CALLBACK_AUTH = "Bearer ptest-callback"
OI_WEBHOOK = "/api/openzaak/notifications/webhook/zaken"


def abonnement_body(
    callback_url: str, kanaal: str, filters: dict[str, str], auth: str = CALLBACK_AUTH, *, cloudevents: bool = False
) -> dict[str, object]:
    """Return an abonnement on one kanaal; auth is the Authorization header the callback gets.

    cloudevents: Open Notificaties delivers each notificatie as a CloudEvent, when the publisher gave it a source.
    """
    body: dict[str, object] = {
        "callbackUrl": callback_url,
        "auth": auth,
        "kanalen": [{"naam": kanaal, "filters": filters}],
    }
    return {**body, "sendCloudevents": True} if cloudevents else body


def cloudevent_abonnement_body(callback_url: str, type_substrings: Iterable[str], auth: str) -> dict[str, object]:
    """Return an abonnement on the CloudEvents whose type contains one of type_substrings (Open VTB's, for example)."""
    filters = [{"typeSubstring": type_substring} for type_substring in type_substrings]
    return {"callbackUrl": callback_url, "auth": auth, "sendCloudevents": True, "cloudeventFilters": filters}


def make_abonnement(  # noqa: PLR0913  # the abonnement's fields
    opennotificaties: ApiClient,
    registry: ResourceRegistry,
    callback_url: str,
    kanaal: str,
    filters: dict[str, str],
    *,
    cloudevents: bool = False,
) -> JsonObject:
    """Create an abonnement on one kanaal, sending to callback_url; see abonnement_body."""
    body = abonnement_body(callback_url, kanaal, filters, cloudevents=cloudevents)
    return _subscribe(opennotificaties, registry, body)


def make_cloudevent_abonnement(
    opennotificaties: ApiClient, registry: ResourceRegistry, callback_url: str, *type_substrings: str
) -> JsonObject:
    """Create an abonnement on the CloudEvents whose type contains one of type_substrings, sending to callback_url."""
    return _subscribe(
        opennotificaties, registry, cloudevent_abonnement_body(callback_url, type_substrings, CALLBACK_AUTH)
    )


def _subscribe(opennotificaties: ApiClient, registry: ResourceRegistry, body: dict[str, object]) -> JsonObject:
    """Create the abonnement; cleanup deletes it."""
    created = opennotificaties.post("abonnement", body)
    url = str(created["url"])
    registry.add(f"abonnement {url}", lambda: delete_abonnement(opennotificaties, url))
    return created


def delivery_attempts(env: Environment) -> int:
    """Return how often Open Notificaties sends a notificatie to an abonnement that refuses it: 1 plus its retries."""
    retries = run_snippet(env.kube, env.deployment_for("opennotificaties"), "opennotificaties_max_retries", {})
    return 1 + int(str(retries))


def abonnementen(env: Environment) -> list[JsonObject]:
    """Return Open Notificaties' abonnementen as its API lists them, read in the cluster without the suite's client."""
    found = run_snippet(env.kube, env.deployment_for("opennotificaties"), "opennotificaties_abonnementen", {})
    return cast("list[JsonObject]", found)


def delivery_statuses(
    env: Environment, callback_suffix: str, *, resource_url: str = "", kanaal: str = "", last: int = 0
) -> list[int | None]:
    """Return the HTTP statuses of Open Notificaties' deliveries to the abonnement whose callback URL ends with
    callback_suffix, oldest first; None for a failed connection.

    resource_url and kanaal narrow them to one resource or kanaal; last keeps the most recent ones. Open Notificaties
    logs deliveries only with LOG_NOTIFICATIONS_IN_DB.
    """
    params: dict[str, object] = {
        "callback_suffix": callback_suffix,
        "resource_url": resource_url,
        "kanaal": kanaal,
        "last": last,
    }
    found = run_snippet(env.kube, env.deployment_for("opennotificaties"), "opennotificaties_deliveries", params)
    return cast("list[int | None]", found)


def _sent_to(listed: Sequence[JsonObject], callback_path: str) -> list[JsonObject]:
    return [abonnement for abonnement in listed if str(abonnement.get("callbackUrl", "")).endswith(callback_path)]


def subscribed_kanalen(listed: Sequence[JsonObject], callback_path: str) -> set[str]:
    """Return the kanalen of the listed abonnementen whose callback URL ends with callback_path."""
    return {
        str(kanaal.get("naam"))
        for abonnement in _sent_to(listed, callback_path)
        for kanaal in entries(abonnement.get("kanalen"))
    }


def oi_notifications_missing(env: Environment) -> str | None:
    """Skip reason when Open Notificaties does not call Open Inwoner's webhook on kanaal zaken, else None."""
    if "zaken" in subscribed_kanalen(abonnementen(env), OI_WEBHOOK):
        subscribed = run_snippet(env.kube, env.deployment_for("openinwoner"), "oi_notifications", {})
        if cast("dict[str, bool]", subscribed)["present"]:
            return None
    return f"Open Inwoner gets no zaken notifications on {env.profile.name}: the environment owner subscribes it"


def is_sent_cloudevents(listed: Sequence[JsonObject], callback_path: str, event_type: str) -> bool:
    """Whether a listed abonnement sends CloudEvents of event_type to a callback URL ending with callback_path."""
    return any(
        str(event_filter.get("typeSubstring")) in event_type
        for abonnement in _sent_to(listed, callback_path)
        if abonnement.get("sendCloudevents")
        for event_filter in entries(abonnement.get("cloudeventFilters"))
    )


def delete_abonnement(opennotificaties: ApiClient, url: str) -> None:
    """DELETE an abonnement, retrying while Open Notificaties answers 500.

    Open Notificaties 1.16.2 answers 500 (ForeignKeyViolation on datamodel_schedulednotification)
    while a delivery to the abonnement is still scheduled.
    """

    def is_deleted() -> bool:
        opennotificaties.delete(url)
        return True

    wait_until(is_deleted, timeout=DELETE_TIMEOUT, description=f"DELETE {url}")


def scheduled_deliveries(env: Environment, resource_suffix: str, callback_url: str = "") -> int:
    """Return how many deliveries about the resource (URL ending in resource_suffix) Open Notificaties has scheduled.

    With callback_url, only those to that abonnement.
    """
    return len(_scheduled(env, {"resource_suffix": resource_suffix, "callback_url": callback_url}))


def dispatch_deliveries(env: Environment, resource_suffix: str, callback_url: str) -> list[int]:
    """Have Open Notificaties queue every due delivery of the environment now; return the ids of those about the
    resource to callback_url.

    The ids are the first argument of the send_to_sub tasks queued for them.
    """
    return _scheduled(env, {"resource_suffix": resource_suffix, "callback_url": callback_url, "dispatch": True})


def _scheduled(env: Environment, params: dict[str, object]) -> list[int]:
    found = run_snippet(env.kube, env.deployment_for("opennotificaties"), "opennotificaties_scheduled", params)
    return [int(str(number)) for number in cast("list[object]", found)]
