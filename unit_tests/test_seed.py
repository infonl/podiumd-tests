"""Unit tests for the Open Zaak, Open Klant, Objecten and Open Notificaties factories."""

import base64
import json
import threading

from types import SimpleNamespace
from typing import cast

import pytest
import requests

from podiumd_tests.clients.api import ApiClient
from podiumd_tests.environment import Environment
from podiumd_tests.json_data import JsonObject
from podiumd_tests.json_data import section
from podiumd_tests.seed import objecten as objecten_module
from podiumd_tests.seed import openklant
from podiumd_tests.seed import openvtb
from podiumd_tests.seed import openzaak
from podiumd_tests.seed import referentielijsten
from podiumd_tests.seed.objecten import clean_up_logboek
from podiumd_tests.seed.objecten import created_notificatie
from podiumd_tests.seed.objecten import make_productaanvraag
from podiumd_tests.seed.objecten import objecttype_url
from podiumd_tests.seed.opennotificaties import CALLBACK_AUTH
from podiumd_tests.seed.opennotificaties import OI_WEBHOOK
from podiumd_tests.seed.opennotificaties import abonnementen
from podiumd_tests.seed.opennotificaties import delivery_attempts
from podiumd_tests.seed.opennotificaties import dispatch_deliveries
from podiumd_tests.seed.opennotificaties import is_sent_cloudevents
from podiumd_tests.seed.opennotificaties import make_abonnement
from podiumd_tests.seed.opennotificaties import make_cloudevent_abonnement
from podiumd_tests.seed.opennotificaties import oi_notifications_missing
from podiumd_tests.seed.opennotificaties import scheduled_deliveries
from podiumd_tests.seed.opennotificaties import subscribed_kanalen
from podiumd_tests.seed.registry import ResourceRegistry

API = "https://api.example.test/v1"
ZAAK = f"{API}/zaken/api/v1/zaken/z1"


def api() -> ApiClient:
    return ApiClient(requests.Session(), API, {})


def calls(sent) -> list[tuple[str, str]]:
    """(method, path below API without query) of each sent request."""
    return [(s.method, s.url.split("?")[0].removeprefix(API)) for s in sent]


def body(sent) -> JsonObject:
    return json.loads(sent.body)


type _Answer = tuple[int, dict[str, object]]


def results(*items: JsonObject) -> _Answer:
    return 200, {"results": list(items), "next": None}


def created(path: str) -> dict[str, _Answer]:
    """POST on path answers an object at path/new; DELETE of it 204."""
    return {
        f"POST /v1/{path}": (201, {"url": f"{API}/{path}/new", "uuid": "u-new"}),
        f"DELETE /v1/{path}/new": (204, {}),
    }


@pytest.mark.parametrize(
    ("factory", "path"),
    [
        (lambda c, r: openzaak.make_zaak(c, r, "zt"), "zaken/api/v1/zaken"),
        (lambda c, r: openzaak.make_rol(c, r, {"url": ZAAK}, "rt", inpBsn="1"), "zaken/api/v1/rollen"),
        (lambda c, r: openzaak.make_document(c, r, "iot"), "documenten/api/v1/enkelvoudiginformatieobjecten"),
        (lambda c, r: openzaak.link_document(c, r, {"url": ZAAK}, {"url": "d"}), "zaken/api/v1/zaakinformatieobjecten"),
        (
            lambda c, r: openzaak.link_besluit_document(c, r, {"url": "b"}, {"url": "d"}),
            "besluiten/api/v1/besluitinformatieobjecten",
        ),
        (lambda c, r: openzaak.make_concept_zaaktype(c, r, "cat"), "catalogi/api/v1/zaaktypen"),
        (openzaak.make_applicatie, "autorisaties/api/v1/applicaties"),
        (openklant.make_partij, "partijen"),
        (openklant.make_organisatie, "partijen"),
        (lambda c, r: openklant.make_partij_identificator(c, r, {"uuid": "p"}, "bsn", "1"), "partij-identificatoren"),
        (lambda c, r: openklant.make_digitaal_adres(c, r, {"uuid": "p"}, "a@example.invalid"), "digitaleadressen"),
        (openklant.make_klantcontact, "klantcontacten"),
        (lambda c, r: openklant.make_betrokkene(c, r, {"uuid": "k"}, None), "betrokkenen"),
        (openklant.make_actor, "actoren"),
        (lambda c, r: openklant.make_internetaak(c, r, {"uuid": "k"}, [{"uuid": "a"}]), "internetaken"),
        (lambda c, r: openklant.make_onderwerpobject(c, r, {"uuid": "k"}, "z"), "onderwerpobjecten"),
        (lambda c, r: objecten_module.make_object(c, r, "ot", {"a": 1}), "objects"),
        (lambda c, r: make_abonnement(c, r, "https://cb.test/", "zaken", {}), "abonnement"),
        (lambda c, r: make_cloudevent_abonnement(c, r, "https://cb.test/", "nl.overheid.berichten."), "abonnement"),
        (lambda c, r: openvtb.make_taak(c, r, "betaaltaken"), "betaaltaken"),
        (openvtb.make_verzoektype, "verzoektypen"),
        (lambda c, r: openvtb.make_verzoek(c, r, "vt", {"diameter": 1}), "verzoeken"),
    ],
)
def test_factories_post_and_delete_at_cleanup(fake_http, factory, path):
    sent = fake_http(created(path))
    registry = ResourceRegistry("run1")
    assert factory(api(), registry)["url"] == f"{API}/{path}/new"
    registry.cleanup()
    assert calls(sent) == [("POST", f"/{path}"), ("DELETE", f"/{path}/new")]


