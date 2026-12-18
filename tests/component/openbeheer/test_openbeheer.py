"""Open Beheer: catalogi management on top of Open Zaak's Catalogi API, for logged-in beheerders."""

from __future__ import annotations

import secrets

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from podiumd_tests.bootstrap.bpmn import uuid_of
from podiumd_tests.bootstrap.names import ITA_OBJECTTYPES
from podiumd_tests.bootstrap.names import TEST_ZAAKTYPE
from podiumd_tests.bootstrap.steps import ADMIN
from podiumd_tests.defects import DefectSymptomError
from podiumd_tests.defects import symptom
from podiumd_tests.json_data import entries
from podiumd_tests.json_data import section
from podiumd_tests.json_data import strings
from podiumd_tests.openbeheer import openbeheer_session
from podiumd_tests.responses import REFUSED
from podiumd_tests.responses import expect_status
from podiumd_tests.responses import invalid_codes
from podiumd_tests.seed.catalogi import forget_catalogus_type
from podiumd_tests.seed.catalogi import make_concept_iot
from podiumd_tests.seed.catalogi import make_publishable_zaaktype
from podiumd_tests.seed.catalogi import publish
from podiumd_tests.seed.objecten import objecttype_url
from podiumd_tests.seed.openzaak import CATALOGI
from podiumd_tests.seed.openzaak import today

if TYPE_CHECKING:
    from collections.abc import Callable

    import requests

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [pytest.mark.component, pytest.mark.requires("openbeheer", "keycloak")]

UPSTREAM = "upstream maykinmedia/open-beheer backend/src/openbeheer"
UNKNOWN_UUID = "00000000-0000-0000-0000-000000000000"
# A related type's body and a change of it.
type RelatedChange = tuple[dict[str, object], dict[str, object]]


def admin_session(podiumd_env: Environment, need_bootstrap: Callable[..., None]) -> requests.Session:
    """Return a new session on Open Beheer's API, logged in as the test admin."""
    need_bootstrap(ADMIN.name)
    return openbeheer_session(podiumd_env, ADMIN.username, podiumd_env.credentials.get(ADMIN.store_key))


@pytest.fixture(scope="module", name="openbeheer")
def fixture_openbeheer(podiumd_env: Environment, need_bootstrap: Callable[..., None]) -> requests.Session:
    """Open Beheer's API as the test admin."""
    return admin_session(podiumd_env, need_bootstrap)


@pytest.mark.source(
    "podiumd-tests",
    "Covers Open Beheer: it knows the Keycloak user and manages Open Zaak's catalogi.",
)
@pytest.mark.scenario("""
    Given the test admin is logged in to Open Beheer through Keycloak
    When the admin asks Open Beheer who is logged in
    Then Open Beheer answers with the admin's Keycloak username
""")
def test_keycloak_login_is_the_admin(openbeheer: requests.Session, urls: dict[str, str]) -> None:
    """After the Keycloak login Open Beheer knows the user by its Keycloak username."""
    whoami = expect_status(openbeheer.get(f"{urls['openbeheer']}/api/v1/whoami/"), HTTPStatus.OK).json()
    assert whoami["username"] == ADMIN.username


@pytest.mark.source(
    f"{UPSTREAM}/api/tests/test_authentication_endpoints.py",
    "LogoutTest::test_happy_flow: after logout the session is no longer logged in.",
)
@pytest.mark.scenario("""
    Given the test admin is logged in to Open Beheer
    When the admin logs out
    Then Open Beheer no longer knows the admin
""")
def test_logout_ends_the_session(
    podiumd_env: Environment, urls: dict[str, str], need_bootstrap: Callable[..., None]
) -> None:
    """After a logout, whoami of the same session is refused."""
    session = admin_session(podiumd_env, need_bootstrap)
    api = f"{urls['openbeheer']}/api/v1"
    expect_status(session.get(f"{api}/whoami/"), HTTPStatus.OK)
    expect_status(session.post(f"{api}/auth/logout/"), HTTPStatus.NO_CONTENT)
    expect_status(session.get(f"{api}/whoami/"), *REFUSED)


