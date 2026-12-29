"""A throwaway zaaktype that ZAC handles: published in the test catalogus as its own deelzaaktype, known to PABC.

ZAC keeps the zaakafhandelparameters of a deleted zaaktype: it has no call to delete them. They name a run-tagged
omschrijving that no other zaaktype has, and have no productaanvraagtype.
"""

from __future__ import annotations

import secrets

from dataclasses import dataclass
from datetime import date
from datetime import timedelta
from typing import TYPE_CHECKING

from podiumd_tests.auth.keycloak_admin import for_environment
from podiumd_tests.bootstrap.bpmn import ZAC_APPLICATION
from podiumd_tests.bootstrap.bpmn import uuid_of
from podiumd_tests.bootstrap.names import BPMN_ZAAKTYPE
from podiumd_tests.bootstrap.names import EMAIL_IOT
from podiumd_tests.bootstrap.names import ZAC_DOMAIN
from podiumd_tests.bootstrap.names import ZAC_FUNCTIONAL_ROLE
from podiumd_tests.bootstrap.steps import ADMIN
from podiumd_tests.pabc import GEMEENTE
from podiumd_tests.pabc import ZAAKTYPE
from podiumd_tests.pabc import add_entity_type
from podiumd_tests.pabc import admin_session
from podiumd_tests.pabc import delete_entity_type
from podiumd_tests.pabc import delete_roles_and_domain
from podiumd_tests.pabc import ensure_domain
from podiumd_tests.pabc import ensure_functional_role
from podiumd_tests.pabc import find_entity_type
from podiumd_tests.seed.catalogi import ZAC_CATALOGUS_WRITES
from podiumd_tests.seed.catalogi import ZaaktypeTypes
from podiumd_tests.seed.catalogi import make_publishable_zaaktype
from podiumd_tests.seed.catalogi import publish
from podiumd_tests.seed.catalogi import zac_catalogus_domein
from podiumd_tests.seed.openzaak import CATALOGI
from podiumd_tests.seed.openzaak import published_zaaktype
from podiumd_tests.seed.openzaak import today
from podiumd_tests.seed.openzaak import zaaktype_parts
from podiumd_tests.zac import HEROPEND
from podiumd_tests.zac import clear_ztc_cache
from podiumd_tests.zac import configure_zaaktype
from podiumd_tests.zac import read_zaakafhandelparameters
from podiumd_tests.zac import save_zaakafhandelparameters
from podiumd_tests.zac import user_groups
from podiumd_tests.zac import user_session

if TYPE_CHECKING:
    from collections.abc import Mapping
    from collections.abc import Sequence

    import requests

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.registry import ResourceRegistry

# The statustypen of ZAC's CMMN model and the roltypen ZAC requires.
# What ZAC's inrichtingscheck needs; from ZAC 5.14 a CMMN zaaktype that fails it gets no zaken (not set up).
ZAC_TYPES = ZaaktypeTypes(
    ("Intake", "Wacht op aanvullende informatie", "In behandeling", HEROPEND, "Afgerond"),
    (("Initiator", "initiator"), ("Behandelaar", "behandelaar"), ("Belanghebbende", "belanghebbende")),
)
# The roltype of the medewerkers ZAC gives access to a zaakspecifiek geautoriseerde zaak; its historie label.
ZAAKSPECIFIEK_ROLTYPE = "Zaakspecifiek geautoriseerde medewerker"
# ZAC 5.9.1 offers zaakspecifieke autorisatie on a zaaktype with this eigenschap and this behandelaar roltype.
ZAAKSPECIFIEK_TYPES = ZaaktypeTypes(
    ZAC_TYPES.statustypen,
    (*ZAC_TYPES.roltypen, (ZAAKSPECIFIEK_ROLTYPE, "behandelaar")),
    ("ZAAK_GEAUTORISEERD",),
)


def zac_catalogus(env: Environment, openzaak: ApiClient) -> JsonObject:
    """Return ZAC's own catalogus in Open Zaak: the first with its domein, as ZAC finds it."""
    return openzaak.list(f"{CATALOGI}/catalogussen", {"domein": zac_catalogus_domein(env)})[0]


