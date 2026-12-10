"""A tabel with items in Referentielijsten, whose API is read-only.

Params: action (create, delete), code; for create also naam, optional einddatum (ISO) and items, a list of {code,
naam} with optional begindatum and einddatum (ISO or None; begindatum defaults to now) and aanvullende_gegevens.
Returns {"items": number of items of the tabel}.
"""


def run(params):
    import datetime as dt

    from referentielijsten.api.models import Item
    from referentielijsten.api.models import Tabel

    if params["action"] == "delete":
        Tabel.objects.filter(code=params["code"]).delete()
        return {"items": 0}

    def moment(value):
        return dt.datetime.fromisoformat(value) if value else None

    tabel = Tabel.objects.create(
        code=params["code"], naam=params["naam"], einddatum_geldigheid=moment(params.get("einddatum"))
    )
    now = dt.datetime.now(tz=dt.UTC).isoformat()
    Item.objects.bulk_create(
        Item(
            tabel=tabel,
            code=item["code"],
            naam=item["naam"],
            begindatum_geldigheid=moment(item.get("begindatum", now)),
            einddatum_geldigheid=moment(item.get("einddatum")),
            aanvullende_gegevens=item.get("aanvullende_gegevens"),
        )
        for item in params["items"]
    )
    return {"items": Item.objects.filter(tabel=tabel).count()}