@pytest.mark.source(
    f"{UPSTREAM}/health_checks/tests/test_views.py",
    "test_get_health_checks; test_service_checks.py configured cases: services, catalogus and API configuration pass.",
)
@pytest.mark.scenario("""
    Given the test admin is logged in to Open Beheer
    When the admin asks Open Beheer for its health checks
    Then every check passes without errors
""")
def test_health_checks_pass(openbeheer: requests.Session, urls: dict[str, str]) -> None:
    """Open Beheer's health checks of its services, catalogus and API configuration all succeed."""
    found = expect_status(openbeheer.get(f"{urls['openbeheer']}/api/v1/health-checks/"), HTTPStatus.OK)
    checks = entries(found.json())
    assert checks
    assert [(c["check"], c["errors"]) for c in checks if c.get("success") is not True] == []


@pytest.mark.source(
    f"{UPSTREAM}/zgw/resultaten/tests/test_views.py",
    "test_retrieve_resultaat_by_url_is_not_an_open_proxy: a URL outside the Selectielijst API is refused.",
)
@pytest.mark.scenario("""
    Given the test admin is logged in to Open Beheer
    When the admin looks up a Selectielijst resultaat by a URL on another host
    Then Open Beheer refuses the lookup and names the URL
""")
def test_selectielijst_lookup_is_no_open_proxy(openbeheer: requests.Session, urls: dict[str, str]) -> None:
    """The resultaten lookup answers 400 on field url for a URL outside the Selectielijst API."""
    lookup = f"{urls['openbeheer']}/api/v1/selectielijst/resultaten/"
    refused = expect_status(
        openbeheer.get(lookup, params={"url": "https://ptest.example.invalid/"}), HTTPStatus.BAD_REQUEST
    )
    assert [p["name"] for p in entries(refused.json().get("invalidParams"))] == ["url"]


@pytest.fixture(scope="module", name="catalogi_service")
def fixture_catalogi_service(openbeheer: requests.Session, urls: dict[str, str]) -> str:
    """URL of Open Beheer's Catalogi service API."""
    api = f"{urls['openbeheer']}/api/v1/service"
    services = expect_status(openbeheer.get(f"{api}/choices/"), HTTPStatus.OK).json()
    return f"{api}/{next(str(s['value']) for s in entries(services) if 'Catalogi' in str(s['label']))}"


def zaaktype_ids(openbeheer: requests.Session, catalogi_service: str, **query: str) -> set[object]:
    """The identificaties in the first page of the service's zaaktypen list for this query."""
    found = expect_status(openbeheer.get(f"{catalogi_service}/zaaktypen/", params=query), HTTPStatus.OK).json()
    return {z.get("identificatie") for z in entries(found.get("results"))}


def unwrapped(response: requests.Response) -> JsonObject:
    """Return the object of an Open Beheer answer: its result, else the body."""
    body = response.json()
    return section(body, "result") if "result" in body else body


def detail(openbeheer: requests.Session, url: str) -> JsonObject:
    """Return the object Open Beheer answers a GET of url with."""
    return unwrapped(expect_status(openbeheer.get(url), HTTPStatus.OK))


def replacement(openbeheer: requests.Session, url: str) -> dict[str, object]:
    """Return the fields of url's object that a PUT takes: all but url, uuid and the _ ones."""
    return {k: v for k, v in detail(openbeheer, url).items() if not k.startswith("_") and k not in {"url", "uuid"}}


def add_zaakobjecttype(openzaak: ApiClient, zaaktype: str, objecttype: str) -> JsonObject:
    """Give the concept zaaktype a zaakobjecttype on the objecttype; the zaakobjecttype."""
    body = {
        "zaaktype": zaaktype,
        "objecttype": objecttype,
        "anderObjecttype": False,
        "relatieOmschrijving": "Betreft",
        "beginGeldigheid": today(),
    }
    return openzaak.post(f"{CATALOGI}/zaakobjecttypen", body)