def test_objecttype_is_run_tagged_and_deleted_by_its_snippet(fake_http, monkeypatch):
    sent = fake_http(created("objecttypes") | {"POST /v1/objecttypes/new/versions": (201, {"version": 1})})
    ran = []
    monkeypatch.setattr("podiumd_tests.seed.registry.run_snippet", lambda _k, d, n, p: ran.append((d, n, p)))
    registry = ResourceRegistry("ptest-2611111200abcd")
    env = SimpleNamespace(kube=object(), deployment_for=lambda component: f"{component}-deploy")
    assert objecten_module.make_objecttype(env, api(), registry) == {"version": 1}  # pyright: ignore[reportArgumentType]
    registry.cleanup()
    name = str(body(sent[0])["name"])
    assert name.startswith("ptest-2611111200abcd-objecttype-")
    assert body(sent[1])["status"] == "draft"
    assert ran == [("objecttypen-deploy", "objecttypen_tagged", {"action": "delete", "name": name})]


@pytest.mark.parametrize(("notes", "error"), [([], None), (["1 granted key(s) are no Objecten token"], "no Objecten")])
def test_granted_objecttype_is_published_with_rights_for_the_tokens(monkeypatch, notes, error):
    ran = []

    def run(_kube, deployment, name, params):
        ran.append((deployment, name, params))
        return {"present": True, "uuid": "u1", "notes": notes}

    monkeypatch.setattr(objecten_module, "run_snippet", run)
    monkeypatch.setattr("podiumd_tests.seed.registry.run_snippet", run)
    registry = ResourceRegistry("ptest-2611111200abcd")
    env = SimpleNamespace(kube=object(), deployment_for=lambda component: f"{component}-deploy")
    if error:
        with pytest.raises(AssertionError, match=error):
            objecten_module.make_granted_objecttype(env, registry, {"type": "object"}, ["t1", "t2"])  # pyright: ignore[reportArgumentType]
        return
    name = objecten_module.make_granted_objecttype(env, registry, {"type": "object"}, ["t1", "t2"], ["r1"])  # pyright: ignore[reportArgumentType]
    assert name.startswith("ptest-2611111200abcd-objecttype-")
    params = ran[0][2]
    assert (ran[0][:2], params["grants"], params["schema"]) == (
        ("objecttypen-deploy", "objecttypen_published"),
        {"r1": "read_only", "t1": "read_and_write", "t2": "read_and_write"},
        {"type": "object"},
    )
    registry.cleanup()
    assert ran[-1] == ("objecttypen-deploy", "objecttypen_tagged", {"action": "delete", "name": name})


def test_make_tabel_creates_it_and_cleanup_deletes_it(monkeypatch):
    ran = []
    monkeypatch.setattr(referentielijsten, "run_snippet", lambda _k, d, n, p: ran.append((d, n, p)))
    monkeypatch.setattr("podiumd_tests.seed.registry.run_snippet", lambda _k, d, n, p: ran.append((d, n, p)))
    registry = ResourceRegistry("run1")
    env = SimpleNamespace(kube=object(), deployment_for=lambda component: f"{component}-deploy")
    referentielijsten.make_tabel(env, registry, "t", [{"code": "a", "naam": "A"}])  # pyright: ignore[reportArgumentType]
    referentielijsten.make_tabel(env, registry, "u", [], einddatum="2026-01-01")  # pyright: ignore[reportArgumentType]
    registry.cleanup()
    assert ran == [
        (
            "referentielijsten-deploy",
            "referentielijsten_tabel",
            {"action": "create", "code": "t", "naam": "t", "items": [{"code": "a", "naam": "A"}]},
        ),
        (
            "referentielijsten-deploy",
            "referentielijsten_tabel",
            {"action": "create", "code": "u", "naam": "u", "items": [], "einddatum": "2026-01-01"},
        ),
        ("referentielijsten-deploy", "referentielijsten_tabel", {"action": "delete", "code": "u"}),
        ("referentielijsten-deploy", "referentielijsten_tabel", {"action": "delete", "code": "t"}),
    ]


def test_named_objecttypes_and_newest_version(fake_http):
    versions = [f"{API}/objecttypes/a/versions/{number}" for number in (2, 10, 9)]
    fake_http(
        {
            "/v1/objecttypes": results({"name": "Productaanvraag-Dimpact-oud"}, {"name": "P", "versions": versions}),
            "/v1/objecttypes/a/versions/10": (200, {"version": 10}),
        }
    )
    found = objecten_module.named_objecttypes(api(), "P")
    assert len(found) == 1
    assert objecten_module.newest_version(api(), found[0]) == {"version": 10}


def test_dimpact_productaanvraag_schema_is_the_vendored_copy():
    schema = objecten_module.dimpact_productaanvraag_schema()
    assert (schema["$id"], schema["required"]) == (
        "https://open-objecten.org/schemas/productaanvraag",
        ["bron", "type", "aanvraaggegevens"],
    )


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ({"data": {"P.json": '{"type": "object"}', "Q.json": "{}", "notes": "x"}}, {"P": {"type": "object"}, "Q": {}}),
        (None, {}),
    ],
)
def test_chart_objecttype_schemas_are_the_json_files_of_the_charts_configmap(
    env_factory, fake_runner, answer, expected
):
    fake_runner.answers[f"get configmap {objecten_module.CHART_SCHEMAS}"] = (0, json.dumps(answer) if answer else "")
    assert objecten_module.chart_objecttype_schemas(env_factory()) == expected


def test_reply_is_a_klantcontact_of_the_partij_that_points_at_the_question(fake_http):
    sent = fake_http({**created("klantcontacten"), **created("betrokkenen"), **created("onderwerpobjecten")})
    openklant.make_reply(api(), ResourceRegistry("run1"), {"uuid": "q"}, {"uuid": "p"}, inhoud="Antwoord")
    assert calls(sent) == [("POST", "/klantcontacten"), ("POST", "/betrokkenen"), ("POST", "/onderwerpobjecten")]
    assert body(sent[0])["inhoud"] == "Antwoord"
    assert section(body(sent[1]), "wasPartij") == {"uuid": "p"}
    assert body(sent[2]) == {"klantcontact": {"uuid": "u-new"}, "wasKlantcontact": {"uuid": "q"}}


