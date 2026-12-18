"""Included by snippets with `# include: _oi_group`: the API group Open Inwoner shows the test zaken through."""


def suite_group(params):
    # The environment's own group on the same Open Zaak, else the suite's: a second group on one Open Zaak
    # lists every zaak twice and links one of them to a detail page that answers 404.
    from open_inwoner.openzaak.models import ZGWApiGroupConfig

    groups = ZGWApiGroupConfig.objects.filter(zrc_service__api_root=params.get("zaken_url"))
    return groups.exclude(name=params.get("group")).order_by("pk").first() or groups.first()
