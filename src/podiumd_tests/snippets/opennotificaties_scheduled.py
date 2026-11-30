"""How many deliveries of the notification about a resource Open Notificaties still has scheduled.

Params: resource_suffix (the end of the resource's URL, e.g. its uuid: Objecten names its own host in the URL).
"""


def run(params):
    from django.apps import apps

    scheduled = apps.get_model("datamodel", "ScheduledNotification").objects
    return scheduled.filter(task_args__resourceUrl__endswith=params["resource_suffix"]).count()
