"""Open Inwoner's configuration of the test zaaktype: contact form and document upload on.

Only the suite's own zaaktype, instead of TA's zgw_import_data of every catalogus. The URLs
come from the Catalogi API of the API group (wiring W4). Every other API group whose Catalogi
API has the same catalogus gets the same configuration: Mijn zaken lists a zaak once per group,
so a group without it shows the zaak without contact form or upload. Actions: status, apply, remove.
Params: action, group (name of the suite's API group), zaken_url, domein, rsin, identificatie, iot_omschrijving,
record ({"created": [[model, pk]], "changed": [[model, pk, {field: old value}]]}), which remove
undoes. Optional, apply only: notify, the portal's mail on each status and on a document of the
informatieobjecttype, on or off, which also configures each statustype; fields ({"zaaktype", "iot" or
"statustype": {field: value}}), fields of those configurations (statustype only with notify).
"""

# include: _oi_group

import contextlib

ENABLED = {"zaaktype": {"contact_form_enabled": True}, "iot": {"document_upload_enabled": True}}


def run(params):
    from open_inwoner.openzaak.models import ZGWApiGroupConfig
    from zgw_consumers.client import build_client

    models = _models()
    record = params.get("record") or {}
    if params["action"] == "remove":
        _remove(models, record)
        return {"present": False}
    group = suite_group(params)
    if group is None:
        return _without_group(params)
    targets = [(group, _types(build_client(group.ztc_service), params))]
    for other in ZGWApiGroupConfig.objects.exclude(pk=group.pk):
        # A group without the test catalogus (LookupError) or unreachable (requests errors are OSErrors).
        with contextlib.suppress(LookupError, OSError):
            targets.append((other, _types(build_client(other.ztc_service), params)))
    if params["action"] == "status":
        present = all(_target_present(models, types) for _, types in targets)
        return {"present": present}
    record.setdefault("created", [])
    record.setdefault("changed", [])
    for target, types in targets:
        _apply(models, record, target, types)
        _settings(models, record, params, types)
    return {"present": True, "record": record}


def _settings(models, record, params, types):
    found = _found(models, *types)
    fields = params.get("fields") or {}
    if "notify" in params:
        _notify(models, record, found, types[1], params["notify"], fields.get("statustype") or {})
    for key in ("zaaktype", "iot"):
        _enable(record, key, found[key], fields.get(key) or {})


def _without_group(params):
    # Without the suite's API group (step openinwoner-zgw-group) nothing of this step can be in place.
    if params["action"] == "status":
        return {"present": False}
    msg = f"no API group on {params['zaken_url']}: run bootstrap step openinwoner-zgw-group first"
    raise LookupError(msg)


def _apply(models, record, group, types):
    catalogus, zaaktype, iot = types
    found = _found(models, catalogus, zaaktype, iot)
    if found["catalogus"] is None:
        found["catalogus"] = _create(
            models,
            record,
            "catalogus",
            url=catalogus["url"],
            domein=catalogus["domein"],
            rsin=catalogus["rsin"],
            service=group.ztc_service,
        )
    if found["zaaktype"] is None:
        found["zaaktype"] = _create(
            models,
            record,
            "zaaktype",
            catalogus=found["catalogus"],
            identificatie=zaaktype["identificatie"],
            omschrijving=zaaktype["omschrijving"],
            urls=[zaaktype["url"]],
        )
    if found["iot"] is None:
        found["iot"] = _create(
            models,
            record,
            "iot",
            zaaktype_config=found["zaaktype"],
            informatieobjecttype_url=iot["url"],
            omschrijving=iot["omschrijving"],
            zaaktype_uuids=[zaaktype["uuid"]],
        )
    _enable(record, "zaaktype", found["zaaktype"], ENABLED["zaaktype"])
    _enable(
        record,
        "iot",
        found["iot"],
        {**ENABLED["iot"], "zaaktype_uuids": sorted({*_value(found["iot"], "zaaktype_uuids"), zaaktype["uuid"]})},
    )


