"""Unit tests for the productaanvraag form, its zaaktype in ZAC and its cleanup."""

import json

from urllib.parse import unquote

import pytest
import requests

from podiumd_tests import zac_productaanvraag
from podiumd_tests.bootstrap.bpmn import INTAKE
from podiumd_tests.clients.api import ApiClient
from podiumd_tests.json_data import section
from podiumd_tests.openformulieren import json_of_variables
from podiumd_tests.openformulieren import map_component
from podiumd_tests.openformulieren import productaanvraag_registration
from podiumd_tests.seed.catalogi import ZaaktypeTypes
from podiumd_tests.seed.objecten import TYPE_VERSIONS
from podiumd_tests.seed.objecten import forget_productaanvraag
from podiumd_tests.seed.registry import ResourceRegistry

API = "https://api.example.test"


@pytest.mark.parametrize(
    ("login", "wanted"),
    [
        ("digid_oidc", [{"inpBsn": "{{ variables.auth_bsn }}", "rolOmschrijvingGeneriek": "initiator"}]),
        (
            "eherkenning_oidc",
            [
                {
                    "kvkNummer": "{{ variables.auth_kvk }}",
                    "vestigingsNummer": "{{ variables.auth_context_branch_number }}",
                    "rolOmschrijvingGeneriek": "initiator",
                }
            ],
        ),
        ("", None),
    ],
)
def test_registration_template_names_the_type_and_the_logged_in_initiator(profile_factory, env_factory, login, wanted):
    env = env_factory(profile_factory(urls={"objecten": API}))
    registration = productaanvraag_registration(env, f"{API}/objecttypes/ot1/", "ptest-type", login=login)
    options = section(registration, "options")
    assert (registration["objects_api"], options["objecttype"]) == (f"{API}/api/v2/", "ot1")
    rendered = str(options["content_json"]).replace("{% json_summary %}", "{}")
    content = json.loads(rendered)
    assert content["type"] == "ptest-type"
    assert content.get("betrokkenen") == wanted
    assert "zaakgegevens" not in content


def test_registration_template_fills_further_fields_from_form_variables(profile_factory, env_factory):
    env = env_factory(profile_factory(urls={"objecten": API}))
    zaakgegevens = json_of_variables(toelichting="uitleg", geometry="locatie")
    registration = productaanvraag_registration(env, f"{API}/objecttypes/ot1/", "t", zaakgegevens=zaakgegevens)
    rendered = str(section(registration, "options")["content_json"]).replace("{% json_summary %}", "{}")
    rendered = rendered.replace("{% as_json variables.uitleg %}", '"x"')
    content = json.loads(rendered.replace("{% as_json variables.locatie %}", '{"type": "Point"}'))
    assert content["zaakgegevens"] == {"toelichting": "x", "geometry": {"type": "Point"}}


@pytest.mark.parametrize("documenttype", [("PTEST", "000000000", "bijlage"), None])
def test_registration_stores_the_pdf_and_uploads_only_with_a_documenttype(profile_factory, env_factory, documenttype):
    env = env_factory(profile_factory(urls={"objecten": API}))
    registration = productaanvraag_registration(env, f"{API}/objecttypes/ot1/", "t", documenttype=documenttype)
    options = section(registration, "options")
    rendered = str(options["content_json"]).replace("{% json_summary %}", "{}")
    content = json.loads(rendered.replace("{% uploaded_attachment_urls %}", "[]"))
    domein, rsin, omschrijving = documenttype or ("", "", "")
    assert options["catalogue"] == {"domain": domein, "rsin": rsin}
    assert options.get("organisatie_rsin") == (rsin or None)
    assert (options["iot_submission_report"], options["iot_attachment"]) == (omschrijving, omschrijving)
    assert ("pdf" in content, "bijlagen" in content) == (bool(documenttype), bool(documenttype))


def test_forget_productaanvraag_deletes_the_objects_of_the_kenmerk(fake_http):
    found = {"results": [{"url": f"{API}/objects/o1"}], "next": None}
    sent = fake_http({"GET /objects": (200, found), "DELETE /objects/o1": (204, None)})
    registry = ResourceRegistry("ptest-x")
    forget_productaanvraag(ApiClient(requests.Session(), API, {}), registry, "OF-1")
    registry.cleanup()
    assert [(s.method, s.url.split("?")[0]) for s in sent] == [
        ("GET", f"{API}/objects"),
        ("DELETE", f"{API}/objects/o1"),
    ]


