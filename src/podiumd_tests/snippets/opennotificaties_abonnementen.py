"""Open Notificaties' abonnementen, read-only, shaped as its API lists them: callbackUrl, kanalen (naam),
sendCloudevents and cloudeventFilters (typeSubstring)."""


def run(_params):
    from nrc.datamodel.models import Abonnement

    found = []
    for abonnement in Abonnement.objects.prefetch_related("filter_groups__kanaal"):
        namen = sorted({group.kanaal.naam for group in abonnement.filter_groups.all()})
        # Open Notificaties before CloudEvents has neither the field nor the filter groups.
        groups = abonnement.cloudevent_filtergroups.all() if hasattr(abonnement, "cloudevent_filtergroups") else []
        found.append(
            {
                "callbackUrl": abonnement.callback_url,
                "kanalen": [{"naam": naam} for naam in namen],
                "sendCloudevents": getattr(abonnement, "send_cloudevents", False),
                "cloudeventFilters": [{"typeSubstring": group.type_substring} for group in groups],
            }
        )
    return found
