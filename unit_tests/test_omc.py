"""Unit tests for OMC's chain helpers."""

import base64
import gzip
import json

from datetime import UTC
from datetime import datetime

import pytest
import requests

from podiumd_tests import omc
from podiumd_tests.clients.api import ApiClient
from podiumd_tests.mock_server import NAME
from podiumd_tests.mock_server import NOTIFY_EMAIL
from podiumd_tests.mock_server import NOTIFY_LETTER
from podiumd_tests.mock_server import NOTIFY_MESSAGEBOX
from podiumd_tests.omc import EMAIL
from podiumd_tests.omc import make_inwoner_zaak
from podiumd_tests.omc import notify_request
from podiumd_tests.omc import portal_outcome
from podiumd_tests.seed import opennotificaties as seed_opennotificaties
from podiumd_tests.seed.openklant import onderwerpobjecten_about
from podiumd_tests.seed.openklant import random_phone_number
from podiumd_tests.seed.openzaak import ZaaktypeParts
from podiumd_tests.seed.registry import ResourceRegistry


def test_notify_request_matches_the_address_and_the_template_of_the_setting(env_factory, fake_runner):
    wanted = {"path": NOTIFY_EMAIL, "body": {"email_address": "a@example.invalid", "template_id": "t-update"}}
    lines = [{"path": NOTIFY_EMAIL, "body": {"email_address": "a@example.invalid", "template_id": "t-create"}}, wanted]
    fake_runner.answers["printenv NOTIFY_TEMPLATEID_EMAIL_ZAAKUPDATE"] = (0, "t-update\n")
    fake_runner.answers["get deployments"] = (0, json.dumps({"items": [{"metadata": {"name": "omc"}}]}))
    fake_runner.answers[f"exec deploy/{NAME}"] = (0, "".join(f"{json.dumps(line)}\n" for line in lines))
    found = notify_request(env_factory(), EMAIL, "a@example.invalid", "NOTIFY_TEMPLATEID_EMAIL_ZAAKUPDATE")
    assert found == wanted


def test_notify_bodies_are_all_requests_with_the_template_of_the_setting(env_factory, fake_runner):
    lines = [
        {"path": NOTIFY_EMAIL, "body": {"email_address": "a@example.invalid", "template_id": "t-taak"}},
        {"path": NOTIFY_EMAIL, "body": {"email_address": "b@example.invalid", "template_id": "t-create"}},
        {"path": NOTIFY_EMAIL, "body": {"email_address": "a@example.invalid", "template_id": "t-taak"}},
    ]
    fake_runner.answers["printenv NOTIFY_TEMPLATEID_EMAIL_TASKASSIGNED"] = (0, "t-taak\n")
    fake_runner.answers["get deployments"] = (0, json.dumps({"items": [{"metadata": {"name": "omc"}}]}))
    fake_runner.answers[f"exec deploy/{NAME}"] = (0, "".join(f"{json.dumps(line)}\n" for line in lines))
    found = omc.notify_bodies(env_factory(), EMAIL, "NOTIFY_TEMPLATEID_EMAIL_TASKASSIGNED")
    assert found == [lines[0]["body"], lines[2]["body"]]


def test_make_inwoner_zaak_gives_the_partij_and_the_initiator_one_bsn(monkeypatch):
    calls = []

    def recorder(name):
        return lambda *args, **kwargs: calls.append((name, args, kwargs)) or {}

    for name in ("make_partij", "make_partij_identificator", "make_digitaal_adres", "make_zaak", "make_rol"):
        monkeypatch.setattr(omc, name, recorder(name))
    monkeypatch.setattr(omc, "partijen_of", lambda *_: [])
    parts = ZaaktypeParts("zt", [], {"initiator": "rt"}, "iot", {}, "", [])
    client = ApiClient(requests.Session(), "https://api.example.test", {})
    _, bsn = make_inwoner_zaak(client, client, ResourceRegistry("ptest-x"), parts, "a@example.invalid")
    called = {name: (args, kwargs) for name, args, kwargs in calls}
    assert called["make_partij_identificator"][0][3:] == ("bsn", bsn)
    assert called["make_digitaal_adres"][0][3] == "a@example.invalid"
    assert called["make_rol"][1] == {"inpBsn": bsn}


def omc_env(env_factory, fake_runner, setting, value):
    fake_runner.answers["get deployments"] = (0, json.dumps({"items": [{"metadata": {"name": "omc"}}]}))
    fake_runner.answers[f"printenv {setting}"] = (0, f"{value}\n")
    return env_factory()