@pytest.mark.requires("openzaak")
@pytest.mark.source(
    "podiumd-tests",
    "Covers Open Beheer: it knows the Keycloak user and manages Open Zaak's catalogi.",
)
@pytest.mark.scenario("""
    Given the test admin is logged in to Open Beheer
    And Open Zaak has the test catalogus with the test zaaktype
    When the admin lists the catalogi and the zaaktypen of Open Zaak in Open Beheer
    Then the catalogi include the test catalogus
    And the zaaktypen include the test zaaktype
""")
def test_open_zaaks_zaaktypen_are_managed(
    openbeheer: requests.Session, catalogi_service: str, test_zaaktype: JsonObject
) -> None:
    """Through its Catalogi service Open Beheer lists the test catalogus and its zaaktype."""
    catalogi = expect_status(openbeheer.get(f"{catalogi_service}/catalogi/choices/"), HTTPStatus.OK).json()
    assert test_zaaktype["catalogus"] in {c["value"] for c in entries(catalogi)}
    assert TEST_ZAAKTYPE in zaaktype_ids(openbeheer, catalogi_service, identificatie=TEST_ZAAKTYPE)


@pytest.mark.requires("openzaak")
@pytest.mark.source(
    f"{UPSTREAM}/zgw/zaaktype/tests/test_zaaktype_detail.py",
    "test_retrieve_published_zaaktype, test_expand_zaaktype_informatieobjecttype, test_broncatalogus_fields.",
)
@pytest.mark.scenario("""
    Given the test admin is logged in to Open Beheer
    When the admin opens the published test zaaktype
    Then Open Beheer shows it as a published version
    And it shows the zaaktype's informatieobjecttypen and its broncatalogus field
""")
def test_beheerder_opens_the_test_zaaktype(
    openbeheer: requests.Session, catalogi_service: str, test_zaaktype: JsonObject
) -> None:
    """The detail of the test zaaktype answers 200 with its versions, expanded informatieobjecttypen and broncatalogus."""
    url = f"{catalogi_service}/zaaktypen/{uuid_of(test_zaaktype['url'])}/"
    body = expect_status(openbeheer.get(url), HTTPStatus.OK).json()
    zaaktype = section(body, "result")
    assert (zaaktype["identificatie"], zaaktype["concept"]) == (TEST_ZAAKTYPE, False)
    assert False in {v.get("concept") for v in entries(body.get("versions"))}
    expanded = [str(i["url"]) for i in entries(section(zaaktype, "_expand").get("informatieobjecttypen"))]
    assert sorted(expanded) == sorted(strings(test_zaaktype["informatieobjecttypen"]))
    assert "broncatalogus" in {f.get("name") for f in entries(body.get("fields"))}


@pytest.mark.requires("openzaak")
@pytest.mark.xfail(
    strict=True,
    reason="[open-beheer-2] Open Beheer 0.9.1: the zaaktypen filter catalogus takes the catalogus UUID while"
    " catalogi/choices offers its URL, so the list is empty; not yet reported upstream",
)
@pytest.mark.source(
    "podiumd-tests",
    "Pins Open Beheer's known defect: a catalogus from catalogi/choices filters the zaaktypen to nothing.",
)
@pytest.mark.scenario("""
    Given the test admin is logged in to Open Beheer
    When the admin filters the zaaktypen on the test catalogus as Open Beheer offers it
    Then the zaaktypen include the test zaaktype
""")
def test_zaaktypen_filter_on_a_catalogus_from_its_choices(
    openbeheer: requests.Session, catalogi_service: str, test_zaaktype: JsonObject
) -> None:
    """A catalogus value from catalogi/choices filters the zaaktypen list to that catalogus's zaaktypen."""
    query = {"catalogus": str(test_zaaktype["catalogus"]), "identificatie": TEST_ZAAKTYPE}
    assert TEST_ZAAKTYPE in zaaktype_ids(openbeheer, catalogi_service, **query)


