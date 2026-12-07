"""Read-only: the Services that config fields reference. Params: references ([{model, field, where}]), optional key.

Returns, per reference, one entry per row of model (filtered by where): the referenced Service's
name, or with key its API key (header_value without "Token "), or None when the field is unset. An empty field
means the rows are Services themselves.
"""


def run(params):
    from django.apps import apps

    found = []
    for reference in params["references"]:
        rows = apps.get_model(reference["model"])._default_manager.filter(**reference["where"])
        services = [getattr(row, reference["field"]) if reference["field"] else row for row in rows]
        found.append([_described(service, params.get("key")) if service else None for service in services])
    return found


def _described(service, key):
    if key:
        return (service.header_value or "").removeprefix("Token ").strip()
    return service.slug or service.label