def test_klantcontacten_about_an_object_are_deleted_with_their_trees_at_cleanup(fake_http):
    about = {"klantcontact": {"url": f"{API}/klantcontacten/k1"}, "onderwerpobjectidentificator": {"objectId": "z1"}}
    other = {"klantcontact": {"url": f"{API}/klantcontacten/k2"}, "onderwerpobjectidentificator": {"objectId": "z2"}}
    sent = fake_http(
        {
            "GET /v1/onderwerpobjecten": results(about, other),
            "GET /v1/klantcontacten/k1": (404, {}),
        }
    )
    assert openklant.object_klantcontacten(api(), "z1") == [f"{API}/klantcontacten/k1"]
    registry = ResourceRegistry("run1")
    openklant.clean_up_object_klantcontacten(api(), registry, "z1")
    registry.cleanup()
    assert calls(sent)[-1] == ("GET", "/klantcontacten/k1")


def test_digitaal_adres_of_a_partij_is_its_standard_address_unless_told_otherwise(fake_http):
    sent = fake_http(created("digitaleadressen"))
    registry = ResourceRegistry("run1")
    openklant.make_digitaal_adres(api(), registry, {"uuid": "p"}, "a@example.invalid")
    openklant.make_digitaal_adres(api(), registry, {"uuid": "p"}, "b@example.invalid", standaard=False)
    assert [body(request)["isStandaardAdres"] for request in sent] == [True, False]


def test_besluit_is_deleted_after_its_document_links(fake_http):
    path = "besluiten/api/v1/besluiten"
    links = "besluiten/api/v1/besluitinformatieobjecten"
    link = {"url": f"{API}/{links}/l1"}
    sent = fake_http(created(path) | {f"GET /v1/{links}": (200, [link]), f"DELETE /v1/{links}/l1": (204, {})})
    registry = ResourceRegistry("run1")
    openzaak.make_besluit(api(), registry, "bt")
    registry.cleanup()
    assert calls(sent) == [
        ("POST", f"/{path}"),
        ("GET", f"/{links}"),
        ("DELETE", f"/{links}/l1"),
        ("DELETE", f"/{path}/new"),
    ]


def test_bericht_is_deleted_in_the_django_shell_before_its_berichttype(fake_http):
    sent = fake_http(created("berichttypen") | {"POST /v1/berichten": (201, {"url": "b", "uuid": "b1"})})
    shell = []
    kube = SimpleNamespace(exec_django_shell=lambda deployment, code: shell.append((deployment, code)))
    env = SimpleNamespace(kube=kube, deployment_for=lambda component: f"{component}-deploy")
    registry = ResourceRegistry("run1")
    openvtb.make_bericht(env, api(), registry, "urn:ptest:1")  # pyright: ignore[reportArgumentType]
    assert body(sent[1])["berichtType"] == f"{API}/berichttypen/new"
    registry.cleanup()
    assert shell[0][0] == "openvtb-deploy"
    assert "uuid='b1'" in shell[0][1]
    assert calls(sent)[-1] == ("DELETE", "/berichttypen/new")


def test_verzoektype_with_a_schema_gets_a_published_version(fake_http):
    sent = fake_http(created("verzoektypen") | {"POST /v1/verzoektypen/new/versies": (201, {"versie": 1})})
    openvtb.make_verzoektype(api(), ResourceRegistry("run1"), openvtb.AANVRAAG_SCHEMA)
    assert body(sent[1]) == {"aanvraagGegevensSchema": openvtb.AANVRAAG_SCHEMA, "status": "published"}


def test_taak_body_has_the_required_fields_and_drops_none():
    registry = ResourceRegistry("run1")
    taak = openvtb.taak_body(registry, "urltaken", titel=None, toelichting="t")
    assert set(taak) == {"einddatumHandelingsTermijn", "details", "toelichting"}
    assert "toelichting" not in openvtb.without(taak, "toelichting")
    assert openvtb.without(taak, "uitvraagLink")["details"] == {}


def test_zaak_urn_names_the_zaaknummer_of_the_bronorganisatie():
    zaak = {"bronorganisatie": "002220647", "identificatie": "ZAAK-1"}
    assert openvtb.zaak_urn(zaak) == "urn:nld:rsin:002220647:zaak:zaaknummer:ZAAK-1"


def test_tagged_fields_carry_the_run_tag(fake_http):
    sent = fake_http(created("partijen") | created("documenten/api/v1/enkelvoudiginformatieobjecten"))
    registry = ResourceRegistry("run1")
    openklant.make_organisatie(api(), registry)
    openzaak.make_document(api(), registry, "iot", inhoud="hallo")
    partij, document = body(sent[0]), body(sent[1])
    assert partij["soortPartij"] == "organisatie"
    assert partij["partijIdentificatie"] == {"naam": "run1-bv"}
    assert base64.b64decode(str(document["inhoud"])) == b"hallo"
    assert (document["titel"], document["bestandsomvang"]) == ("run1-document", 5)


@pytest.mark.parametrize(
    ("kind", "objecttype", "register"),
    [
        ("bsn", "natuurlijk_persoon", "brp"),
        ("kvk_nummer", "niet_natuurlijk_persoon", "hr"),
        ("vestigingsnummer", "vestiging", "hr"),
    ],
)
def test_identificator_register_follows_its_kind(fake_http, kind, objecttype, register):
    sent = fake_http(created("partij-identificatoren"))
    openklant.make_partij_identificator(api(), ResourceRegistry("run1"), {"uuid": "p"}, kind, "123")
    identificator = section(body(sent[0]), "partijIdentificator")
    assert (identificator["codeObjecttype"], identificator["codeRegister"]) == (objecttype, register)