@pytest.mark.parametrize(
    ("value", "allowed"),
    [("a, ptest-zt ,b", True), ("*", True), ("niet-bestaande-id", False), ("", False)],
)
def test_is_listed_reads_a_comma_separated_setting_with_a_wildcard(env_factory, fake_runner, value, allowed):
    assert omc.is_listed(omc_env(env_factory, fake_runner, "IDS", value), "IDS", "ptest-zt") is allowed


def test_setting_skip_names_the_setting_and_its_value(env_factory, fake_runner):
    env = omc_env(env_factory, fake_runner, "IDS", "niet-bestaande-id")
    assert omc.setting_skip(env, "IDS", "ptest-zt", listed=False) is None
    assert omc.setting_skip(env, "IDS", "ptest-zt", listed=True) == (
        "OMC's IDS is 'niet-bestaande-id', which lacks ptest-zt"
    )


@pytest.mark.parametrize(
    ("value", "on"), [("true", True), (" True\n", True), ("1", True), ("false", False), ("", False)]
)
def test_is_switched_on_reads_a_boolean_setting(env_factory, fake_runner, value, on):
    assert omc.is_switched_on(omc_env(env_factory, fake_runner, "FLAG", value), "FLAG") is on


def test_expect_outcome_wants_the_status_and_the_reason(response_factory):
    answer = response_factory(status=206, json_body={"statusCode": 206, "statusDescription": "Dropped: why"})
    omc.expect_outcome(answer, 206, "Dropped")
    with pytest.raises(AssertionError, match="without 'other'"):
        omc.expect_outcome(answer, 206, "other")


def test_listen_posts_with_omcs_token(fake_http, env_factory, profile_factory, monkeypatch):
    monkeypatch.setattr(omc, "omc_token", lambda _env, issued: f"t{int(issued)}")
    sent = fake_http({"POST /Events/Listen": (202, {})})
    env = env_factory(profile=profile_factory(urls={"omc": "https://omc.example.test"}))
    omc.listen(requests.Session(), env, {"a": 1}, issued=5)
    assert (sent[0].url, sent[0].headers["Authorization"]) == ("https://omc.example.test/Events/Listen", "Bearer t5")


def test_listen_answers_reads_open_notificaties_log_of_deliveries_to_omc(page_env):
    env = page_env(seed_opennotificaties)
    env.snippet_result = [412, 202]
    assert omc.listen_answers(env, "https://oz.example.test/statussen/1") == [412, 202]
    params = {
        "callback_suffix": "/Events/Listen",
        "resource_url": "https://oz.example.test/statussen/1",
        "kanaal": "",
        "last": 0,
    }
    assert env.snippets == [("opennotificaties", "opennotificaties_deliveries", params)]


def test_zaak_notificatie_is_about_the_zaak_with_its_kenmerken():
    zaak = {"url": "z", "zaaktype": "zt", "bronorganisatie": "1", "vertrouwelijkheidaanduiding": "openbaar", "x": 2}
    found = omc.zaak_notificatie(zaak, "status", "s")
    assert (found["kanaal"], found["hoofdObject"], found["resourceUrl"]) == ("zaken", "z", "s")
    assert found["kenmerken"] == {"zaaktype": "zt", "bronorganisatie": "1", "vertrouwelijkheidaanduiding": "openbaar"}


def test_besluit_notificatie_is_about_the_besluit_and_its_document_link():
    besluit = {"url": "b", "besluittype": "bt", "verantwoordelijkeOrganisatie": "1"}
    found = omc.besluit_notificatie(besluit, {"url": "l"})
    assert (found["kanaal"], found["hoofdObject"], found["resourceUrl"]) == ("besluiten", "b", "l")
    assert found["kenmerken"] == {"besluittype": "bt", "verantwoordelijkeOrganisatie": "1"}


def test_bericht_event_is_a_cloudevent_about_the_bericht():
    event = omc.bericht_event("bericht-gepubliceerd", "b1")
    assert (event["type"], event["subject"]) == ("nl.overheid.berichten.bericht-gepubliceerd", "b1")


API = "https://api.example.test"
PARTIJ = f"{API}/partijen/p1"
IDENTIFICATOREN = {"results": [{"identificeerdePartij": {"url": PARTIJ}}], "next": None}


