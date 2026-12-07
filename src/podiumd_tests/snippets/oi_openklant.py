"""Wiring W6 and W8 in Open Inwoner: Open Klant 2 as klantensysteem, and the contact flow on it.

TA seed-oi-openklant2.sh and seed-oi-contactflow.sh. Actions: status, apply, remove, and read (params
fields: OpenKlant2Config field names, dotted for a related object's such as service.auth_type; their values as
text). Params:
action, api_root, token (apply only), config (OpenKlant2Config fields: mijn_vragen_kanaal,
mijn_vragen_actor, ...), subjects (ContactFormSubject names), group (the suite's
ZGWApiGroupConfig, whose klant_backend takes a question about a zaak), record ({"service":
created pk, "config": old field values or null when created, "subjects": [created pks],
"klanten": old KlantenSysteemConfig values, "group": [pk, old klant_backend]}), which remove
restores exactly. An environment that already has a Service for api_root keeps it, with its own token.
"""

SLUG = "ptest-bootstrap-openklant2"
KLANTEN = {"primary_backend": "openklant2", "register_contact_via_api": True}
BACKEND = "openklant2"


def run(params):
    from open_inwoner.openklant.models import KlantenSysteemConfig
    from open_inwoner.openklant.models import OpenKlant2Config
    from open_inwoner.openzaak.models import ZGWApiGroupConfig

    config = OpenKlant2Config.objects.first()
    klanten = KlantenSysteemConfig.get_solo()
    group = ZGWApiGroupConfig.objects.filter(name=params.get("group")).first()
    if params["action"] == "read":
        return {field: str(_attribute(config, field)) for field in params["fields"]}
    if params["action"] == "status":
        return {"present": _present(params, config, klanten, group)}
    record = params.get("record") or {}
    if params["action"] == "remove":
        _remove(record, config, klanten)
        return {"present": False}
    config = _configure(params, record, config or OpenKlant2Config(), existed=config is not None)
    record["subjects"] = record.get("subjects", []) + _subjects(params["subjects"], config)
    if "klanten" not in record:
        record["klanten"] = {field: getattr(klanten, field) for field in KLANTEN}
    for field, value in KLANTEN.items():
        setattr(klanten, field, value)
    klanten.save()
    if group is not None:
        record.setdefault("group", [group.pk, group.klant_backend])
        group.klant_backend = BACKEND
        group.save()
    return {"present": True, "record": record}


def _attribute(config, path):
    value = config
    for name in path.split("."):
        value = getattr(value, name, "")
    return value


def _present(params, config, klanten, group):
    service = None if config is None else config.service
    linked = service is not None and service.api_root == params.get("api_root")
    if linked and service.slug == SLUG:
        linked = service.secret == params.get("token")
    backend = group is None or group.klant_backend == BACKEND
    klanten_set = _fields_set(klanten, KLANTEN)
    config_set = config is not None and _fields_set(config, params["config"])
    return bool(linked and backend and klanten_set and config_set)


def _fields_set(config, wanted):
    return all(getattr(config, field) == value for field, value in wanted.items())


def _configure(params, record, config, *, existed):
    """Point the Open Klant 2 config at the service with the contact flow settings; record its old fields once."""
    service = _service(params, record)
    if "config" not in record:
        record["config"] = _snapshot(config) if existed else None
    config.service = service
    for field, value in params["config"].items():
        setattr(config, field, value)
    config.save()
    return config


def _service(params, record):
    from zgw_consumers.constants import APITypes
    from zgw_consumers.constants import AuthTypes
    from zgw_consumers.models import Service

    own = Service.objects.filter(api_root=params["api_root"]).exclude(slug=SLUG).first()
    if own is not None:
        # The environment's own Service for this Open Klant: api_root is unique, and its credentials stay as they are.
        return own
    service, created = Service.objects.update_or_create(
        slug=SLUG,
        defaults={
            "label": "podiumd-tests Open Klant 2",
            "api_type": APITypes.orc,
            "api_root": params["api_root"],
            "auth_type": AuthTypes.api_key,
            "header_key": "Authorization",
            "header_value": f"Token {params['token']}",
            # Open Inwoner's Open Klant client sends this one, as "Token <secret>".
            "secret": params["token"],
        },
    )
    if created:
        record["service"] = service.pk
    return service


def _snapshot(config):
    fields = config._meta.concrete_fields
    return {field.attname: getattr(config, field.attname) for field in fields if field.attname != "id"}


def _subjects(names, config):
    from open_inwoner.openklant.models import ContactFormSubject

    existing = set(ContactFormSubject.objects.filter(openklant_config=config).values_list("subject", flat=True))
    return [
        ContactFormSubject.objects.create(subject=name, openklant_config=config).pk
        for name in names
        if name not in existing
    ]


def _remove(record, config, klanten):
    from open_inwoner.openklant.models import ContactFormSubject
    from zgw_consumers.models import Service

    ContactFormSubject.objects.filter(pk__in=record.get("subjects", [])).delete()
    for field, value in (record.get("klanten") or {}).items():
        setattr(klanten, field, value)
    klanten.save()
    if config is not None and "config" in record:
        if record["config"] is None:
            config.delete()
        else:
            for field, value in record["config"].items():
                setattr(config, field, value)
            config.save()
    from open_inwoner.openzaak.models import ZGWApiGroupConfig

    if record.get("group"):
        pk, backend = record["group"]
        ZGWApiGroupConfig.objects.filter(pk=pk).update(klant_backend=backend)
    Service.objects.filter(pk=record.get("service")).delete()