def zac_as_admin(env: Environment) -> requests.Session:
    """Return a session on ZAC's REST API as the test admin, ZAC's beheerder; skips the test when ZAC refuses it."""
    return user_session(env, ADMIN)


def pabc_as_admin(env: Environment) -> tuple[requests.Session, str]:
    """Return PABC's management API as the test admin, and PABC's URL."""
    return admin_session(env, ADMIN.username, env.credentials.get(ADMIN.store_key)), env.profile.urls["pabc"]


def publish_zac_zaaktype(  # noqa: PLR0913  # the zaaktype's parts
    env: Environment,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    template: JsonObject,
    *,
    informatieobjecttypen: Sequence[str] = (),
    types: ZaaktypeTypes = ZAC_TYPES,
    **fields: object,
) -> JsonObject:
    """Publish a throwaway zaaktype with run-tagged omschrijving that ZAC can handle and that is its own deelzaaktype.

    informatieobjecttypen: URLs of published ones in its catalogus; its e-mail type is added. A new version takes
    the identificatie and omschrijving of the one before in fields, catalogus as make_publishable_zaaktype takes it.
    ZAC's ZTC cache is cleared after the publish and after cleanup deletes it.
    """
    zac_url = env.profile.urls["zac"]
    registry.add("ZAC's ZTC cache", lambda: clear_ztc_cache(zac_as_admin(env), zac_url))
    body: dict[str, object] = {"omschrijving": registry.tagged(f"zac-{secrets.token_hex(3)}"), **fields}
    concept = make_publishable_zaaktype(env, openzaak, registry, template, types, **body)
    openzaak.patch(str(concept["url"]), {"deelzaaktypen": [concept["url"]]})
    # ZAC's inrichtingscheck needs the e-mail type; from ZAC 5.14 a CMMN zaaktype without it gets no zaken.
    email = _email_informatieobjecttype(openzaak, str(concept["catalogus"])) if concept.get("catalogus") else None
    linked = [*informatieobjecttypen, *([email] if email and email not in informatieobjecttypen else [])]
    for volgnummer, iot in enumerate(linked, start=1):
        link = {"zaaktype": concept["url"], "informatieobjecttype": iot, "volgnummer": volgnummer, "richting": "intern"}
        openzaak.post(f"{CATALOGI}/zaaktype-informatieobjecttypen", link)
    # Open Zaak refuses changes to a concept zaaktype linked to a published besluittype.
    for besluittype in types.besluittypen:
        publish(openzaak, {"url": besluittype})
    published = publish(openzaak, concept)
    # ZAC offers zaaktypen for zaak creation from its ZTC cache.
    clear_ztc_cache(zac_as_admin(env), zac_url)
    return published


def publish_new_version(
    env: Environment, openzaak: ApiClient, registry: ResourceRegistry, template: JsonObject, zaaktype: JsonObject
) -> JsonObject:
    """End the published zaaktype yesterday and publish its next version, valid from today; the new version.

    Open Zaak notifies no publish: the new version is updated after it, so ZAC copies the zaakafhandelparameters.
    """
    yesterday = date.fromisoformat(today()) - timedelta(days=1)
    openzaak.patch(str(zaaktype["url"]), {"eindeGeldigheid": yesterday.isoformat()})
    version = publish_zac_zaaktype(
        env,
        openzaak,
        registry,
        template,
        catalogus=zaaktype["catalogus"],
        identificatie=zaaktype["identificatie"],
        omschrijving=zaaktype["omschrijving"],
        servicenorm=zaaktype["servicenorm"],
        beginGeldigheid=today(),
    )
    updated = openzaak.patch(str(version["url"]), {"eindeGeldigheid": None})
    # ZAC offers the new version for zaak creation only once its ZTC cache holds it.
    clear_ztc_cache(zac_as_admin(env), env.profile.urls["zac"])
    return updated