def test_random_numbers_have_their_format():
    bsn = openklant.random_bsn()
    weighted = sum(int(d) * w for d, w in zip(bsn, [9, 8, 7, 6, 5, 4, 3, 2, -1], strict=True))
    assert len(bsn) == 9
    assert weighted % 11 == 0
    assert len(openklant.random_kvk_nummer()) == 8
    assert len(openklant.random_vestigingsnummer()) == 12
    assert len(openklant.random_nummer()) == 10


def test_random_bsn_draws_again_after_a_leading_zero(monkeypatch):
    draws = iter("0000000010000000")
    monkeypatch.setattr(openklant, "_rng", SimpleNamespace(randint=lambda *_: int(next(draws))))
    assert openklant.random_bsn() == "100000009"


def test_delete_zaak_with_documents_accepts_500_once_the_zaak_is_gone(fake_http):
    sent = fake_http(
        {
            "GET /v1/zaken/api/v1/zaakinformatieobjecten": results({"informatieobject": f"{API}/doc"}),
            "DELETE /v1/zaken/api/v1/zaken/z1": (500, {}),
            "GET /v1/zaken/api/v1/zaken/z1": (404, {}),
            "DELETE /v1/doc": (204, {}),
        }
    )
    openzaak.delete_zaak(api(), ZAAK, with_documents=True)
    assert calls(sent) == [
        ("GET", "/zaken/api/v1/zaakinformatieobjecten"),
        ("DELETE", "/zaken/api/v1/zaken/z1"),
        ("GET", "/zaken/api/v1/zaken/z1"),
        ("DELETE", "/doc"),
    ]


def test_download_accepts_any_content_type(fake_http):
    sent = fake_http({"/v1/documenten/d1/download": (200, b"ptest")})
    response = openzaak.download(api(), {"url": f"{API}/documenten/d1"})
    assert (response.content, sent[0].headers["Accept"]) == (b"ptest", "*/*")


def test_audittrail_reads_the_entries_of_the_hoofdobject(env_factory, fake_runner):
    fake_runner.answers["get deployments"] = (0, json.dumps({"items": [{"metadata": {"name": "openzaak"}}]}))
    fake_runner.answers["exec -i deploy/openzaak"] = (0, 'PTEST_VALUE=[["zaak", "create", "ptest-id", "ptest", "t"]]\n')
    assert openzaak.audittrail(env_factory(), ZAAK) == [("zaak", "create", "ptest-id", "ptest", "t")]
    assert json.dumps({"url": ZAAK}).strip("{}") in fake_runner.stdins[-1]


def test_delivery_attempts_are_the_first_one_plus_the_retries(env_factory, fake_runner):
    fake_runner.answers["get deployments"] = (0, json.dumps({"items": [{"metadata": {"name": "opennotificaties"}}]}))
    fake_runner.answers["exec -i deploy/opennotificaties"] = (0, "PTEST_VALUE=5\n")
    assert delivery_attempts(env_factory()) == 6


def test_abonnementen_are_read_in_the_cluster(env_factory, fake_runner):
    fake_runner.answers["get deployments"] = (0, json.dumps({"items": [{"metadata": {"name": "opennotificaties"}}]}))
    fake_runner.answers["exec -i deploy/opennotificaties"] = (0, 'PTEST_VALUE=[{"callbackUrl": "https://cb.test/"}]\n')
    assert abonnementen(env_factory()) == [{"callbackUrl": "https://cb.test/"}]


def test_substatus_names_the_zaak(fake_http):
    sent = fake_http({"POST /v1/zaken/api/v1/substatussen": (201, {"url": "s1"})})
    assert openzaak.make_substatus(api(), {"url": ZAAK}, "bezig", doelgroep="betrokkenen") == {"url": "s1"}
    assert body(sent[0]) == {"zaak": ZAAK, "omschrijving": "bezig", "doelgroep": "betrokkenen"}


def test_scheduled_deliveries_count_and_dispatch_return_the_ids(env_factory, fake_runner):
    fake_runner.answers["get deployments"] = (0, json.dumps({"items": [{"metadata": {"name": "opennotificaties"}}]}))
    fake_runner.answers["exec -i deploy/opennotificaties"] = (0, "PTEST_VALUE=[7, 9]\n")
    assert scheduled_deliveries(env_factory(), "uuid1") == 2
    assert dispatch_deliveries(env_factory(), "uuid1", "https://mock/cb") == [7, 9]
    assert '"dispatch": true' in fake_runner.stdins[-1]


def test_zaak_maker_makes_zaken_with_a_client_per_thread(monkeypatch, env_factory):
    made = []
    monkeypatch.setattr(openzaak, "openzaak_client", lambda *_args: object())
    monkeypatch.setattr(
        openzaak, "make_zaak", lambda client, _registry, *args, **fields: made.append((client, args, fields))
    )
    create = openzaak.zaak_maker(env_factory(), "run1", ResourceRegistry("run1"), "zt", vertrouwelijkheidaanduiding="v")
    create()
    create()
    thread = threading.Thread(target=create)
    thread.start()
    thread.join()
    clients = [client for client, _args, _fields in made]
    assert clients[0] is clients[1]
    assert clients[2] is not clients[0]
    assert made[0][1:] == (("zt",), {"vertrouwelijkheidaanduiding": "v"})


