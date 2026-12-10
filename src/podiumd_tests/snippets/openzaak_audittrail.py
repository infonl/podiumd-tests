"""The audittrail of an Open Zaak object, oldest first: [resource, actie, gebruikers_id,
gebruikers_weergave, toelichting].

Open Zaak 1.29.3 serves audittrails only to clients with heeft_alle_autorisaties (open-zaak-3). Params: url, the
hoofdobject (zaak, document or besluit).
"""


def run(params):
    from vng_api_common.audittrails.models import AuditTrail

    entries = AuditTrail.objects.filter(hoofd_object=params["url"]).order_by("aanmaakdatum")
    fields = ("resource", "actie", "gebruikers_id", "gebruikers_weergave", "toelichting")
    return [[getattr(entry, field) for field in fields] for entry in entries]