def test_productaanvraag_zaaktype_sets_the_aanvraagtype_and_the_koppelingen(monkeypatch, env_factory, profile_factory):
    saved = []
    monkeypatch.setattr(
        zac_productaanvraag,
        "make_zac_zaaktype",
        lambda *_args, **kwargs: saved.append(kwargs["zaakafhandelparameters"]),
    )
    monkeypatch.setattr(zac_productaanvraag, "zac_as_admin", lambda _env: "zac")
    env = env_factory(profile_factory(urls={"zac": "https://zac.example.test"}))
    types = ZaaktypeTypes()
    client = ApiClient(requests.Session(), API, {})
    zac = zac_productaanvraag.productaanvraag_zaaktype(
        env, client, ResourceRegistry("ptest-x"), {}, aanvraagtype="ptest-a", types=types
    )
    assert zac == "zac"
    assert saved == [
        {
            "productaanvraagtype": "ptest-a",
            "betrokkeneKoppelingen": {"brpKoppelen": True, "kvkKoppelen": True},
        }
    ]


def stub_form(monkeypatch):
    monkeypatch.setattr(zac_productaanvraag, "make_form", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(zac_productaanvraag, "logged_in_submission", lambda *_args: ("http", {"id": "s"}, {}))
    result = {"publicReference": "OF-1"}
    monkeypatch.setattr(zac_productaanvraag, "complete_submission", lambda *_args, **_kwargs: result)
    monkeypatch.setattr(zac_productaanvraag, "forget_productaanvraag", lambda *_args: None)


def digid_aanvraag(env):
    objecten = ApiClient(requests.Session(), API, {})
    return zac_productaanvraag.submit_digid_aanvraag(
        env, objecten, ResourceRegistry("ptest-x"), objecttype=f"{API}/ot/1", aanvraagtype="t", bsn="1"
    )


def test_digid_aanvraag_returns_the_registered_data(monkeypatch, env_factory, profile_factory, fake_http):
    stub_form(monkeypatch)
    found = {"results": [{"record": {"data": {"bron": {"kenmerk": "OF-1"}}}}], "next": None}
    fake_http({"GET /objects": (200, found)})
    assert digid_aanvraag(env_factory(profile_factory(urls={"objecten": API}))) == {"bron": {"kenmerk": "OF-1"}}


def test_digid_aanvraag_without_its_object_fails(monkeypatch, env_factory, profile_factory, fake_http):
    stub_form(monkeypatch)
    fake_http({"GET /objects": (200, {"results": [], "next": None})})
    with pytest.raises(AssertionError, match="0 productaanvraag objects"):
        digid_aanvraag(env_factory(profile_factory(urls={"objecten": API})))


def test_productaanvraag_rollen_names_only_the_rollen_taken_from_the_aanvraag(fake_http):
    def rol(toelichting, betrokkene_type, identificatie):
        return {
            "roltoelichting": toelichting,
            "omschrijvingGeneriek": "initiator",
            "betrokkeneType": betrokkene_type,
            "betrokkeneIdentificatie": identificatie,
        }

    rollen = [
        rol(zac_productaanvraag.OVERGENOMEN, "natuurlijk_persoon", {"inpBsn": "999993653"}),
        rol(zac_productaanvraag.OVERGENOMEN, "niet_natuurlijk_persoon", {"kvkNummer": "68750110"}),
        rol("added by hand", "natuurlijk_persoon", {"inpBsn": "999990755"}),
    ]
    sent = fake_http({"GET /zaken/api/v1/rollen": (200, {"results": rollen, "next": None})})
    found = zac_productaanvraag.productaanvraag_rollen(ApiClient(requests.Session(), API, {}), {"url": f"{API}/z1"})
    assert found == {
        ("initiator", "natuurlijk_persoon", "999993653"),
        ("initiator", "niet_natuurlijk_persoon", "68750110"),
    }
    assert f"zaak={API}" in unquote(sent[0].url)


@pytest.mark.parametrize("added", [set(), {("initiator", "natuurlijk_persoon", "1")}])
def test_added_rollen_waits_for_a_rol(monkeypatch, added):
    monkeypatch.setattr(zac_productaanvraag, "productaanvraag_rollen", lambda *_args: added)
    monkeypatch.setattr(zac_productaanvraag, "wait_until", lambda probe, **_kw: probe())
    result = zac_productaanvraag.added_rollen(ApiClient(requests.Session(), API, {}), {"identificatie": "Z1"})
    assert result == (added or None)


@pytest.mark.parametrize(("linked", "wanted"), [(f"{API}/objects/o1", True), (f"{API}/objects/o2", False)])
def test_paired_zaak_waits_for_the_zaakobject_of_the_productaanvraag(monkeypatch, fake_http, linked, wanted):
    seen = []
    monkeypatch.setattr(zac_productaanvraag, "wait_until", lambda probe, **_kw: seen.append(probe()))
    sent = fake_http({"GET /zaken/api/v1/zaakobjecten": (200, {"results": [{"object": linked}], "next": None})})
    zaak = {"url": f"{API}/z1", "identificatie": "Z1"}
    zac_productaanvraag.paired_zaak(ApiClient(requests.Session(), API, {}), zaak, {"url": f"{API}/objects/o1"})
    assert seen == [wanted]
    assert f"zaak={API}/z1" in unquote(sent[0].url)


def test_map_component_allows_only_its_interaction():
    component = map_component("polygon")
    assert (component["type"], component["key"]) == ("map", "locatie")
    assert component["interactions"] == {"marker": False, "polyline": False, "polygon": True}


@pytest.mark.parametrize(
    ("geometry", "wanted"),
    [
        ({"type": "Point", "coordinates": [52.1, 4.2]}, [4.2, 52.1]),
        ({"type": "LineString", "coordinates": [[52.1, 4.2], [52.3, 4.4]]}, [[4.2, 52.1], [4.4, 52.3]]),
        ({"type": "Polygon", "coordinates": [[[52.1, 4.2], [52.3, 4.4]]]}, [[[4.2, 52.1], [4.4, 52.3]]]),
    ],
)
def test_zaakgeometrie_puts_the_longitude_first(geometry, wanted):
    assert zac_productaanvraag.zaakgeometrie(geometry) == {"type": geometry["type"], "coordinates": wanted}


def test_form_aanvraag_makes_the_form_and_forgets_its_object(monkeypatch, env_factory, profile_factory):
    made, submitted, forgotten = [], [], []
    monkeypatch.setattr(zac_productaanvraag, "make_form", lambda _env, _reg, slug, *_args: made.append(slug))

    def submit(_env, _http, _reg, slug, data, *, registers, **_timeout):
        submitted.append((slug, dict(data), registers))
        return {"publicReference": "OF-1", "submission": "s1"}

    monkeypatch.setattr(zac_productaanvraag, "submit", submit)
    monkeypatch.setattr(
        zac_productaanvraag, "forget_productaanvraag", lambda _o, _r, kenmerk: forgotten.append(kenmerk)
    )
    env = env_factory(profile_factory())
    objecten = ApiClient(requests.Session(), API, {})
    data = {"omschrijving": "ptest-x-f"}
    status = zac_productaanvraag.submit_form_aanvraag(
        env, requests.Session(), objecten, ResourceRegistry("ptest-x"), {}, [], data, registers=False
    )
    assert status["publicReference"] == "OF-1"
    assert (made, submitted, forgotten) == (["ptest-x-f"], [("ptest-x-f", data, False)], ["OF-1"])


def test_handled_zaak_ends_the_process_at_cleanup_and_waits_for_the_intake(monkeypatch):
    zaak = {"uuid": "z1", "identificatie": "ZAAK-1"}
    calls = []
    monkeypatch.setattr(zac_productaanvraag, "productaanvraag_zaak", lambda _oz, _reg, kenmerk: {**zaak, "k": kenmerk})
    monkeypatch.setattr(
        zac_productaanvraag, "end_process_at_cleanup", lambda *args: calls.append(("end", args[3]["uuid"]))
    )
    monkeypatch.setattr(zac_productaanvraag, "open_task", lambda _zac, _url, uuid, name: calls.append((name, uuid)))
    openzaak = ApiClient(requests.Session(), API, {})
    found = zac_productaanvraag.handled_zaak(requests.Session(), API, openzaak, ResourceRegistry("ptest-x"), "OF-1")
    assert found["k"] == "OF-1"
    assert calls == [("end", "z1"), (INTAKE, "z1")]


def test_registration_uses_the_objecttype_version_new_objects_get(monkeypatch, profile_factory, env_factory):
    env = env_factory(profile_factory(urls={"objecten": API}))
    objecttype = f"{API}/objecttypes/ot1"
    assert section(productaanvraag_registration(env, objecttype, "t"), "options")["objecttype_version"] == 1
    monkeypatch.setitem(TYPE_VERSIONS, objecttype, 2)
    assert section(productaanvraag_registration(env, objecttype, "t"), "options")["objecttype_version"] == 2