def test_make_inwoner_gives_an_existing_partij_the_addresses_and_restores_its_voorkeur(fake_http):
    sent = fake_http(
        {
            "GET /partij-identificatoren": (200, IDENTIFICATOREN),
            "GET /partijen/p1": (200, {"url": PARTIJ, "uuid": "p1", "voorkeursDigitaalAdres": {"uuid": "oud"}}),
            "POST /digitaleadressen": (201, {"url": f"{API}/digitaleadressen/d1", "uuid": "d1"}),
            "GET /digitaleadressen": (200, {"results": [{"adres": "a@example.invalid", "uuid": "d1"}], "next": None}),
            "PATCH /partijen/p1": (200, {}),
            "DELETE /digitaleadressen/d1": (204, None),
        }
    )
    client = ApiClient(requests.Session(), API, {})
    registry = ResourceRegistry("ptest-x")
    assert omc.make_inwoner(client, registry, "a@example.invalid", "+31612345678", bsn="999990019") == "999990019"
    assert [s.method for s in sent].count("POST") == 2
    patches = [json.loads(s.body) for s in sent if s.method == "PATCH"]
    assert patches == [{"voorkeursDigitaalAdres": {"uuid": "d1"}}]
    registry.cleanup()
    patches = [json.loads(s.body) for s in sent if s.method == "PATCH"]
    assert patches[-1] == {"voorkeursDigitaalAdres": {"uuid": "oud"}}


def test_random_phone_number_is_a_dutch_mobile_number_in_international_form():
    number = random_phone_number()
    assert number.startswith("+316")
    assert number[4] not in "079"
    assert len(number) == 12
    assert number[1:].isdigit()


def test_a_berichtenbox_request_is_matched_by_the_recipient_alone(env_factory, fake_runner):
    wanted = {"path": NOTIFY_MESSAGEBOX, "body": {"recipient": "999990019", "message": "m"}}
    lines = [{"path": NOTIFY_MESSAGEBOX, "body": {"recipient": "999990020"}}, wanted]
    fake_runner.answers[f"exec deploy/{NAME}"] = (0, "".join(f"{json.dumps(line)}\n" for line in lines))
    assert notify_request(env_factory(), omc.MESSAGEBOX, "999990019") == wanted


def test_confirm_delivery_posts_notifys_receipt_with_omcs_token(fake_http, env_factory, profile_factory, monkeypatch):
    monkeypatch.setattr(omc, "omc_token", lambda _env, _issued: "t")
    sent = fake_http({"POST /Notify/Confirm": (200, {})})
    env = env_factory(profile=profile_factory(urls={"omc": "https://omc.example.test"}))
    record = {"id": "n1", "body": {"reference": "r", "recipient": "999990019"}}
    omc.confirm_delivery(requests.Session(), env, record, "999990019", "messagebox")
    receipt = json.loads(sent[0].body)
    assert (sent[0].url, sent[0].headers["Authorization"]) == ("https://omc.example.test/Notify/Confirm", "Bearer t")
    assert {key: receipt[key] for key in ("id", "reference", "to", "status", "notification_type")} == {
        "id": "n1",
        "reference": "r",
        "to": "999990019",
        "status": "delivered",
        "notification_type": "messagebox",
    }


def test_onderwerpobjecten_about_keep_only_the_object_and_cleanup_deletes_them(fake_http, monkeypatch):
    about = {"klantcontact": {"url": f"{API}/klantcontacten/k1"}, "onderwerpobjectidentificator": {"objectId": "b1"}}
    other = {"klantcontact": {"url": f"{API}/klantcontacten/k2"}, "onderwerpobjectidentificator": {"objectId": "b2"}}
    fake_http({"GET /onderwerpobjecten": (200, {"results": [about, other], "next": None})})
    deleted: list[str] = []
    monkeypatch.setattr(omc, "delete_klantcontact_tree", lambda _client, url: deleted.append(url))
    client = ApiClient(requests.Session(), API, {})
    assert onderwerpobjecten_about(client, "b1") == [about]
    registry = ResourceRegistry("ptest-x")
    omc.clean_up_klantcontacten(client, registry, "b1")
    registry.cleanup()
    assert deleted == [f"{API}/klantcontacten/k1"]


def test_portal_outcome_waits_until_open_inwoner_handled_the_notification(monkeypatch, env_factory):
    records = iter([None, {"status": "pending"}, {"status": "success"}])
    monkeypatch.setattr(omc, "notification_outcome", lambda _env, _url: next(records))
    monkeypatch.setattr(omc, "wait_until", lambda check, **_: next(filter(None, (check() for _ in range(3)))))
    assert portal_outcome(env_factory(), "https://oz/statussen/1") == {"status": "success"}


