"""Forget Open Inwoner's cached Mijn vragen of a partij and cached zaak lists of identities.

Params: partij (UUID; Open Inwoner before 2.5.0 has no such cache), identifiers (BSN, KvK or RSIN numbers).
A zaak list is cached per Open Zaak base URL and identity, shared by every API group on that Open Zaak. Open Inwoner
2.5.1 quotes the identity in the key (`:zaken:'999990019':`), older versions do not.
"""


def run(params):
    from django.core.cache import cache
    from open_inwoner.openklant.services import OpenKlant2Service

    if params.get("partij"):
        service = OpenKlant2Service()
        if hasattr(service, "invalidate_questions_cache"):
            service.invalidate_questions_cache(params["partij"])
    for identifier in params.get("identifiers", []):
        for key in (identifier, repr(identifier)):
            cache.delete_pattern(f"*:zaken:{key}:*")