def test_zaaktype_parts_and_close_zaak(fake_http):
    catalogi = "/v1/catalogi/api/v1"
    sent = fake_http(
        {
            f"{catalogi}/statustypen": results({"url": "st2", "volgnummer": 2}, {"url": "st1", "volgnummer": 1}),
            f"{catalogi}/roltypen": results({"omschrijvingGeneriek": "initiator", "url": "rt"}),
            f"{catalogi}/eigenschappen": results({"naam": "e", "url": "eu"}),
            f"{catalogi}/besluittypen": results({"url": "bt"}),
            f"{catalogi}/resultaattypen": results({"url": "rs"}),
            "POST /v1/zaken/api/v1/resultaten": (201, {}),
            "POST /v1/zaken/api/v1/statussen": (201, {}),
            "GET /v1/zaken/api/v1/zaken/z1": (200, {"url": ZAAK, "einddatum": "2026-10-19"}),
        }
    )
    parts = openzaak.zaaktype_parts(api(), {"url": "zt", "informatieobjecttypen": ["iot"]})
    assert [s["url"] for s in parts.statustypen] == ["st1", "st2"]
    assert (parts.roltypen, parts.eigenschappen) == ({"initiator": "rt"}, {"e": "eu"})
    assert (parts.informatieobjecttype, parts.besluittype, parts.resultaattypen) == ("iot", "bt", ["rs"])
    sent.clear()
    assert openzaak.close_zaak(api(), {"url": ZAAK}, parts)["einddatum"] == "2026-10-19"
    assert body(sent[0])["resultaattype"] == "rs"
    assert body(sent[1])["statustype"] == "st2"


def test_zaakobject_and_zaakeigenschap_bodies_name_the_zaak():
    parts = openzaak.ZaaktypeParts("zt", [], {}, "iot", {"kenteken": "eu"}, "", [])
    assert openzaak.zaakobject_body({"url": ZAAK})["zaak"] == ZAAK
    assert openzaak.zaakeigenschap_body({"url": ZAAK}, parts) == {
        "zaak": ZAAK,
        "eigenschap": "eu",
        "waarde": "12-AB-34",
    }


def test_objectinformatieobjecten_lists_by_the_document(fake_http):
    sent = fake_http({"GET /v1/documenten/api/v1/objectinformatieobjecten": results({"objectType": "zaak"})})
    assert openzaak.objectinformatieobjecten(api(), {"url": "d"}) == [{"objectType": "zaak"}]
    assert sent[0].url.endswith("?informatieobject=d")


@pytest.mark.parametrize(
    ("day", "period", "after"),
    [
        ("2026-11-12", "P5Y", "2031-11-12"),
        ("2026-01-31", "P1M", "2026-02-28"),
        ("2024-02-29", "P1Y", "2025-02-28"),
        ("2026-11-12", "P1Y6M2W1D", "2028-05-27"),
    ],
)
def test_after_period_clamps_to_the_end_of_the_month(day, period, after):
    assert openzaak.after_period(day, period) == after


def test_after_period_refuses_a_time_part():
    with pytest.raises(ValueError, match="PT1H"):
        openzaak.after_period("2026-11-12", "PT1H")


def test_clean_up_new_documents_deletes_links_and_documents(fake_http):
    sent = fake_http(
        {
            "GET /v1/zaken/api/v1/zaakinformatieobjecten": results(
                {"url": f"{API}/zio", "informatieobject": f"{API}/doc"}
            ),
            "DELETE /v1/zio": (204, {}),
            "DELETE /v1/doc": (204, {}),
        }
    )
    registry = ResourceRegistry("run1")
    openzaak.clean_up_new_documents(api(), registry, {"url": ZAAK})
    registry.cleanup()
    assert calls(sent)[1:] == [("DELETE", "/zio"), ("DELETE", "/doc")]


def test_delete_klantcontact_tree_deletes_inlined_objects_first(fake_http):
    expand = {
        "hadBetrokkenen": [{"url": f"{API}/b", "digitaleAdressen": [{"url": f"{API}/da"}]}],
        "leiddeTotInterneTaken": [{"url": f"{API}/it"}],
    }
    answers = {"GET /v1/klantcontacten/k": (200, {"_expand": expand})}
    sent = fake_http(answers | {f"DELETE /v1/{p}": (204, {}) for p in ("da", "it", "b", "klantcontacten/k")})
    openklant.delete_klantcontact_tree(api(), f"{API}/klantcontacten/k")
    assert [p for m, p in calls(sent) if m == "DELETE"] == ["/da", "/it", "/b", "/klantcontacten/k"]


def test_delete_klantcontact_tree_of_a_gone_klantcontact_only_looks(fake_http):
    sent = fake_http({"GET /v1/klantcontacten/k": (404, {})})
    openklant.delete_klantcontact_tree(api(), f"{API}/klantcontacten/k")
    assert [m for m, _ in calls(sent)] == ["GET"]


def test_partijen_of_lists_each_partij_once(fake_http):
    identificatoren = [{"identificeerdePartij": {"url": u}} for u in ("p1", "p2", "p1")]
    fake_http({"/v1/partij-identificatoren": results(*identificatoren)})
    assert openklant.partijen_of(api(), "123") == ["p1", "p2"]


def test_expanded_returns_the_inlined_objects(fake_http):
    fake_http({"/v1/partijen/p": (200, {"_expand": {"betrokkenen": [{"n": 1}]}})})
    assert openklant.expanded(api(), f"{API}/partijen/p", "betrokkenen") == [{"n": 1}]