def omc_reference(text):
    return base64.b64encode(gzip.compress(text.encode())).decode()


def mock_lines(fake_runner, *lines):
    fake_runner.answers[f"exec deploy/{NAME}"] = (0, "".join(f"{json.dumps(line)}\n" for line in lines))


def test_is_about_reads_omcs_gzipped_reference():
    body = {"reference": omc_reference('{"MessageId":"b1","Mobb":true}')}
    assert omc.is_about(body, "b1")
    assert not omc.is_about(body, "b2")
    assert not omc.is_about({"reference": "not base64 gzip"}, "b1")


def test_notify_request_about_waits_for_the_reference_naming_the_object(env_factory, fake_runner):
    wanted = {"path": NOTIFY_LETTER, "body": {"reference": omc_reference("b1"), "content": "x"}}
    mock_lines(fake_runner, {"path": NOTIFY_LETTER, "body": {"reference": omc_reference("b2")}}, wanted)
    assert omc.notify_request_about(env_factory(), omc.LETTER, "b1") == wanted


def test_notify_requests_about_lists_those_naming_the_object(env_factory, fake_runner):
    wanted = {"path": NOTIFY_LETTER, "body": {"reference": omc_reference("b1")}}
    mock_lines(fake_runner, {"path": NOTIFY_LETTER, "body": {"reference": omc_reference("b2")}}, wanted)
    assert omc.notify_requests_about(env_factory(), omc.LETTER, "b1") == [wanted]
    assert omc.notify_requests_about(env_factory(), omc.LETTER, "b3") == []


def test_notify_bodies_without_template_are_the_berichtenbox_requests(env_factory, fake_runner):
    berichtenbox = {"path": NOTIFY_MESSAGEBOX, "body": {"recipient": "999990019", "template_id": None}}
    mock_lines(fake_runner, berichtenbox, {"path": NOTIFY_MESSAGEBOX, "body": {"template_id": "t"}})
    assert omc.notify_bodies(env_factory(), omc.MESSAGEBOX) == [berichtenbox["body"]]


def test_confirm_delivery_reports_the_given_status(fake_http, env_factory, profile_factory, monkeypatch):
    monkeypatch.setattr(omc, "omc_token", lambda _env, _issued: "t")
    sent = fake_http({"POST /Notify/Confirm": (200, {})})
    env = env_factory(profile=profile_factory(urls={"omc": "https://omc.example.test"}))
    record = {"id": "n1", "body": {"reference": "r"}}
    omc.confirm_delivery(requests.Session(), env, record, "", "letter", status=omc.PERMANENT_FAILURE)
    assert json.loads(sent[0].body)["status"] == "permanent-failure"


def omc_klantcontact(name, onderwerp, plaatsgevonden, gelukt):
    return {
        "url": f"{API}/klantcontacten/{name}",
        "onderwerp": onderwerp,
        "kanaal": "Mobb",
        "indicatieContactGelukt": gelukt,
        "verdereActieOndernomen": not gelukt,
        "inhoud": "tekst",
        "plaatsgevondenOp": plaatsgevonden,
        "hadBetrokkenActoren": [{"uuid": "a1"}],
        "_expand": {"hadBetrokkenen": [{"wasPartij": {"uuid": "p1"}}]},
    }


def test_omc_klantcontacten_read_label_outcome_partij_and_actor_oldest_first(fake_http, monkeypatch):
    about = [
        {"klantcontact": {"url": f"{API}/klantcontacten/{name}"}, "onderwerpobjectidentificator": {"objectId": "b1"}}
        for name in ("k2", "k1")
    ]
    failed = omc_klantcontact("k1", "[MOBB] Mislukt", "2026-12-03T10:00:00Z", gelukt=False)
    mailed = omc_klantcontact("k2", "[MOBB-fallback: Email] Mail", "2026-12-03T10:01:00Z", gelukt=True)
    fake_http(
        {
            "GET /onderwerpobjecten": (200, {"results": about, "next": None}),
            "GET /klantcontacten/k1": (200, failed),
            "GET /klantcontacten/k2": (200, mailed),
        }
    )
    monkeypatch.setattr(omc, "wait_until", lambda probe, **_: probe())
    found = omc.omc_klantcontacten(ApiClient(requests.Session(), API, {}), "b1", 2)
    assert [(item.label, item.gelukt, item.verdere_actie) for item in found] == [
        ("MOBB", False, True),
        ("MOBB-fallback: Email", True, False),
    ]
    assert {(item.kanaal, item.inhoud, item.partijen, item.actoren) for item in found} == {
        ("Mobb", "tekst", ("p1",), ("a1",))
    }