def grant_zaaktype(env: Environment, registry: ResourceRegistry, omschrijving: str) -> None:
    """Add the zaaktype to PABC domain ZAC_DOMAIN, whose roles the test users have; cleanup deletes its entity type.

    ZAC reads a user's rights at login: a session from before has none on the zaaktype.
    """
    pabc, pabc_url = pabc_as_admin(env)
    entity_type = add_entity_type(pabc, pabc_url, omschrijving)
    registry.add(f"PABC entity type {omschrijving}", lambda: forget_entity_types(env, omschrijving))
    ensure_domain(pabc, pabc_url, ZAC_DOMAIN, [entity_type])


def forget_entity_types(env: Environment, *entity_ids: str, kind: str = ZAAKTYPE) -> None:
    """Delete the PABC entity types of this kind, where they exist, with a new login: cleanup can run hours later."""
    pabc, pabc_url = pabc_as_admin(env)
    for entity_id in entity_ids:
        entity_type = find_entity_type(pabc, pabc_url, entity_id, kind)
        if entity_type is not None:
            delete_entity_type(pabc, pabc_url, entity_type)


def make_role_group(env: Environment, registry: ResourceRegistry, role: str, length: int = 0) -> str:
    """Create a run-tagged Keycloak group with podiumd-tests' functional role for one ZAC role; its name.

    PABC authorises a group by its realm roles; the role is mapped in domain ZAC_DOMAIN only. length: pad the
    name with x to that many characters.
    """
    name = registry.tagged(f"zac-{role}-{secrets.token_hex(3)}").ljust(length, "x")
    for_environment(env).create_group(name, (f"{ZAC_FUNCTIONAL_ROLE}-{role}",))
    # A fresh admin token: the master realm's tokens expire within minutes. By name: a test may delete it first.
    registry.add(f"Keycloak group {name}", lambda: for_environment(env).delete_group_named(name))
    return name


def make_other_domain_group(
    env: Environment,
    registry: ResourceRegistry,
    role: str,
    *,
    zaaktypen: int = 1,
    gemeenten: Mapping[str, str] | None = None,
) -> str:
    """Create a run-tagged Keycloak group whose new realm role has a ZAC role in a PABC domain of its own; its name.

    The domain holds that many run-tagged zaaktypen that do not exist, the first named as the group: a member keeps
    a ZAC role without any zaak of them. gemeenten (code: naam) are added to the domain as GEMEENTE entity types.
    """
    name = registry.tagged(f"zac-domein-{secrets.token_hex(3)}")
    for_environment(env).create_role(name)
    registry.add(f"Keycloak realm role {name}", lambda: for_environment(env).delete_role(name))
    pabc, pabc_url = pabc_as_admin(env)
    names = [name, *(f"{name}-{number:03}" for number in range(1, zaaktypen))]
    registry.add(f"PABC entity types {name}", lambda: forget_entity_types(env, *names))
    entity_types = [add_entity_type(pabc, pabc_url, zaaktype) for zaaktype in names]
    codes = dict(gemeenten or {})
    if codes:
        registry.add(f"PABC gemeenten {name}", lambda: forget_entity_types(env, *codes, kind=GEMEENTE))
        entity_types += [add_entity_type(pabc, pabc_url, code, GEMEENTE, naam) for code, naam in codes.items()]
    domain = ensure_domain(pabc, pabc_url, name, entity_types)
    registry.add(f"PABC domain {name}", lambda: delete_roles_and_domain(*pabc_as_admin(env), [name], name))
    ensure_functional_role(pabc, pabc_url, name, ZAC_APPLICATION, (role,), domain)
    # A fresh admin token: setting up many zaaktypen in PABC outlasts the master realm's token.
    for_environment(env).create_group(name, (name,))
    registry.add(f"Keycloak group {name}", lambda: for_environment(env).delete_group_named(name))
    return name