@pytest.mark.requires("openzaak")
@pytest.mark.source(
    "upstream maykinmedia/open-beheer backend/src/openbeheer/zaaktype/tests/e2e/test_22_create_zaaktype.py",
    "A beheerder creates a zaaktype from the Basis template with an identificatie and omschrijving.",
)
@pytest.mark.source(
    "upstream maykinmedia/open-beheer backend/src/openbeheer/zaaktype/tests/e2e/test_24_edit_zaaktype.py",
    "A beheerder edits a zaaktype's fields.",
)
@pytest.mark.source(
    "upstream maykinmedia/open-beheer backend/src/openbeheer/zaaktype/tests/e2e/test_25_edit_related.py",
    "A beheerder adds related types (statustypen, roltypen) to a zaaktype.",
)
@pytest.mark.source(
    f"{UPSTREAM}/zgw/statustypen/tests/test_views.py",
    "Create, patch, put and delete of a statustype; roltypen, eigenschappen, besluittypen and"
    " zaaktypeinformatieobjecttypen test_views.py the same for theirs.",
)
@pytest.mark.scenario("""
    Given the beheerder of Open Beheer is logged in
    When the beheerder creates a zaaktype from the Basis template in the test catalogus
    Then Open Zaak has the zaaktype as a concept with its omschrijving
    When the beheerder changes its omschrijving
    Then Open Zaak has the changed omschrijving
    When the beheerder adds a statustype, roltype, eigenschap, besluittype and informatieobjecttype
    And the beheerder changes, replaces and deletes each
    Then Open Zaak has each with its change, and then no longer
""")
def test_beheerder_creates_a_concept_zaaktype_from_the_template_and_changes_it(
    podiumd_env: Environment,
    openbeheer: requests.Session,
    urls: dict[str, str],
    catalogi_service: str,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    test_zaaktype: JsonObject,
) -> None:
    """From the Basis template Open Beheer makes a concept zaaktype in Open Zaak, changes it and manages its types.

    The template leaves omschrijvingGeneriek empty, which the beheerder fills in (Open Zaak requires it).
    """
    templates = expect_status(openbeheer.get(f"{urls['openbeheer']}/api/v1/template/zaaktype/"), HTTPStatus.OK)
    basis = next(t for t in entries(templates.json().get("results")) if t.get("naam") == "Basis")
    naam = registry.tagged("zaaktype")
    catalogus = test_zaaktype["catalogus"]
    body = {
        **{k: v for k, v in section(basis, "waarden").items() if k != "_expand"},
        "catalogus": catalogus,
        "identificatie": naam,
        "omschrijving": naam,
        "omschrijvingGeneriek": "podiumd-tests",
    }
    created = expect_status(openbeheer.post(f"{catalogi_service}/zaaktypen/", json=body), HTTPStatus.CREATED).json()
    url = str(created["url"])
    registry.add(f"concept zaaktype {naam}", lambda: openzaak.delete(url))
    assert (openzaak.get(url)["omschrijving"], openzaak.get(url)["concept"]) == (naam, True)
    changed = f"{naam}-gewijzigd"
    patch = openbeheer.patch(f"{catalogi_service}/zaaktypen/{created['uuid']}/", json={"omschrijving": changed})
    expect_status(patch, HTTPStatus.OK)
    assert openzaak.get(url)["omschrijving"] == changed
    besluittype = registry.tagged(f"besluittype-{secrets.token_hex(3)}")
    forget_catalogus_type(podiumd_env, registry, besluittype)
    iot = make_concept_iot(podiumd_env, openzaak, registry, str(catalogus))
    related: dict[str, RelatedChange] = {
        "statustypen": ({"omschrijving": "Ontvangen", "volgnummer": 1}, {"omschrijving": "Gewijzigd"}),
        "roltypen": ({"omschrijving": "Initiator", "omschrijvingGeneriek": "initiator"}, {"omschrijving": "Gewijzigd"}),
        # Open Beheer takes an eigenschap's specificatie flat.
        "eigenschappen": ({"naam": "kenmerk", "definitie": "Kenmerk", "formaat": "tekst"}, {"definitie": "Gewijzigd"}),
        "besluittypen": (
            {
                "catalogus": catalogus,
                "omschrijving": besluittype,
                "publicatieIndicatie": False,
                "beginGeldigheid": today(),
                "informatieobjecttypen": [],
                "zaaktypen": [url],
            },
            {"toelichting": "Gewijzigd"},
        ),
        "zaaktypeinformatieobjecttypen": (
            {"informatieobjecttype": iot["url"], "volgnummer": 1, "richting": "inkomend"},
            {"volgnummer": 2},
        ),
    }
    for kind, (new, change) in related.items():
        path = f"{catalogi_service}/zaaktypen/{created['uuid']}/{kind}/"
        added = unwrapped(expect_status(openbeheer.post(path, json=new), HTTPStatus.CREATED))
        if kind == "eigenschappen":
            # Open Beheer 0.9.1 answers a new eigenschap without its url (open-beheer-5).
            listed = openzaak.list(f"{CATALOGI}/eigenschappen", {"zaaktype": url, "status": "alles"})
            added = next(e for e in listed if e["naam"] == new["naam"])
        item = f"{path}{uuid_of(added['url'])}/"
        expect_status(openbeheer.patch(item, json=change), HTTPStatus.OK)
        assert {key: openzaak.get(str(added["url"]))[key] for key in change} == change, kind
        expect_status(openbeheer.put(item, json=replacement(openbeheer, item)), HTTPStatus.OK)
        expect_status(openbeheer.delete(item), HTTPStatus.NO_CONTENT)
        openzaak.request("GET", str(added["url"]), HTTPStatus.NOT_FOUND)


