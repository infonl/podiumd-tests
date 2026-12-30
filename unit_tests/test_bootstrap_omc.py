"""Unit tests for OMC's abonnementen on kanaal zaken and Open VTB's bericht CloudEvents."""

import base64
import json
import time

import pytest
import requests

from podiumd_tests.bootstrap.omc import OMC_BERICHT_OBJECTTYPE
from podiumd_tests.bootstrap.omc import OMC_TAAK_OBJECTTYPE
from podiumd_tests.bootstrap.omc import STORE_KEY
from podiumd_tests.bootstrap.omc import VALIDITY
from podiumd_tests.bootstrap.omc import OmcAbonnement
from podiumd_tests.bootstrap.omc import is_reading_openvtb
from podiumd_tests.bootstrap.omc import notify_mock_missing
from podiumd_tests.bootstrap.omc import omc_actor_missing
from podiumd_tests.bootstrap.runner import Context
from podiumd_tests.clients.api import ApiClient
from podiumd_tests.credential_store import CredentialStore
from podiumd_tests.credentials import env_var_name

ON = "https://on.example.test"
ABONNEMENT = f"{ON}/api/v1/abonnement/a1"


def b64url_json(part):
    return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))


@pytest.fixture
def ctx(env_factory, profile_factory, fake_runner):
    def build(record=None, openvtb="https://openvtb.invalid"):
        fake_runner.answers["printenv ZGW_ENDPOINT_OPENVTB"] = (0, f"{openvtb}\n")
        data = {STORE_KEY: base64.b64encode(json.dumps(record).encode()).decode()} if record else {}
        fake_runner.answers["get secret podiumd-tests-credentials"] = (0, json.dumps({"kind": "Secret", "data": data}))
        fake_runner.answers["get deployments"] = (0, json.dumps({"items": [{"metadata": {"name": "omc"}}]}))
        for var in ("ISSUER", "AUDIENCE", "USERID", "USERNAME"):
            fake_runner.answers[f"printenv OMC_AUTH_JWT_{var}"] = (0, f"{var.lower()}\n")
        environ = {env_var_name("ptest_bootstrap_nrc_secret"): "nrc", env_var_name("omc_jwt_secret"): "omc"}
        env = env_factory(profile_factory(urls={"opennotificaties": ON, "omc": "https://omc.example.test"}), environ)
        return Context(env, CredentialStore(env.kube))

    return build


@pytest.mark.parametrize(
    ("record", "status", "present"),
    [
        (None, 200, False),
        ({"url": ABONNEMENT, "expires": time.time() + 60}, 200, False),
        ({"url": ABONNEMENT, "expires": time.time() + VALIDITY, "issuer_audience": "issuer audience"}, 200, True),
        ({"url": ABONNEMENT, "expires": time.time() + VALIDITY, "issuer_audience": "OMC audience"}, 200, False),
        ({"url": ABONNEMENT, "expires": time.time() + VALIDITY, "issuer_audience": "issuer audience"}, 404, False),
    ],
    ids=["unrecorded", "about-to-expire", "valid", "other-issuer", "deleted"],
)
def test_is_present(ctx, fake_http, record, status, present):
    fake_http({"GET /api/v1/abonnement/a1": (status, {})})
    assert OmcAbonnement().is_present(ctx(record)) is present


def test_apply_replaces_the_recorded_abonnement_with_a_fresh_token(ctx, fake_http):
    sent = fake_http(
        {
            "DELETE /api/v1/abonnement/old": (204, None),
            "POST /api/v1/abonnement": (201, {"url": ABONNEMENT}),
        }
    )
    stored = OmcAbonnement().apply(ctx({"url": f"{ON}/api/v1/abonnement/old", "expires": 0}))
    assert [s.method for s in sent] == ["DELETE", "POST"]
    body = json.loads(sent[1].body)
    assert body["callbackUrl"] == "https://omc.example.test/Events/Listen"
    claims = b64url_json(body["auth"].removeprefix("Bearer ").split(".")[1])
    assert (claims["iss"], claims["aud"], claims["exp"] - claims["iat"]) == ("issuer", "audience", VALIDITY)
    assert json.loads(stored[STORE_KEY])["url"] == ABONNEMENT
    assert json.loads(stored[STORE_KEY])["issuer_audience"] == "issuer audience"


OPENVTB = "https://openvtb.example.test/berichten/api/v1"
BERICHTEN = f"{ON}/api/v1/abonnement/b1"


@pytest.mark.parametrize(("endpoint", "reads"), [(OPENVTB, True), ("https://openvtb.invalid", False), ("", False)])
def test_omc_reads_open_vtb_unless_its_endpoint_is_the_placeholder(ctx, endpoint, reads):
    assert is_reading_openvtb(ctx(openvtb=endpoint).env) is reads


