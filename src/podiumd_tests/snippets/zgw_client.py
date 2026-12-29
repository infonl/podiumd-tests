"""Bootstrap step: a ZGW JWT client of the suite (vng_api_common Applicatie and JWTSecret).

Actions: status, apply (replaces the client), remove. Params: action, client_id,
secret (apply only), scopes ({component: [scope, ...]}, plain autorisaties), and in
Open Zaak optionally catalogus, rights limited to the test catalogus:
{domein, rsin, owns (creates the catalogus; on remove deletes it with all its zaken),
components ({component: [scope prefix, ...]}), exclude (scope words left out), max_va, and optionally also
(domeinen of further catalogi with the same rights)}; and
optionally zaaktypen, Zaken API rights on every version of zaaktypen the environment owns:
{identificaties, scopes, max_va, base_url (Open Zaak's URL as the client calls it), and optionally
document_scopes: Documenten API rights on those zaaktypen's informatieobjecttypen, besluit_scopes: Besluiten API
rights on their besluittypen}.
"""


def run(params):
    from vng_api_common.authorizations.models import Applicatie
    from vng_api_common.authorizations.models import Autorisatie
    from vng_api_common.models import JWTSecret

    client_id = params["client_id"]
    applicaties = Applicatie.objects.filter(client_ids__contains=[client_id])
    secrets = JWTSecret.objects.filter(identifier=client_id)
    catalogus_params = params.get("catalogus")
    if params["action"] == "status":
        return {"present": _present(params, applicaties, secrets)}
    if params["action"] == "remove":
        removed = _delete(applicaties) + secrets.delete()[0]
        if catalogus_params and catalogus_params["owns"]:
            removed += _remove_catalogus(catalogus_params)
        return {"removed": removed}
    _delete(applicaties)
    applicatie = Applicatie.objects.create(label=client_id, client_ids=[client_id], heeft_alle_autorisaties=False)
    for component, scopes in params["scopes"].items():
        if scopes:
            Autorisatie.objects.create(applicatie=applicatie, component=component, scopes=scopes)
    if catalogus_params:
        _catalogus_autorisaties(applicatie, catalogus_params)
    notes = _zaaktype_autorisaties(applicatie, params["zaaktypen"]) if params.get("zaaktypen") else []
    JWTSecret.objects.update_or_create(identifier=client_id, defaults={"secret": params["secret"]})
    return {"present": True, "notes": notes}


def _delete(applicaties):
    """Delete the applicaties; in Open Zaak send a destroy notification first.

    Without it Open Notificaties keeps its copy, and refuses the next applicatie with the same client id (500).
    """
    from importlib.util import find_spec

    if find_spec("openzaak") is not None:
        from django.conf import settings
        from django.urls import reverse
        from openzaak.components.autorisaties.api.viewsets import ApplicatieViewSet
        from openzaak.utils import build_absolute_url
        from openzaak.utils import build_fake_request

        version = settings.REST_FRAMEWORK["DEFAULT_VERSION"]
        for applicatie in applicaties:
            path = reverse("applicatie-detail", kwargs={"uuid": str(applicatie.uuid), "version": version})
            viewset = ApplicatieViewSet()
            viewset.action = "destroy"
            url = build_absolute_url(path, request=build_fake_request(method="delete"))
            viewset.notify(status_code=204, data={"url": url}, instance=applicatie)
    return applicaties.delete()[0]


def _present(params, applicaties, secrets):
    present = applicaties.exists() and secrets.exists()
    catalogus_params = params.get("catalogus")
    if catalogus_params and not _catalogi(catalogus_params).exists():
        present = False
    if catalogus_params and not _also_granted(applicaties, catalogus_params):
        present = False
    if params.get("zaaktypen") and not _zaaktype_rights_present(applicaties, params["zaaktypen"]):
        present = False
    return bool(present)


def _zaaktype_rights_present(applicaties, zaaktypen_params):
    from openzaak.components.catalogi.models import ZaakType
    from vng_api_common.authorizations.models import Autorisatie

    rights = Autorisatie.objects.filter(applicatie__in=applicaties)
    # Every published version needs its right: a zaaktype published after bootstrap has none. A right
    # on another Open Zaak URL (e.g. http before the switch to https) is stale.
    base = zaaktypen_params["base_url"].rstrip("/")
    versions = ZaakType.objects.filter(identificatie__in=zaaktypen_params["identificaties"], concept=False)
    # A right without a scope added since (e.g. zaken.geforceerd-bijwerken) counts as missing.
    zrc = rights.filter(component="zrc", scopes__contains=zaaktypen_params["scopes"])
    granted = set(zrc.values_list("zaaktype", flat=True))
    if not versions.exists() or any(base + zaaktype.get_absolute_api_url() not in granted for zaaktype in versions):
        return False
    if zaaktypen_params.get("document_scopes") and not rights.filter(component="drc").exists():
        return False
    # A besluittype recreated after bootstrap has a new URL, so its right is missing.
    besluit_granted = set(rights.filter(component="brc").values_list("besluittype", flat=True))
    wanted = {base + besluittype.get_absolute_api_url() for besluittype in _besluittypen(versions, zaaktypen_params)}
    return wanted <= besluit_granted


