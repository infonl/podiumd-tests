"""Fields of singleton configuration models (django-solo): read, set to a value, or linked to a Service.

Params: action (read, status, apply, remove), configs ({"module.Model": {field: value, or {"service": slug} for a
zgw_consumers Service}}), record ({"old": {field: value}, "applied": {field: value}}, of a Service field its pk).
apply records each field's old value before changing it, and the value it set; remove restores a recorded field while
it still holds that value, as the profile setting behind it may have changed since. A field without an applied value
(a record {field: old value}) is restored unconditionally. Field names are unique within one call. read returns
{field: value}.
"""


def run(params):
    action = params["action"]
    configs = {path: _config(path) for path in params["configs"]}
    if action == "read":
        pairs = [(configs[path], field) for path, fields in params["configs"].items() for field in fields]
        return {field: getattr(config, field) for config, field in pairs}
    record = _with_applied(params.get("record") or {})
    changed = {path: [] for path in configs}
    states = []
    for path, fields in params["configs"].items():
        for field, wanted in fields.items():
            state, attr = _field(action, configs[path], field, wanted, record)
            states.append(state)
            if attr:
                changed[path].append(attr)
    if action == "status":
        return {"present": all(state is True for state in states)}
    # Only the changed fields: a full save would also write fields an environment's own tooling set since we read them.
    for path, config in configs.items():
        if changed[path]:
            config.save(update_fields=changed[path])
    return {"present": action == "apply", "record": record, "notes": [note for note in states if isinstance(note, str)]}


def _with_applied(record):
    return record if "old" in record else {"old": record, "applied": {}}


def _config(path):
    from importlib import import_module

    module, model = path.rsplit(".", 1)
    return getattr(import_module(module), model).get_solo()


def _field(action, config, field, wanted, record):
    """Set (apply) or restore (remove) one field; whether it held the wanted value (or a note), and the attr changed."""
    attr, value = _service(field, wanted["service"]) if isinstance(wanted, dict) else (field, wanted)
    if attr is None:
        return f"no zgw_consumers Service {wanted['service']}: {field} stays unlinked", None
    current = getattr(config, attr)
    old, applied = record["old"], record["applied"]
    if action == "apply" and current != value:
        old.setdefault(field, current)
        applied[field] = value
        setattr(config, attr, value)
        return False, attr
    if action == "remove" and field in old and (field not in applied or current == applied[field]):
        setattr(config, attr, old[field])
        return current == value, attr
    return current == value, None


def _service(field, slug):
    """Return the attribute and pk that link the field to the Service; (None, None) when it does not exist."""
    from zgw_consumers.models import Service

    service = Service.objects.filter(slug=slug).first()
    return (None, None) if service is None else (f"{field}_id", service.pk)