def test_delete_partij_deletes_sub_identificators_before_their_parent(fake_http):
    refs = [{"url": f"{API}/id-kvk"}, {"url": f"{API}/id-vestiging"}]
    sent = fake_http(
        {
            "/v1/digitaleadressen": results({"url": f"{API}/da"}),
            "GET /v1/partijen/p": (200, {"partijIdentificatoren": refs}),
            "GET /v1/id-kvk": (200, {"url": f"{API}/id-kvk", "subIdentificatorVan": None}),
            "GET /v1/id-vestiging": (200, {"url": f"{API}/id-vestiging", "subIdentificatorVan": {"uuid": "kvk"}}),
        }
        | {f"DELETE /v1/{p}": (204, {}) for p in ("da", "id-kvk", "id-vestiging", "partijen/p")}
    )
    openklant.delete_partij(api(), f"{API}/partijen/p")
    assert [p for m, p in calls(sent) if m == "DELETE"] == ["/da", "/id-vestiging", "/id-kvk", "/partijen/p"]


def test_submission_contact_of_a_zaak_is_about_the_zaak_as_zac_looks_it_up(fake_http):
    paths = ("klantcontacten", "betrokkenen", "digitaleadressen", "onderwerpobjecten")
    sent = fake_http({k: v for p in paths for k, v in created(p).items()})
    registry = ResourceRegistry("run1")
    openklant.make_submission_contact(api(), registry, "z1", "a@example.invalid", codes=openklant.ZAC_ZAAK)
    identificator = section(body(sent[-1]), "onderwerpobjectidentificator")
    codes = (identificator["objectId"], identificator["codeObjecttype"], identificator["codeRegister"])
    assert codes == ("z1", "zaak", "open-zaak")


def test_submission_contact_cleanup_deletes_the_tree_by_onderwerp(fake_http):
    paths = ("klantcontacten", "betrokkenen", "digitaleadressen", "onderwerpobjecten")
    answers = {k: v for p in paths for k, v in created(p).items()}
    found = [{"url": f"{API}/klantcontacten/k", "inhoud": "other"}, {"url": f"{API}/klantcontacten/new", "inhoud": "x"}]
    answers |= {"GET /v1/klantcontacten": results(*found), "GET /v1/klantcontacten/new": (404, {})}
    sent = fake_http(answers)
    registry = ResourceRegistry("run1")
    openklant.make_submission_contact(api(), registry, "OF-1", "a@example.invalid", "0612345678")
    assert body(sent[0])["onderwerp"] == "OF-1"
    assert [body(s)["soortDigitaalAdres"] for s in sent[2:4]] == ["email", "telefoonnummer"]
    assert section(body(sent[4]), "onderwerpobjectidentificator")["codeObjecttype"] == "formulierinzending"
    assert openklant.klantcontacten_about(api(), "OF-1", "x") == [found[1]]
    sent.clear()
    registry.cleanup()
    assert {("GET", "/klantcontacten/k"), ("GET", "/klantcontacten/new")} <= set(calls(sent))


def objecten_env(monkeypatch, found: dict[str, str | int | None]) -> Environment:
    monkeypatch.setattr(objecten_module, "run_snippet", lambda *_args: found)
    env = SimpleNamespace(
        kube=None,
        deployment_for=lambda _component: "objecten",
        profile=SimpleNamespace(urls={"objecten": "https://objecten.test"}),
    )
    return cast("Environment", env)


@pytest.mark.parametrize(
    ("found", "url"),
    [
        ({"uuid": "u1"}, "https://objecten.test/api/v2/objecttypes/u1"),
        ({"url": "https://objecttypen.test/api/v2/objecttypes/u2"}, "https://objecttypen.test/api/v2/objecttypes/u2"),
    ],
)
def test_objecttype_url_from_uuid_or_url(monkeypatch, found, url):
    assert objecttype_url(objecten_env(monkeypatch, found), "VAC") == url


def test_objecttype_url_records_the_newest_published_version(monkeypatch):
    versions: dict[str, int] = {}
    monkeypatch.setattr(objecten_module, "TYPE_VERSIONS", versions)
    url = objecttype_url(objecten_env(monkeypatch, {"uuid": "u1", "version": 2}), "Afdeling")
    objecttype_url(objecten_env(monkeypatch, {"uuid": "u3", "version": None}), "Draft")
    assert versions == {url: 2}


def test_type_version_matches_the_objecttype_on_any_host(monkeypatch):
    monkeypatch.setattr(objecten_module, "TYPE_VERSIONS", {"https://objecten.test/api/v2/objecttypes/u1": 2})
    assert objecten_module.type_version("https://objecttypen.test/api/v2/objecttypes/u1") == 2
    assert objecten_module.type_version("https://objecten.test/api/v2/objecttypes/u2") == 1


def test_objecttype_url_of_an_unknown_objecttype(monkeypatch):
    with pytest.raises(LookupError, match="no objecttype VAC"):
        objecttype_url(objecten_env(monkeypatch, {}), "VAC")


def test_productaanvraag_and_logboek_cleanup(fake_http):
    sent = fake_http(
        created("objects")
        | {"GET /v1/objects": results({"url": f"{API}/objects/log"}), "DELETE /v1/objects/log": (204, {})}
    )
    registry = ResourceRegistry("run1")
    make_productaanvraag(api(), registry, "ot", "pat", "OF-1", betrokkenen=[{"inpBsn": "1"}])
    clean_up_logboek(api(), registry, "lt", "it1")
    registry.cleanup()
    data = section(section(body(sent[0]), "record"), "data")
    assert (data["type"], section(data, "bron")["kenmerk"], data["betrokkenen"]) == ("pat", "OF-1", [{"inpBsn": "1"}])
    assert "heeftBetrekkingOp__objectId__exact__it1" in sent[1].url
    assert calls(sent)[1:] == [("GET", "/objects"), ("DELETE", "/objects/log"), ("DELETE", "/objects/new")]


