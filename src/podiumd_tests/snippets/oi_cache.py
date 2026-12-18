"""Forget Open Inwoner's cached Mijn vragen of a partij and cached zaak lists of identities.

Params: partij (UUID; Open Inwoner before 2.5.0 has no such cache), identifiers (BSN, KvK or RSIN numbers).
A zaak list is cached per Open Zaak base URL and identity, shared by every API group on that Open Zaak.
"""


def run(params):
    from django.core.cache import cache
    from open_inwoner.openklant.services import OpenKlant2Service

    if params.get("partij"):
        service = OpenKlant2Service()
        if hasattr(service, "invalidate_questions_cache"):
            service.invalidate_questions_cache(params["partij"])
    for identifier in params.get("identifiers", []):
        cache.delete_pattern(f"*:zaken:{identifier}:*")
