"""The HTTP statuses of Open Notificaties' deliveries to an abonnement, oldest first.

Params: callback_suffix (the end of the abonnement's callback URL); optional resource_url and kanaal of the
notificatie, and last (keep only the most recent ones). Open Notificaties logs deliveries only with
LOG_NOTIFICATIONS_IN_DB; a failed connection has status null.
"""


def run(params):
    from django.apps import apps

    deliveries = apps.get_model("datamodel", "NotificatieResponse").objects.filter(
        abonnement__callback_url__endswith=params["callback_suffix"]
    )
    if params.get("resource_url"):
        deliveries = deliveries.filter(notificatie__forwarded_msg__resourceUrl=params["resource_url"])
    if params.get("kanaal"):
        deliveries = deliveries.filter(notificatie__forwarded_msg__kanaal=params["kanaal"])
    newest = deliveries.order_by("-id")
    if params.get("last"):
        newest = newest[: params["last"]]
    return [delivery.response_status for delivery in reversed(list(newest))]