def _besluittypen(versions, zaaktypen_params):
    from openzaak.components.catalogi.models import BesluitType

    if not zaaktypen_params.get("besluit_scopes"):
        return BesluitType.objects.none()
    return BesluitType.objects.filter(zaaktypen__in=versions, concept=False).distinct()


def _zaaktype_autorisaties(applicatie, zaaktypen_params):
    from openzaak.components.catalogi.models import ZaakType
    from vng_api_common.authorizations.models import Autorisatie

    wanted = zaaktypen_params["identificaties"]
    found = ZaakType.objects.filter(identificatie__in=wanted, concept=False)
    for zaaktype in found:
        # Open Zaak compares this URL with the zaaktype URL it builds from the request's own
        # scheme and host, so it must be the URL the client calls Open Zaak on.
        Autorisatie.objects.create(
            applicatie=applicatie,
            component="zrc",
            zaaktype=zaaktypen_params["base_url"].rstrip("/") + zaaktype.get_absolute_api_url(),
            scopes=zaaktypen_params["scopes"],
            max_vertrouwelijkheidaanduiding=zaaktypen_params["max_va"],
        )
        for iot in zaaktype.informatieobjecttypen.all() if zaaktypen_params.get("document_scopes") else []:
            Autorisatie.objects.get_or_create(
                applicatie=applicatie,
                component="drc",
                informatieobjecttype=zaaktypen_params["base_url"].rstrip("/") + iot.get_absolute_api_url(),
                defaults={
                    "scopes": zaaktypen_params["document_scopes"],
                    "max_vertrouwelijkheidaanduiding": zaaktypen_params["max_va"],
                },
            )
    for besluittype in _besluittypen(found, zaaktypen_params):
        Autorisatie.objects.create(
            applicatie=applicatie,
            component="brc",
            besluittype=zaaktypen_params["base_url"].rstrip("/") + besluittype.get_absolute_api_url(),
            scopes=zaaktypen_params["besluit_scopes"],
            max_vertrouwelijkheidaanduiding=zaaktypen_params["max_va"],
        )
    missing = sorted(set(wanted) - {zaaktype.identificatie for zaaktype in found})
    return [f"no published zaaktype {identificatie}" for identificatie in missing]


def _also_granted(applicaties, catalogus_params):
    """Return whether the applicaties have rights on each catalogus of also."""
    from openzaak.components.autorisaties.models import CatalogusAutorisatie

    granted = CatalogusAutorisatie.objects.filter(applicatie__in=applicaties)
    return all(granted.filter(catalogus__domein=domein).exists() for domein in catalogus_params.get("also", []))


def _catalogi(catalogus_params):
    from openzaak.components.catalogi.models import Catalogus

    return Catalogus.objects.filter(domein=catalogus_params["domein"], rsin=catalogus_params["rsin"])


def _remove_catalogus(catalogus_params):
    from openzaak.components.zaken.models import Zaak

    catalogi = _catalogi(catalogus_params)
    # zaaktype is a "foreign key or URL" field; _zaaktype is its local foreign key.
    Zaak.objects.filter(_zaaktype__catalogus__in=catalogi).delete()
    return catalogi.delete()[0]


def _catalogus_autorisaties(applicatie, catalogus_params):
    import importlib

    from openzaak.components.autorisaties.models import CatalogusAutorisatie
    from openzaak.components.catalogi.models import Catalogus
    from vng_api_common.scopes import SCOPE_REGISTRY

    if catalogus_params["owns"]:
        catalogus, _ = Catalogus.objects.get_or_create(
            domein=catalogus_params["domein"],
            rsin=catalogus_params["rsin"],
            defaults={"naam": "podiumd-tests", "contactpersoon_beheer_naam": "podiumd-tests"},
        )
    else:
        catalogus = _catalogi(catalogus_params).get()
    # ZAC's own catalogus (first with its domein): rights there too, never created or removed here.
    catalogi = [
        catalogus,
        *(
            Catalogus.objects.filter(domein=domein).order_by("pk").first()
            for domein in catalogus_params.get("also", [])
        ),
    ]
    # Open Zaak registers an API's scopes when its scopes module is imported; a shell imports none.
    for component in ("zaken", "documenten", "besluiten", "catalogi", "autorisaties"):
        importlib.import_module(f"openzaak.components.{component}.api.scopes")
    # Atomic scopes only: a scope with children is a combination such as "zaken.aanmaken | zaken.bijwerken".
    labels = {scope.label for scope in SCOPE_REGISTRY if not getattr(scope, "children", None)}
    excluded = catalogus_params["exclude"]
    for component, prefixes in catalogus_params["components"].items():
        scopes = sorted(
            label
            for label in labels
            if label.startswith(tuple(prefixes)) and not any(exclusion in label for exclusion in excluded)
        )
        for granted in catalogi if scopes else []:
            CatalogusAutorisatie.objects.create(
                applicatie=applicatie,
                catalogus=granted,
                component=component,
                scopes=scopes,
                max_vertrouwelijkheidaanduiding=catalogus_params["max_va"],
            )