@pytest.mark.requires("openzaak", "objecten", "cluster")
@pytest.mark.source(
    f"{UPSTREAM}/zgw/zaaktype/tests/test_zaaktype_publish.py",
    "test_publish_zaaktype, test_publish_zaaktype_with_unpublished_iot, test_publish_zaaktype_404.",
)
@pytest.mark.source(
    "Jira IN-3679",
    "Opening a zaaktype with a zaakobjecttype makes Open Beheer read its objecttype from Objecttypen.",
)
@pytest.mark.scenario("""
    Given the beheerder of Open Beheer is logged in
    And a concept zaaktype with a concept informatieobjecttype and a zaakobjecttype on the objecttype Afdeling
    When the beheerder publishes the zaaktype
    Then Open Beheer refuses it and the zaaktype stays a concept
    When the informatieobjecttype is published and the beheerder publishes the zaaktype again
    Then Open Zaak has the zaaktype published
    And Open Beheer shows its zaakobjecttype
    And publishing an unknown zaaktype is answered with not found
""")
def test_beheerder_publishes_a_concept_zaaktype(
    podiumd_env: Environment,
    openbeheer: requests.Session,
    catalogi_service: str,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    selectielijst_zaaktype: JsonObject,
) -> None:
    """Publish answers 400 while an informatieobjecttype is a concept, then 204; an unknown zaaktype 404."""
    zaaktype = make_publishable_zaaktype(podiumd_env, openzaak, registry, selectielijst_zaaktype)
    url = str(zaaktype["url"])
    iot = make_concept_iot(podiumd_env, openzaak, registry, str(zaaktype["catalogus"]))
    ziot = {"zaaktype": url, "informatieobjecttype": iot["url"], "volgnummer": 1, "richting": "inkomend"}
    openzaak.post(f"{CATALOGI}/zaaktype-informatieobjecttypen", ziot)
    added = add_zaakobjecttype(openzaak, url, objecttype_url(podiumd_env, ITA_OBJECTTYPES[0]))
    item = f"{catalogi_service}/zaaktypen/{uuid_of(url)}/"
    refused = expect_status(openbeheer.post(f"{item}publish/"), HTTPStatus.BAD_REQUEST)
    assert invalid_codes(refused) == ["concept-relation"]
    assert openzaak.get(url)["concept"] is True
    publish(openzaak, iot)
    expect_status(openbeheer.post(f"{item}publish/"), HTTPStatus.NO_CONTENT)
    assert openzaak.get(url)["concept"] is False
    # Whether the objecttype is expanded depends on the host of its URL (open-beheer-4).
    shown = entries(section(detail(openbeheer, item), "_expand").get("zaakobjecttypen"))
    assert [z.get("url") for z in shown] == [added["url"]]
    unknown = f"{catalogi_service}/zaaktypen/{UNKNOWN_UUID}/publish/"
    expect_status(openbeheer.post(unknown), HTTPStatus.NOT_FOUND)