def test_created_notificatie_is_objectens_create_of_the_object():
    notificatie = created_notificatie({"url": f"{API}/objects/o", "type": "https://objecttypen.test/ot"})
    assert (notificatie["kanaal"], notificatie["resourceUrl"], notificatie["actie"]) == (
        "objecten",
        f"{API}/objects/o",
        "create",
    )
    assert section(notificatie, "kenmerken") == {"objectType": "https://objecttypen.test/ot"}
    assert str(notificatie["aanmaakdatum"]).endswith("Z")


def test_abonnement_sends_the_callback_auth(fake_http):
    sent = fake_http(created("abonnement"))
    make_abonnement(api(), ResourceRegistry("run1"), "https://cb.test/", "zaken", {"bronorganisatie": "1"})
    assert body(sent[0]) == {
        "callbackUrl": "https://cb.test/",
        "auth": CALLBACK_AUTH,
        "kanalen": [{"naam": "zaken", "filters": {"bronorganisatie": "1"}}],
    }


def test_document_in_parts_uploads_each_part_without_json_content_type(fake_http):
    eio = "/v1/documenten/api/v1/enkelvoudiginformatieobjecten"
    parts = [{"url": f"{API}/deel/1", "omvang": 3}, {"url": f"{API}/deel/2", "omvang": 2}]
    created_document = {"url": f"{API}{eio[3:]}/d", "lock": "L", "bestandsdelen": parts}
    sent = fake_http({f"POST {eio}": (201, created_document), "/v1/deel/1": (200, {}), "/v1/deel/2": (200, {})})
    document = openzaak.make_document_in_parts(api(), ResourceRegistry("run1"), "iot", b"abcde", bestandsnaam="x.bin")
    assert document["lock"] == "L"
    assert body(sent[0])["bestandsomvang"] == 5
    assert "inhoud" not in body(sent[0])
    uploads = sent[1:]
    assert [u.url for u in uploads] == [p["url"] for p in parts]
    assert all("multipart/form-data" in u.headers["Content-Type"] for u in uploads)
    assert b"abc" in uploads[0].body
    assert b"de" in uploads[1].body


def test_objects_of_a_versioned_objecttype_get_its_newest_published_version(fake_http, monkeypatch):
    objecttype = {"url": f"{API}/objecttypes/ot1", "versions": [f"{API}/v/1", f"{API}/v/2", f"{API}/v/3"]}
    sent = fake_http(
        {
            "GET /v1/objecttypes": (200, {"results": [objecttype, {"url": f"{API}/objecttypes/other"}], "next": None}),
            "/v1/v/1": (200, {"version": 1, "status": "published"}),
            "/v1/v/2": (200, {"version": 2, "status": "published"}),
            "/v1/v/3": (200, {"version": 3, "status": "draft"}),
        }
        | created("objects")
    )
    url = "https://objecten.example.test/api/v2/objecttypes/ot1"
    monkeypatch.setattr(objecten_module, "objecttype_url", lambda _env, _name: url)
    monkeypatch.setattr(objecten_module, "TYPE_VERSIONS", {})
    assert objecten_module.versioned_objecttype_url(object(), api(), "Productaanvraag") == url  # pyright: ignore[reportArgumentType]
    objecten_module.make_object(api(), ResourceRegistry("run1"), url, {})
    assert body(sent[-1])["record"]["typeVersion"] == 2  # pyright: ignore[reportIndexIssue]


VESTIGING = {"kvkNummer": "68750110", "vestigingsNummer": "000037178601", "rolOmschrijvingGeneriek": "initiator"}


@pytest.mark.parametrize(
    ("keyword", "betrokkenen", "marked"),
    [("oneOf", [VESTIGING], 1), ("anyOf", [VESTIGING], 0), ("oneOf", [{"kvkNummer": "68750110"}], 0)],
    ids=["one-of", "any-of", "no-vestiging"],
)
def test_kvk_vestiging_is_an_xfail_only_where_the_schema_has_one_of(
    fake_http, monkeypatch, keyword, betrokkenen, marked
):
    schema = {"$defs": {"betrokkene": {keyword: [{"required": ["kvkNummer"]}]}}}
    fake_http({"GET /v1/objecttypes/ot1/versions/2": (200, {"jsonSchema": schema})})
    url = "https://objecten.example.test/api/v2/objecttypes/ot1"
    monkeypatch.setattr(objecten_module, "TYPE_VERSIONS", {url: 2})
    markers = []
    request = SimpleNamespace(applymarker=markers.append)
    objecten_module.expect_kvk_vestiging_refused(request, api(), url, betrokkenen)  # pyright: ignore[reportArgumentType]
    assert len(markers) == marked


@pytest.mark.parametrize(
    ("callback", "kanaal", "subscribed", "missing"),
    [
        (f"https://portaal.example.test{OI_WEBHOOK}", "zaken", "true", False),
        (f"https://portaal.example.test{OI_WEBHOOK}", "zaken", "false", True),
        (f"https://portaal.example.test{OI_WEBHOOK}", "documenten", "true", True),
        ("https://omc.example.test/Events/Listen", "zaken", "true", True),
    ],
)
def test_oi_notifications_need_an_abonnement_and_a_subscription(  # parametrized
    env_factory, fake_runner, callback, kanaal, subscribed, missing
):
    names = [{"metadata": {"name": name}} for name in ("opennotificaties", "openinwoner")]
    fake_runner.answers["get deployments"] = (0, json.dumps({"items": names}))
    listed = json.dumps([{"callbackUrl": callback, "kanalen": [{"naam": kanaal}]}])
    fake_runner.answers["exec -i deploy/opennotificaties"] = (0, f"PTEST_VALUE={listed}\n")
    fake_runner.answers["exec -i deploy/openinwoner"] = (0, f'PTEST_VALUE={{"present": {subscribed}}}\n')
    assert (oi_notifications_missing(env_factory()) is not None) is missing