def berichtenbox_chain(monkeypatch, env_factory):
    calls = {}

    def recorder(name, result):
        def record(*args, **kwargs):
            calls[name] = (args, kwargs)
            return result

        return record

    monkeypatch.setattr(omc, "make_inwoner", lambda *_: "999990019")
    monkeypatch.setattr(omc, "own_address", lambda _registry: "a@example.invalid")
    monkeypatch.setattr(omc, "random_bsn", lambda: "999990020")
    monkeypatch.setattr(
        omc, "make_document", recorder("make_document", {"url": f"{API}/d/doc1", "bronorganisatie": "1"})
    )
    monkeypatch.setattr(omc, "make_bericht", recorder("make_bericht", {"uuid": "b1"}))
    monkeypatch.setattr(omc, "publish_bericht", recorder("publish_bericht", None))
    client = ApiClient(requests.Session(), API, {})
    parts = ZaaktypeParts("zt", [], {}, "iot", {}, "", [])
    chain = omc.BerichtenboxChain(env_factory(), client, client, client, ResourceRegistry("ptest-x"), parts)
    return chain, calls


def test_publish_berichtenbox_bericht_attaches_the_brief_and_publishes(monkeypatch, env_factory):
    chain, calls = berichtenbox_chain(monkeypatch, env_factory)
    published = omc.publish_berichtenbox_bericht(chain)
    assert (published.uuid, published.bsn, published.adres) == ("b1", "999990019", "a@example.invalid")
    args, kwargs = calls["make_bericht"]
    assert args[3] == "urn:nld:brp:bsn:999990019"
    assert kwargs["bijlagen"] == [{"informatieObject": "urn:nld:oin:1:uuid:doc1", "omschrijving": "brief-1.pdf"}]
    assert "publicatiedatum" not in kwargs
    assert calls["publish_bericht"][0][1] == "b1"


def test_publish_berichtenbox_bericht_names_each_brief(monkeypatch, env_factory):
    chain, calls = berichtenbox_chain(monkeypatch, env_factory)
    omc.publish_berichtenbox_bericht(chain, brieven=3)
    _, kwargs = calls["make_bericht"]
    assert [bijlage["omschrijving"] for bijlage in kwargs["bijlagen"]] == ["brief-1.pdf", "brief-2.pdf", "brief-3.pdf"]


def test_publish_berichtenbox_bericht_gemeentelijk_without_bijlagen(monkeypatch, env_factory):
    chain, calls = berichtenbox_chain(monkeypatch, env_factory)
    omc.publish_berichtenbox_bericht(chain, brieven=0, berichtenbox=False)
    _, kwargs = calls["make_bericht"]
    assert (kwargs["berichtenbox"], kwargs["bijlagen"]) == (False, [])
    assert "make_document" not in calls


def test_publish_berichtenbox_bericht_without_partij_brief_or_publishing(monkeypatch, env_factory):
    chain, calls = berichtenbox_chain(monkeypatch, env_factory)
    published = omc.publish_berichtenbox_bericht(chain, partij=False, brief=False, via_openvtb=False)
    assert (published.bsn, published.adres) == ("999990020", "")
    _, kwargs = calls["make_bericht"]
    assert kwargs["bijlagen"][0]["informatieObject"].startswith(f"urn:nld:oin:{omc.NO_ORGANISATIE}:uuid:")
    assert kwargs["publicatiedatum"] > datetime.now(tz=UTC).isoformat()
    assert "make_document" not in calls
    assert "publish_bericht" not in calls


@pytest.mark.parametrize("found", [[], [PARTIJ, f"{API}/partijen/p2"]])
def test_only_partij_fails_without_exactly_one(monkeypatch, found):
    monkeypatch.setattr(omc, "partijen_of", lambda *_: found)
    with pytest.raises(AssertionError, match=f"{len(found)} partijen"):
        omc.only_partij(ApiClient(requests.Session(), API, {}), "999990019")


def test_only_partij_returns_the_uuid(monkeypatch):
    monkeypatch.setattr(omc, "partijen_of", lambda *_: [PARTIJ])
    assert omc.only_partij(ApiClient(requests.Session(), API, {}), "999990019") == "p1"