@pytest.mark.requires("openzaak", "cluster")
@pytest.mark.source(
    f"{UPSTREAM}/zgw/informatieobjecttypen/tests/test_views.py",
    "test_retrieve_with_filter_catalogus, test_retrieve_with_filter_zaaktype, test_create,"
    " test_patch_informatieobjecttype, test_put_informatieobjecttype, test_delete_informatieobjecttype.",
)
@pytest.mark.scenario("""
    Given the beheerder of Open Beheer is logged in
    When the beheerder lists the informatieobjecttypen of the test catalogus and of the test zaaktype
    Then both lists include the test zaaktype's informatieobjecttype
    When the beheerder creates a concept informatieobjecttype, changes it, replaces it and deletes it
    Then Open Zaak has it with each change, and then no longer
""")
def test_beheerder_manages_a_concept_informatieobjecttype(
    podiumd_env: Environment,
    openbeheer: requests.Session,
    catalogi_service: str,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    test_zaaktype: JsonObject,
) -> None:
    """The list filters on catalogus and zaaktype; POST, PATCH, PUT and DELETE reach Open Zaak."""
    api = f"{catalogi_service}/informatieobjecttypen/"
    own = sorted(str(openzaak.get(u)["omschrijving"]) for u in strings(test_zaaktype["informatieobjecttypen"]))
    assert own

    def listed(**query: str) -> list[str]:
        found = expect_status(openbeheer.get(api, params=query), HTTPStatus.OK).json()
        return sorted(str(i["omschrijving"]) for i in entries(found.get("results")))

    # Both filters take a uuid; a URL matches nothing, as with the zaaktypen filter (open-beheer-2).
    assert listed(zaaktype=uuid_of(test_zaaktype["url"])) == own
    assert set(own) <= set(listed(catalogus=uuid_of(test_zaaktype["catalogus"])))
    omschrijving = registry.tagged(f"iot-{secrets.token_hex(3)}")
    forget_catalogus_type(podiumd_env, registry, omschrijving)
    body = {
        "catalogus": test_zaaktype["catalogus"],
        "omschrijving": omschrijving,
        "vertrouwelijkheidaanduiding": "openbaar",
        "beginGeldigheid": today(),
        "informatieobjectcategorie": "podiumd-tests",
    }
    url = str(expect_status(openbeheer.post(api, json=body), HTTPStatus.CREATED).json()["url"])
    item = f"{api}{uuid_of(url)}/"
    expect_status(openbeheer.patch(item, json={"informatieobjectcategorie": "gewijzigd"}), HTTPStatus.OK)
    assert openzaak.get(url)["informatieobjectcategorie"] == "gewijzigd"
    replaced = {**replacement(openbeheer, item), "informatieobjectcategorie": "vervangen"}
    expect_status(openbeheer.put(item, json=replaced), HTTPStatus.OK)
    assert openzaak.get(url)["informatieobjectcategorie"] == "vervangen"
    expect_status(openbeheer.delete(item), HTTPStatus.NO_CONTENT)
    openzaak.request("GET", url, HTTPStatus.NOT_FOUND)


@pytest.mark.requires("openzaak", "objecten", "cluster")
@pytest.mark.source(
    f"{UPSTREAM}/zgw/zaaktype/tests/test_zaaktype_detail.py",
    "test_retrieve_zaaktype: the detail of a zaaktype expands its related types; a beheerder edits a concept.",
)
@pytest.mark.xfail(
    strict=True,
    raises=DefectSymptomError,
    reason="[open-beheer-3] Open Beheer 0.9.1 lists no zaakobjecttypen on a concept zaaktype (no status=alles);"
    " not yet reported upstream",
)
@pytest.mark.scenario("""
    Given a concept zaaktype with a zaakobjecttype in Open Zaak
    When the beheerder opens the zaaktype in Open Beheer
    Then Open Beheer shows its zaakobjecttype
""")
def test_concept_zaaktype_shows_its_zaakobjecttypen(
    podiumd_env: Environment,
    openbeheer: requests.Session,
    catalogi_service: str,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    selectielijst_zaaktype: JsonObject,
) -> None:
    """The detail of a concept zaaktype lists its zaakobjecttype."""
    zaaktype = make_publishable_zaaktype(podiumd_env, openzaak, registry, selectielijst_zaaktype)
    added = add_zaakobjecttype(openzaak, str(zaaktype["url"]), objecttype_url(podiumd_env, ITA_OBJECTTYPES[0]))
    item = f"{catalogi_service}/zaaktypen/{uuid_of(zaaktype['url'])}/"
    shown = entries(section(detail(openbeheer, item), "_expand").get("zaakobjecttypen"))
    with symptom():
        assert [z.get("url") for z in shown] == [added["url"]]