def _notify(models, record, found, zaaktype, notify, statustype_fields):  # noqa: PLR0913, PLR0917  # the record and the settings
    _enable(record, "iot", found["iot"], {"document_notification_enabled": notify})
    for url in zaaktype["statustypen"]:
        config = models["statustype"].objects.filter(zaaktype_config=found["zaaktype"], statustype_url=url).first()
        if config is None:
            fields = {
                "zaaktype_config": found["zaaktype"],
                "statustype_url": url,
                "omschrijving": zaaktype["omschrijvingen"].get(url, ""),
                "zaaktype_uuids": [zaaktype["uuid"]],
            }
            config = _create(models, record, "statustype", **fields)
        _enable(record, "statustype", config, {"notify_status_change": notify, **statustype_fields})


def _models():
    from open_inwoner.openzaak.models import CatalogusConfig
    from open_inwoner.openzaak.models import ZaakTypeConfig
    from open_inwoner.openzaak.models import ZaakTypeInformatieObjectTypeConfig
    from open_inwoner.openzaak.models import ZaakTypeStatusTypeConfig

    return {
        "catalogus": CatalogusConfig,
        "zaaktype": ZaakTypeConfig,
        "iot": ZaakTypeInformatieObjectTypeConfig,
        "statustype": ZaakTypeStatusTypeConfig,
    }


def _types(client, params):
    def first(path, **query):
        response = client.get(path, params=query)
        response.raise_for_status()
        results = response.json()["results"]
        if not results:
            msg = f"no {path} with {query} in the Catalogi API"
            raise LookupError(msg)
        return results[0]

    catalogus = first("catalogussen", domein=params["domein"], rsin=params["rsin"])
    zaaktype = first("zaaktypen", catalogus=catalogus["url"], identificatie=params["identificatie"])
    zaaktype["uuid"] = zaaktype["url"].rstrip("/").rsplit("/", 1)[-1]
    statustypen = client.get("statustypen", params={"zaaktype": zaaktype["url"]})
    statustypen.raise_for_status()
    # Open Inwoner's admin searches a statustype configuration by its omschrijving, as its importer sets it.
    zaaktype["omschrijvingen"] = {
        statustype["url"]: statustype["omschrijving"] for statustype in statustypen.json()["results"]
    }
    iot = first("informatieobjecttypen", catalogus=catalogus["url"], omschrijving=params["iot_omschrijving"])
    return catalogus, zaaktype, iot


def _found(models, catalogus, zaaktype, iot):
    found = {"catalogus": models["catalogus"].objects.filter(url=catalogus["url"]).first()}
    found["zaaktype"] = (
        models["zaaktype"]
        .objects.filter(catalogus__url=catalogus["url"], identificatie=zaaktype["identificatie"])
        .first()
    )
    found["iot"] = (
        models["iot"].objects.filter(zaaktype_config=found["zaaktype"], informatieobjecttype_url=iot["url"]).first()
        if found["zaaktype"]
        else None
    )
    return found


def _present(found, zaaktype):
    if found["zaaktype"] is None or found["iot"] is None:
        return False
    enabled = all(_fields_set(found[key], fields) for key, fields in ENABLED.items())
    return enabled and zaaktype["uuid"] in _value(found["iot"], "zaaktype_uuids")


def _create(models, record, key, **fields):
    instance = models[key].objects.create(**fields)
    record["created"].append([key, instance.pk])
    return instance


def _enable(record, key, instance, fields):
    current = {field: _value(instance, field) for field in fields}
    old = {field: found for field, found in current.items() if found != fields[field]}
    if not old:
        return
    if [key, instance.pk] not in record["created"]:
        record["changed"].append([key, instance.pk, old])
    for field in old:
        setattr(instance, field, fields[field])
    instance.save()


def _target_present(models, types):
    return _present(_found(models, *types), types[1])


def _fields_set(instance, fields):
    return all(getattr(instance, field) == value for field, value in fields.items())


def _value(instance, field):
    # zaaktype_uuids holds UUID objects and a date field a date; the record and the comparisons use strings.
    value = getattr(instance, field)
    if field == "zaaktype_uuids":
        return sorted(str(uuid) for uuid in value)
    return value.isoformat() if hasattr(value, "isoformat") else value


def _remove(models, record):
    for key, pk, old in record.get("changed", []):
        models[key].objects.filter(pk=pk).update(**old)
    # Children before parents: the order of creation reversed.
    for key, pk in reversed(record.get("created", [])):
        models[key].objects.filter(pk=pk).delete()
