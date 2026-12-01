"""The ids of the deliveries of the notification about a resource that Open Notificaties still has scheduled.

Params: resource_suffix (the end of the resource's URL, e.g. its uuid: Objecten names its own host in the URL);
callback_url (optional: only the deliveries to that abonnement); dispatch (optional: first run the beat task
execute_notifications once, which queues a send_to_sub task per due delivery).
"""


def run(params):
    from django.apps import apps

    if params.get("dispatch"):
        from nrc.api.tasks import execute_notifications

        execute_notifications()
    scheduled = apps.get_model("datamodel", "ScheduledNotification").objects
    found = scheduled.filter(task_args__resourceUrl__endswith=params["resource_suffix"])
    if params.get("callback_url"):
        found = found.filter(sub__callback_url=params["callback_url"])
    return sorted(found.values_list("id", flat=True))