@pytest.mark.requires("openzaak", "objecten", "objecttypen", "cluster")
@pytest.mark.source(
    "upstream maykinmedia/open-object CHANGELOG.rst",
    "4.0.0 (#564): objecttypes are served on the Objecten host; URLs on the old Objecttypen host still work.",
)
@pytest.mark.xfail(
    strict=True,
    raises=DefectSymptomError,
    reason="[open-beheer-4] Open Beheer 0.9.1 expands an objecttype only on the host of its Objecttypen service;"
    " not yet reported upstream",
)
@pytest.mark.scenario("""
    Given a published zaaktype with two zaakobjecttypen on the objecttype Afdeling
    And one names it on the Objecten address and one on the old Objecttypen address
    When the beheerder opens the zaaktype in Open Beheer
    Then Open Beheer shows the objecttype Afdeling for both
""")
def test_zaakobjecttype_shows_its_objecttype_on_either_address(  # fixtures
    podiumd_env: Environment,
    openbeheer: requests.Session,
    urls: dict[str, str],
    catalogi_service: str,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    selectielijst_zaaktype: JsonObject,
) -> None:
    """Both zaakobjecttypen of the zaaktype show the objecttype's name."""
    zaaktype = make_publishable_zaaktype(podiumd_env, openzaak, registry, selectielijst_zaaktype)
    afdeling = objecttype_url(podiumd_env, ITA_OBJECTTYPES[0])
    for objecttype in (afdeling, f"{urls['objecttypen']}/api/v2/objecttypes/{uuid_of(afdeling)}"):
        add_zaakobjecttype(openzaak, str(zaaktype["url"]), objecttype)
    publish(openzaak, zaaktype)
    item = f"{catalogi_service}/zaaktypen/{uuid_of(zaaktype['url'])}/"
    shown = entries(section(detail(openbeheer, item), "_expand").get("zaakobjecttypen"))
    with symptom():
        assert [section(section(z, "_expand"), "objecttype").get("name") for z in shown] == [
            ITA_OBJECTTYPES[0],
            ITA_OBJECTTYPES[0],
        ]


@pytest.mark.requires("openzaak", "cluster")
@pytest.mark.source(
    f"{UPSTREAM}/zgw/eigenschappen/tests/test_views.py",
    "test_create: a new eigenschap is created on the zaaktype; the other related types answer with their url.",
)
@pytest.mark.xfail(
    strict=True,
    raises=DefectSymptomError,
    reason="[open-beheer-5] Open Beheer 0.9.1 answers a new eigenschap without its url; not yet reported upstream",
)
@pytest.mark.scenario("""
    Given a concept zaaktype in Open Zaak
    When the beheerder adds an eigenschap to it in Open Beheer
    Then Open Beheer answers with the new eigenschap's address
""")
def test_new_eigenschap_answers_its_url(
    podiumd_env: Environment,
    openbeheer: requests.Session,
    catalogi_service: str,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    selectielijst_zaaktype: JsonObject,
) -> None:
    """POST of an eigenschap answers 201 with its url, as the other related types do."""
    zaaktype = make_publishable_zaaktype(podiumd_env, openzaak, registry, selectielijst_zaaktype)
    path = f"{catalogi_service}/zaaktypen/{uuid_of(zaaktype['url'])}/eigenschappen/"
    body = {"naam": "kenmerk", "definitie": "Kenmerk", "formaat": "tekst"}
    added = unwrapped(expect_status(openbeheer.post(path, json=body), HTTPStatus.CREATED))
    with symptom():
        assert added.get("url"), added
