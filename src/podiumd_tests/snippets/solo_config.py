"""Fields of singleton configuration models (django-solo): read, set to a value, or linked to a Service.

Params: action (read, status, apply, remove), configs ({"module.Model": {field: value, or {"service": slug} for a
zgw_consumers Service}}), record. Record mode: apply records each field's old value (of a Service field its old
pk) before changing it; remove restores a recorded field while it still holds what apply set. The record is keyed
by field name, so field names are unique within one call. read returns {field: value}.
"""


def run(params):
    action = params["action"]
    configs = {path: _config(path) for path in params["configs"]}
    if action == "read":
        pairs = [(configs[path], field) for path, fields in params["configs"].items() for field in fields]
        return {field: getattr(config, field) for config, field in pairs}
    record = params.get("record") or {}
    states = [
        _field(action, configs[path], field, wanted, record)
        for path, fields in params["configs"].items()
        for field, wanted in fields.items()
    ]
    if action == "status":
        return {"present": all(state is True for state in states)}
    for config in configs.values():
        config.save()
    return {"present": action == "apply", "record": record, "notes": [note for note in states if isinstance(note, str)]}


def _config(path):
    from importlib import import_module

    module, model = path.rsplit(".", 1)
    return getattr(import_module(module), model).get_solo()


def _field(action, config, field, wanted, record):
    """Set (apply) or restore (remove) one field; whether it held the wanted value, or a note."""
    attr, value = _service(field, wanted["service"]) if isinstance(wanted, dict) else (field, wanted)
    if attr is None:
        return f"no zgw_consumers Service {wanted['service']}: {field} stays unlinked"
    current = getattr(config, attr)
    if action == "apply" and current != value:
        record.setdefault(field, current)
        setattr(config, attr, value)
    elif action == "remove" and field in record and current == value:
        setattr(config, attr, record[field])
    return current == value


def _service(field, slug):
    """Return the attribute and pk that link the field to the Service; (None, None) when it does not exist."""
    from zgw_consumers.models import Service

    service = Service.objects.filter(slug=slug).first()
    return (None, None) if service is None else (f"{field}_id", service.pk)