def test_subscribed_kanalen_of_the_callback_path():
    listed = [
        {
            "callbackUrl": "https://zac.example.test/rest/notificaties",
            "kanalen": [{"naam": "zaken"}, {"naam": "objecten"}],
        },
        {"callbackUrl": "http://zac.podiumd/rest/notificaties", "kanalen": [{"naam": "documenten"}]},
        {"callbackUrl": "https://omc.example.test/Events/Listen", "kanalen": [{"naam": "besluiten"}]},
    ]
    assert subscribed_kanalen(listed, "/rest/notificaties") == {"zaken", "objecten", "documenten"}


@pytest.mark.parametrize(
    ("abonnement", "expected"),
    [
        ({"sendCloudevents": True, "cloudeventFilters": [{"typeSubstring": "nl.overheid.berichten."}]}, True),
        ({"sendCloudevents": False, "cloudeventFilters": [{"typeSubstring": "nl.overheid.berichten."}]}, False),
        ({"sendCloudevents": True, "cloudeventFilters": [{"typeSubstring": "nl.overheid.taken."}]}, False),
        ({"kanalen": [{"naam": "zaken"}]}, False),
    ],
)
def test_cloudevents_are_sent_by_an_abonnement_whose_filter_is_in_the_type(abonnement, expected):
    listed = [{"callbackUrl": "https://omc.example.test/Events/Listen", **abonnement}]
    event = "nl.overheid.berichten.bericht-gepubliceerd"
    assert is_sent_cloudevents(listed, "/Events/Listen", event) is expected
    assert not is_sent_cloudevents(listed, "/rest/notificaties", event)


def test_abonnement_on_a_kanaal_can_take_cloudevents_and_filter_on_several_types(fake_http):
    sent = fake_http(created("abonnement"))
    registry = ResourceRegistry("run1")
    make_abonnement(api(), registry, "https://cb.test/", "zaken", {}, cloudevents=True)
    make_cloudevent_abonnement(api(), registry, "https://cb.test/", "a.", "b.")
    assert body(sent[0])["sendCloudevents"] is True
    assert body(sent[1])["cloudeventFilters"] == [{"typeSubstring": "a."}, {"typeSubstring": "b."}]


def test_handelingen_post_one_call_each_and_clean_up(fake_http):
    zaken, documenten, besluiten = "/v1/zaken/api/v1", "/v1/documenten/api/v1", "/v1/besluiten/api/v1"
    rol = {"url": "r1", "uuid": "r1", "zaak": ZAAK, "roltype": "rt"}
    answers: dict[str, _Answer] = {
        f"POST {zaken}/zaak_registreren": (201, {"zaak": {"url": ZAAK, "uuid": "z1"}}),
        f"POST {documenten}/document_registreren": (
            201,
            {"enkelvoudiginformatieobject": {"url": f"{API}/d1"}, "zaakinformatieobject": {"url": f"{API}/zio1"}},
        ),
        f"POST {besluiten}/besluit_verwerken": (201, {"besluit": {"url": f"{API}/b1"}}),
        f"{zaken}/rollen": results(rol),
        f"{besluiten}/besluitinformatieobjecten": results(),
        **{f"POST {zaken}/{handeling}/z1": (200, {"zaak": {}}) for handeling in openzaak.HANDELINGEN},
        **{f"DELETE /v1/{path}": (204, {}) for path in ("d1", "zio1", "b1", "zaken/api/v1/zaken/z1")},
    }
    sent = fake_http(answers)
    registry = ResourceRegistry("run1")
    parts = openzaak.ZaaktypeParts("zt", [{"url": "st1"}, {"url": "st9"}], {"initiator": "rt"}, "iot", {}, "bt", ["rs"])
    zaak = section(openzaak.registreer_zaak(api(), registry, parts, {"url": "d0"}), "zaak")
    openzaak.registreer_document(api(), registry, zaak, "iot")
    openzaak.verwerk_besluit(api(), registry, zaak, "bt", {"url": "d1"})
    assert list(openzaak.run_handelingen(api(), registry, zaak, parts)) == list(openzaak.HANDELINGEN)
    posted = {request.url.removeprefix(API): body(request) for request in sent if request.method == "POST"}
    registreren = posted["/zaken/api/v1/zaak_registreren"]
    assert "zaak" not in section(registreren, "status")
    assert registreren["zaakinformatieobjecten"] == [{"informatieobject": "d0", "titel": "run1-koppeling"}]
    assert posted["/zaken/api/v1/zaak_bijwerken/z1"]["rollen"] == [{"url": "r1", "uuid": "r1", "roltype": "rt"}]
    afsluiten = posted["/zaken/api/v1/zaak_afsluiten/z1"]
    assert (section(afsluiten, "status")["statustype"], afsluiten["resultaat"]) == ("st9", {"resultaattype": "rs"})
    assert section(posted["/besluiten/api/v1/besluit_verwerken"], "besluit")["zaak"] == ZAAK
    sent.clear()
    registry.cleanup()
    assert [request.url.removeprefix(API) for request in sent if request.method == "DELETE"] == [
        "/b1",
        "/zio1",
        "/d1",
        "/zaken/api/v1/zaken/z1",
    ]


def test_cloudevents_off_reads_open_zaaks_setting():
    asked = []

    def variable(component, name, value):
        asked.append((component, name))
        return value

    on = SimpleNamespace(variable=lambda component, name: variable(component, name, "True"))
    off = SimpleNamespace(variable=lambda component, name: variable(component, name, "False"))
    assert openzaak.cloudevents_off(on) is None  # pyright: ignore[reportArgumentType]
    assert "enableCloudEvents is off" in str(openzaak.cloudevents_off(off))  # pyright: ignore[reportArgumentType]
    assert set(asked) == {("openzaak", "ENABLE_CLOUD_EVENTS")}