OWNERS = {
    "url": f"{ON}/api/v1/abonnement/owner",
    "callbackUrl": "https://omc.example.test/Events/Listen",
    "sendCloudevents": True,
    "cloudeventFilters": [{"typeSubstring": "nl.overheid.berichten."}],
}


@pytest.fixture
def listed(monkeypatch):
    """Open Notificaties' abonnementen as the bootstrap step reads them; none unless a test adds one."""
    found = []
    monkeypatch.setattr("podiumd_tests.bootstrap.omc.abonnementen", lambda _env: found)
    return found


@pytest.mark.usefixtures("listed")
def test_apply_adds_the_bericht_cloudevent_abonnement_where_omc_reads_open_vtb(ctx, fake_http):
    sent = fake_http({"POST /api/v1/abonnement": (201, {"url": ABONNEMENT})})
    stored = OmcAbonnement().apply(ctx(openvtb=OPENVTB))
    bodies = [json.loads(s.body) for s in sent]
    assert [body.get("sendCloudevents", False) for body in bodies] == [False, True]
    assert bodies[1]["cloudeventFilters"] == [{"typeSubstring": "nl.overheid.berichten."}]
    assert bodies[1]["auth"] == bodies[0]["auth"]
    assert json.loads(stored[STORE_KEY])["berichten_url"] == ABONNEMENT


def test_a_record_without_the_bericht_abonnement_is_missing_where_omc_reads_open_vtb(ctx, fake_http, listed):
    fake_http({"GET /api/v1/abonnement/a1": (200, {}), "GET /api/v1/abonnement/b1": (200, {})})
    record = {"url": ABONNEMENT, "expires": time.time() + VALIDITY, "issuer_audience": "issuer audience"}
    assert not OmcAbonnement().is_present(ctx(record, openvtb=OPENVTB))
    listed.append({**OWNERS, "url": BERICHTEN})
    assert OmcAbonnement().is_present(ctx({**record, "berichten_url": BERICHTEN}, openvtb=OPENVTB))


def test_the_environment_owners_bericht_abonnement_replaces_the_suites(ctx, fake_http, listed):
    listed.append(OWNERS)
    sent = fake_http({"POST /api/v1/abonnement": (201, {"url": ABONNEMENT}), "GET /api/v1/abonnement/a1": (200, {})})
    stored = json.loads(OmcAbonnement().apply(ctx(openvtb=OPENVTB))[STORE_KEY])
    assert [json.loads(s.body).get("sendCloudevents", False) for s in sent] == [False]
    assert "berichten_url" not in stored
    assert OmcAbonnement().is_present(ctx(stored, openvtb=OPENVTB))


def test_remove_deletes_both_abonnementen(ctx, fake_http):
    sent = fake_http({"DELETE /api/v1/abonnement": (204, None)})
    OmcAbonnement().remove(ctx({"url": ABONNEMENT, "berichten_url": BERICHTEN, "expires": 0}))
    assert [s.url for s in sent] == [ABONNEMENT, BERICHTEN]


def test_remove_without_record_only_drops_the_key(ctx, fake_http):
    sent = fake_http()
    assert OmcAbonnement().remove(ctx()) == (STORE_KEY,)
    assert sent == []


@pytest.mark.parametrize(
    ("base", "missing"),
    [
        ("http://ptest-bootstrap-mock-server.podiumd/notify", False),
        ("https://api.notifynl.nl", True),
    ],
)
def test_notify_mock_missing(ctx, fake_runner, base, missing):
    context = ctx()
    fake_runner.answers["printenv NOTIFY_API_BASEURL"] = (0, f"{base}\n")
    reason = notify_mock_missing(context.env) or ""
    assert ("https://api.notifynl.nl" in reason) is missing


@pytest.mark.parametrize(("status", "missing"), [(200, False), (404, True)])
def test_omc_actor_missing(ctx, fake_runner, fake_http, status, missing):
    context = ctx()
    fake_runner.answers["printenv OMC_ACTOR_ID"] = (0, "a1\n")
    fake_http({"GET /klantinteracties/api/v1/actoren/a1": (status, {})})
    openklant = ApiClient(requests.Session(), "https://ok.example.test/klantinteracties/api/v1", {})
    reason = omc_actor_missing(context.env, openklant) or ""
    assert ("a1" in reason) is missing


@pytest.mark.parametrize(
    ("step", "mode"),
    [(OMC_TAAK_OBJECTTYPE, "read_only"), (OMC_BERICHT_OBJECTTYPE, "read_and_write")],
    ids=["taak", "bericht"],
)
def test_omcs_objecttypes_grant_omcs_objecten_token(ctx, fake_runner, step, mode):
    context = ctx()
    fake_runner.answers["printenv ZGW_AUTH_KEY_OBJECTEN"] = (0, "omc-key\n")
    assert step.context_params
    assert step.context_params(context) == {"grants": {"omc-key": mode}}
