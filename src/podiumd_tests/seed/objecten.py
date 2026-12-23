"""Objecten test data; every factory registers its deleter."""

from __future__ import annotations

import json
import secrets

from importlib.resources import files
from typing import TYPE_CHECKING
from typing import cast

import pytest

from podiumd_tests.bootstrap.bpmn import uuid_of
from podiumd_tests.defects import DefectSymptomError
from podiumd_tests.django_snippets import run_snippet
from podiumd_tests.json_data import section
from podiumd_tests.json_data import strings
from podiumd_tests.seed.openzaak import today
from podiumd_tests.seed.tagged_types import TaggedTypes
from podiumd_tests.zac import notificatie

if TYPE_CHECKING:
    from collections.abc import Mapping
    from collections.abc import Sequence

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.registry import ResourceRegistry


# The version make_object gives new objects of an objecttype (its URL as Objecten knows it); 1 when not listed.
TYPE_VERSIONS: dict[str, int] = {}


def objecttype_url(env: Environment, name: str) -> str:
    """Return the URL Objecten knows an objecttype by; LookupError when it has none.

    Open Object serves its objecttypes on its own API; there make_object uses the newest published version, as an
    environment can keep an older version with a stricter schema.
    """
    found = cast(
        "dict[str, str | int | None]",
        run_snippet(env.kube, env.deployment_for("objecten"), "objecten_objecttype", {"name": name}),
    )
    if "uuid" in found:
        url = f"{env.profile.urls['objecten']}/api/v2/objecttypes/{found['uuid']}"
        if isinstance(found.get("version"), int):
            TYPE_VERSIONS[url] = cast("int", found["version"])
        return url
    if "url" not in found:
        msg = f"Objecten has no objecttype {name}"
        raise LookupError(msg)
    return str(found["url"])


def type_version(objecttype: str) -> int:
    """Return the version make_object gives objects of an objecttype, by its uuid on any host; 1 when not listed."""
    uuid = uuid_of(objecttype)
    return next((version for url, version in TYPE_VERSIONS.items() if uuid_of(url) == uuid), 1)


def versioned_objecttype_url(env: Environment, objecttypen: ApiClient, name: str) -> str:
    """Return objecttype_url, and let make_object use the objecttype's newest published version from now on.

    An environment can keep older versions of an objecttype, e.g. of Productaanvraag-Dimpact, and Objecten
    validates an object against the schema of its own version.
    """
    url = objecttype_url(env, name)
    uuid = uuid_of(url)
    found = [item for item in objecttypen.list("objecttypes") if uuid_of(item.get("url")) == uuid]
    versions = [objecttypen.get(version) for item in found for version in strings(item.get("versions"))]
    published = [str(version.get("version")) for version in versions if version.get("status") == "published"]
    TYPE_VERSIONS[url] = max((int(number) for number in published), default=1)
    return url


# The xfail of a productaanvraag with a betrokkene at vestiging level where Objecten refuses one.
KVK_VESTIGING_REFUSED = (
    "[podiumd-chart-42] the Productaanvraag-Dimpact version Objecten validates against refuses a betrokkene with "
    "kvkNummer and vestigingsNummer (oneOf matches two branches); helm-charts #729 publishes anyOf on a new install "
    "or with updateExistingVersions"
)


def expect_kvk_vestiging_refused(
    request: pytest.FixtureRequest, objecttypen: ApiClient, objecttype: str, betrokkenen: Sequence[JsonObject]
) -> None:
    """Mark the test a strict xfail when Objecten refuses a betrokkene with kvkNummer and vestigingsNummer of it."""
    if not any("kvkNummer" in betrokkene and "vestigingsNummer" in betrokkene for betrokkene in betrokkenen):
        return
    version = objecttypen.get(f"objecttypes/{uuid_of(objecttype)}/versions/{type_version(objecttype)}")
    if "oneOf" in section(section(section(version, "jsonSchema"), "$defs"), "betrokkene"):
        request.applymarker(pytest.mark.xfail(strict=True, raises=DefectSymptomError, reason=KVK_VESTIGING_REFUSED))


def named_objecttypes(objecttypen: ApiClient, name: str) -> list[JsonObject]:
    """Return the objecttypes the Objecttypen API lists with exactly this name."""
    return [found for found in objecttypen.list("objecttypes", {"name": name}) if found.get("name") == name]


def newest_version(objecttypen: ApiClient, objecttype: JsonObject) -> JsonObject:
    """Return the objecttype's version with the highest number."""
    versions = strings(objecttype.get("versions"))
    return objecttypen.get(max(versions, key=lambda url: int(uuid_of(url))))


def dimpact_productaanvraag_schema() -> JsonObject:
    """Return Dimpact's Productaanvraag-Dimpact JSON schema.

    Copied unchanged (CC0 1.0) from https://codeberg.org/Dimpact/objecttypes at commit
    675666d9741170fca200fef4527fb1ea6ac6ac76 (2026-07-09): Productaanvraag/productaanvraag-dimpact.json.
    """
    text = files("podiumd_tests.seed").joinpath("productaanvraag-dimpact.json").read_text(encoding="utf-8")
    return cast("JsonObject", json.loads(text))


