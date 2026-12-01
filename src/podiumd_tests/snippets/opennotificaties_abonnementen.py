"""Open Notificaties' abonnementen, read-only, shaped as its API lists them: callbackUrl and kanalen (naam)."""


def run(_params):
    from nrc.datamodel.models import Abonnement

    found = []
    for abonnement in Abonnement.objects.prefetch_related("filter_groups__kanaal"):
        namen = sorted({group.kanaal.naam for group in abonnement.filter_groups.all()})
        found.append({"callbackUrl": abonnement.callback_url, "kanalen": [{"naam": naam} for naam in namen]})
    return found