def make_group_member(env: Environment, registry: ResourceRegistry, *groups: str) -> tuple[str, str]:
    """Create a run-tagged Keycloak user in the groups; its username and password. Cleanup deletes it."""
    admin = for_environment(env)
    username = registry.tagged(f"zac-lid-{secrets.token_hex(3)}")
    password = admin.new_password()
    user_id = admin.create_user(username, password, {})
    registry.add(f"Keycloak user {username}", lambda: for_environment(env).delete_user_named(username))
    for group in groups:
        group_id = admin.group_id(group)
        if group_id is None:
            msg = f"Keycloak group {group} not found"
            raise LookupError(msg)
        admin.join_group(user_id, group_id)
    return username, password


def email_informatieobjecttype(openzaak: ApiClient, catalogus: str) -> str:
    """Return the URL of the catalogus' published informatieobjecttype e-mail, the type ZAC keeps mails as."""
    found = _email_informatieobjecttype(openzaak, catalogus)
    if found is None:
        msg = f"no published informatieobjecttype {EMAIL_IOT} in catalogus {catalogus}"
        raise LookupError(msg)
    return found


def _email_informatieobjecttype(openzaak: ApiClient, catalogus: str) -> str | None:
    iots = openzaak.list(f"{CATALOGI}/informatieobjecttypen", {"catalogus": catalogus})
    published = (iot for iot in iots if not iot.get("concept"))
    return next((str(iot["url"]) for iot in published if iot.get("omschrijving") == EMAIL_IOT), None)


@dataclass(frozen=True)
class ZaakCatalogus:
    """The catalogus of podiumd-tests' throwaway ZAC zaaktypen and the informatieobjecttypen they link."""

    url: str
    document: str


def zaak_catalogus(env: Environment, openzaak: ApiClient, test_zaaktype: JsonObject) -> ZaakCatalogus:
    """Return ZAC's own catalogus where the profile allows tests to write there, else the test catalogus.

    In ZAC's catalogus the documents are of the BPMN test zaaktype's informatieobjecttype, which bootstrap puts there.
    """
    if env.profile.is_allowed(ZAC_CATALOGUS_WRITES):
        catalogus = str(zac_catalogus(env, openzaak)["url"])
        documents_of = published_zaaktype(openzaak, BPMN_ZAAKTYPE, "openzaak-zaaktype-bpmn")
    else:
        catalogus, documents_of = str(test_zaaktype["catalogus"]), test_zaaktype
    document = zaaktype_parts(openzaak, documents_of).informatieobjecttype
    return ZaakCatalogus(catalogus, document)


def make_zac_zaaktype(  # noqa: PLR0913  # the zaaktype's parts
    env: Environment,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    template: JsonObject,
    *,
    informatieobjecttypen: Sequence[str] = (),
    types: ZaaktypeTypes = ZAC_TYPES,
    bpmn_process: str | None = None,
    zaakafhandelparameters: Mapping[str, object] | None = None,
    **fields: object,
) -> JsonObject:
    """Publish a throwaway zaaktype, grant it and configure it in the admin's first group; its zaakafhandelparameters.

    It runs ZAC's CMMN model, or the BPMN process with key bpmn_process (ZAC 5.12: ZAC binds a configuration to one
    engine for good). zaakafhandelparameters: fields saved with them. Cleanup deletes it and then clears ZAC's ZTC
    cache.
    """
    zaaktype = publish_zac_zaaktype(
        env, openzaak, registry, template, informatieobjecttypen=informatieobjecttypen, types=types, **fields
    )
    grant_zaaktype(env, registry, str(zaaktype["omschrijving"]))
    admin, zac_url = zac_as_admin(env), env.profile.urls["zac"]
    uuid, groep = uuid_of(zaaktype["url"]), user_groups(admin, zac_url)[0]
    chosen = dict(zaakafhandelparameters or {})
    if bpmn_process is None:
        return configure_zaaktype(admin, zac_url, uuid, groep, **chosen)
    process = {"processDefinition": {"processEngine": "BPMN", "key": bpmn_process}, "defaultGroepId": groep}
    current = read_zaakafhandelparameters(admin, zac_url, uuid)
    return save_zaakafhandelparameters(admin, zac_url, {**current, **process, **chosen})