# The podiumd chart's ConfigMap of the schemas its create-required-objecttypen Job publishes, one <name>.json each.
CHART_SCHEMAS = "create-required-objecttypen-schemas"


def chart_objecttype_schemas(env: Environment) -> dict[str, JsonObject]:
    """Return the JSON schema the podiumd chart publishes per objecttype name; empty when it ships none."""
    data = section(env.kube.get_optional("configmap", CHART_SCHEMAS) or {}, "data")
    return {
        key.removesuffix(".json"): cast("JsonObject", json.loads(text))
        for key, text in data.items()
        if key.endswith(".json") and isinstance(text, str)
    }


OBJECTTYPES = TaggedTypes("objecttype", "objecttypen", "objecttypen_tagged")
# A JSON schema every object meets.
ANY_OBJECT = {"$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object"}


def make_objecttype(env: Environment, objecttypen: ApiClient, registry: ResourceRegistry) -> JsonObject:
    """Create a run-tagged objecttype with one draft version; the version."""
    name = registry.tagged(f"objecttype-{secrets.token_hex(3)}")
    objecttype = objecttypen.post("objecttypes", {"name": name, "namePlural": name})
    OBJECTTYPES.forget(env, registry, name)
    return objecttypen.post(f"{objecttype['url']}/versions", {"jsonSchema": ANY_OBJECT, "status": "draft"})


def make_granted_objecttype(
    env: Environment,
    registry: ResourceRegistry,
    schema: Mapping[str, object],
    tokens: Sequence[str],
    readers: Sequence[str] = (),
) -> str:
    """Create a run-tagged objecttype with a published version 1 whose Objecten tokens may write it; its name.

    readers: Objecten tokens that may only read it. Through Django: only there Open Object grants a token rights on
    an objecttype.
    """
    name = registry.tagged(f"objecttype-{secrets.token_hex(3)}")
    OBJECTTYPES.forget(env, registry, name)
    grants = dict.fromkeys(readers, "read_only") | dict.fromkeys(tokens, "read_and_write")
    params: dict[str, object] = {"action": "apply", "name": name, "schema": dict(schema), "grants": grants}
    found = run_snippet(env.kube, env.deployment_for("objecttypen"), "objecttypen_published", params)
    notes = cast("dict[str, list[str]]", found).get("notes")
    if notes:
        msg = f"objecttype {name}: {'; '.join(notes)}"
        raise AssertionError(msg)
    return name


def make_object(
    objecten: ApiClient,
    registry: ResourceRegistry,
    objecttype: str,
    data: Mapping[str, object],
    start_at: str | None = None,
) -> JsonObject:
    """Create an object of an objecttype (the URL Objecten knows), valid from start_at (default today).

    Its version is the objecttype's in TYPE_VERSIONS, else 1.
    """
    record = {"typeVersion": type_version(objecttype), "data": data, "startAt": start_at or today()}
    body: dict[str, object] = {"type": objecttype, "record": record}
    created = objecten.post("objects", body)
    url = str(created["url"])
    registry.add(f"object {url}", lambda: objecten.delete(url))
    return created


def make_productaanvraag(
    objecten: ApiClient,
    registry: ResourceRegistry,
    objecttype: str,
    productaanvraagtype: str,
    kenmerk: str,
    **fields: object,
) -> JsonObject:
    """Create a productaanvraag object as Open Formulieren's objects API registration writes it, with these fields.

    fields: further fields of the Productaanvraag-Dimpact schema (betrokkenen, zaakgegevens, pdf, bijlagen).
    """
    data: dict[str, object] = {
        "bron": {"naam": "Open Formulieren", "kenmerk": kenmerk},
        "type": productaanvraagtype,
        "aanvraaggegevens": {"melding": {"naamAanvrager": "podiumd-tests", "omschrijving": kenmerk}},
        "taal": "nld",
        **fields,
    }
    return make_object(objecten, registry, objecttype, data)


def productaanvragen(objecten: ApiClient, kenmerk: str) -> list[JsonObject]:
    """Return the productaanvraag objects with this kenmerk."""
    return objecten.list("objects", {"data_attr": f"bron__kenmerk__exact__{kenmerk}"})


def forget_productaanvraag(objecten: ApiClient, registry: ResourceRegistry, kenmerk: str) -> None:
    """Register the deletion of the productaanvraag objects a form registered with this kenmerk."""
    registry.add(
        f"productaanvraag {kenmerk}",
        lambda: [objecten.delete(str(found["url"])) for found in productaanvragen(objecten, kenmerk)],
    )


def created_notificatie(created: JsonObject) -> JsonObject:
    """Return the notificatie Objecten sends for the new object."""
    return notificatie("objecten", "object", str(created["url"]), "create", objectType=created["type"])


def clean_up_logboek(objecten: ApiClient, registry: ResourceRegistry, logboek_type: str, internetaak: str) -> None:
    """Delete, at cleanup, the logboek object ITA creates for an internetaak (uuid) at its first action."""

    def delete() -> None:
        query = {"type": logboek_type, "data_attr": f"heeftBetrekkingOp__objectId__exact__{internetaak}"}
        for found in objecten.list("objects", query):
            objecten.delete(str(found["url"]))

    registry.add(f"ITA logboek of internetaak {internetaak}", delete)
