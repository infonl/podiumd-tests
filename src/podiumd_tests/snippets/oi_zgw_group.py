"""Wiring W4 in Open Inwoner: an API group over the environment's Open Zaak services, so zaken show.

TA seed-oi-bedrading.sh. An environment's own group on that Open Zaak is used as it is; otherwise the suite
creates one. Actions: status, apply, remove. Params: action, group (name of the suite's group), zaken_url
(Open Zaak's zaken API root as Open Inwoner calls it), record ({"group": pk of a created group}).
"""

# include: _oi_group


def run(params):
    from open_inwoner.openzaak.models import ZGWApiGroupConfig

    if params["action"] == "status":
        return {"present": suite_group(params) is not None}
    record = params.get("record") or {}
    if params["action"] == "remove":
        ZGWApiGroupConfig.objects.filter(pk=record.get("group")).delete()
        return {"present": False}
    group = suite_group(params)
    if group is None:
        record = {"group": _create(params).pk}
    elif group.name != params["group"]:
        # A group this step created before the environment had its own.
        ZGWApiGroupConfig.objects.filter(pk=record.get("group")).delete()
        record = {}
    return {"present": True, "record": record}


def _create(params):
    from open_inwoner.openzaak.models import OpenZaakConfig
    from open_inwoner.openzaak.models import ZGWApiGroupConfig
    from zgw_consumers.models import Service

    zaken = Service.objects.get(api_root=params["zaken_url"])
    root = params["zaken_url"].removesuffix("zaken/api/v1/")
    return ZGWApiGroupConfig.objects.create(
        name=params["group"],
        open_zaak_config=OpenZaakConfig.get_solo(),
        zrc_service=zaken,
        drc_service=Service.objects.get(api_root=f"{root}documenten/api/v1/"),
        ztc_service=Service.objects.get(api_root=f"{root}catalogi/api/v1/"),
        # Zaken of an eHerkenning login through Open Zaak 1.20+ filters (TA 141).
        fetch_eherkenning_zaken_with_openzaak_120_params=True,
        # No cached zaak lists: a test's new zaak shows at once.
        cache_zaken_timeout=0,
    )
