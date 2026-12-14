"""Unit tests for the mock server step and reading what it received."""

import io
import json

from importlib import util as importlib_util

from podiumd_tests import mock_server
from podiumd_tests.bootstrap.runner import Context
from podiumd_tests.credential_store import CredentialStore
from podiumd_tests.json_data import entries
from podiumd_tests.json_data import section
from podiumd_tests.mock_server import NAME
from podiumd_tests.mock_server import Callback
from podiumd_tests.mock_server import MockServer


def ctx_for(env):
    return Context(env, CredentialStore(env.kube))


def test_manifests_carry_the_mock_server_code_and_the_managed_by_label():
    docs = mock_server.manifests()
    assert [d["kind"] for d in docs] == ["ConfigMap", "Deployment", "Service"]
    assert docs[0]["data"] == {"server.py": (mock_server.INFRA / "server.py").read_text()}
    labels = [section(section(d, "metadata"), "labels") for d in docs]
    assert all(label["app.kubernetes.io/managed-by"] == "podiumd-tests" for label in labels)


def test_callback_reads_only_its_own_path(env_factory, fake_runner):
    lines = [{"path": "/run1/abc", "body": {"actie": "create"}}, {"path": "/run1/other", "body": {}}]
    fake_runner.answers[f"exec deploy/{NAME}"] = (0, "".join(f"{json.dumps(line)}\n" for line in lines))
    callback = Callback(env_factory(), "/run1/abc")
    assert callback.received() == [lines[0]]
    assert (
        callback.wait_for(lambda e: section(e, "body").get("actie") == "create", timeout=0, description="create")
        == lines[0]
    )


def test_callback_url_is_the_in_cluster_service(env_factory):
    callback = Callback.new(env_factory(), "run1")
    assert callback.url.startswith(f"http://{NAME}.podiumd/run1/")
    assert Callback.new(env_factory(), "run1").path != callback.path


def deployment_with(image, infra_hash=None):
    return {
        "metadata": {"annotations": {mock_server.INFRA_HASH: infra_hash or mock_server.infra_hash()}},
        "spec": {"template": {"spec": {"containers": [{"image": image}]}}},
        "status": {"readyReplicas": 1},
    }


def test_mock_server_is_present_only_with_current_infra_image_and_a_ready_replica(
    env_factory, profile_factory, fake_runner
):
    code = (mock_server.INFRA / "server.py").read_text()
    fake_runner.answers[f"get deployment {NAME}"] = (0, json.dumps(deployment_with("python:3.13-alpine")))
    fake_runner.answers[f"get configmap {NAME}"] = (0, json.dumps({"data": {"server.py": "old"}}))
    ctx = ctx_for(env_factory())
    assert not MockServer().is_present(ctx)
    fake_runner.answers[f"get configmap {NAME}"] = (0, json.dumps({"data": {"server.py": code}}))
    assert MockServer().is_present(ctx)
    acr = ctx_for(env_factory(profile_factory(settings={"mock_server_image": "acr.example/python:3.13-alpine"})))
    assert not MockServer().is_present(acr)
    fake_runner.answers[f"get deployment {NAME}"] = (0, json.dumps(deployment_with("python:3.13-alpine", "old")))
    assert not MockServer().is_present(ctx)


def test_mock_server_is_not_allowed_where_the_profile_turns_it_off(env_factory, profile_factory):
    off = profile_factory(settings={"mock_server": "false"})
    assert MockServer().not_allowed(ctx_for(env_factory(off))) == f"profile setting mock_server is false for {off.name}"
    assert MockServer().not_allowed(ctx_for(env_factory())) is None


def test_manifests_take_the_profiles_image():
    deployment = mock_server.manifests("acr.example/python:3.13-alpine")[1]
    containers = entries(section(section(section(deployment, "spec"), "template"), "spec").get("containers"))
    assert containers[0]["image"] == "acr.example/python:3.13-alpine"


def test_apply_sends_manifests_over_stdin_and_waits_for_the_rollout(env_factory, fake_runner):
    fake_runner.answers["apply -f -"] = (0, "")
    fake_runner.answers["rollout"] = (0, "")
    MockServer().apply(ctx_for(env_factory()))
    kinds = [json.loads(s)["kind"] for s in fake_runner.stdins if s]
    assert kinds == ["ConfigMap", "Deployment", "Service"]
    assert any("status" in call and f"deployment/{NAME}" in call for call in fake_runner.calls)


def test_remove_deletes_service_first(env_factory, fake_runner):
    fake_runner.answers["delete"] = (0, "")
    assert MockServer().remove(ctx_for(env_factory())) == ()
    deleted = [call[call.index("delete") + 1] for call in fake_runner.calls]
    assert deleted == ["service", "deployment", "configmap"]


def test_callback_skips_a_line_cut_short(env_factory, fake_runner):
    good = {"path": "/run1/abc", "body": {}}
    cut_short = '{"path": "/run1/abc", "bo'
    fake_runner.answers[f"exec deploy/{NAME}"] = (0, "\n".join([json.dumps(good), cut_short]))
    assert Callback(env_factory(), "/run1/abc").received() == [good]


def mock_server_handler(path):
    """A mock server Handler for a path, without a socket: enough for its status logic."""
    spec = importlib_util.spec_from_file_location("server", mock_server.INFRA / "server.py")
    assert spec
    assert spec.loader
    module = importlib_util.module_from_spec(spec)
    spec.loader.exec_module(module)
    handler = module.Handler.__new__(module.Handler)
    handler.path = path
    return handler


def test_fail_first_path_fails_the_first_notification_only():
    handler = mock_server_handler("/ptest-x/fail-first/abc")
    check = {"authorization": "Bearer t", "body": {"kanaal": "test"}}
    notification = {"authorization": "Bearer t", "body": {"kanaal": "zaken"}}
    assert [handler.answer_status(e) for e in (check, notification, notification)] == [204, 500, 204]


def test_refuse_path_refuses_every_notification_but_not_the_check():
    handler = mock_server_handler("/ptest-x/refuse/abc")
    check = {"authorization": "Bearer t", "body": {"kanaal": "test"}}
    notification = {"authorization": "Bearer t", "body": {"kanaal": "zaken"}}
    assert [handler.answer_status(e) for e in (check, notification, notification)] == [204, 403, 403]


def test_callback_counts_notifications_of_a_kind_per_hoofd_object(env_factory, fake_runner):
    zaak = {"kanaal": "zaken", "resource": "zaak", "actie": "create", "hoofdObject": "z1"}
    lines = [
        {"path": "/run1/abc", "body": zaak},
        {"path": "/run1/abc", "body": zaak},
        {"path": "/run1/abc", "body": {**zaak, "actie": "update"}},
        {"path": "/run1/other", "body": zaak},
    ]
    fake_runner.answers[f"exec deploy/{NAME}"] = (0, "".join(f"{json.dumps(line)}\n" for line in lines))
    callback = Callback(env_factory(), "/run1/abc")
    notified = callback.notified("zaken", "zaak", "create")
    assert notified == {"z1": 2}
    assert notified["z2"] == 0
    assert callback.missing(["z1", "z2"]) == ["z2"]


def test_mock_server_refuses_without_authorization_and_answers_notify():
    assert mock_server_handler("/ptest-x/abc").answer_status({"authorization": None, "body": None}) == 403
    notify = mock_server_handler("/ptest-x/notify/v2/notifications/email")
    assert notify.answer_status({"authorization": "ApiKey-v1 k", "body": {}}) == 201
    preview = mock_server_handler("/v2/template/00000000-0000-1000-8000-000000000000/preview")
    assert preview.answer_status({"authorization": "Bearer t", "body": {}}) == 200


def test_notify_notification_is_recorded_with_an_id_and_answers_a_get():
    handler = mock_server_handler("/notify/v2/notifications/sms")
    sent = []
    handler.send_json = lambda status, body: sent.append((status, body))
    handler.notify_created("00000000-0000-0000-0000-000000000000", {"template_id": "t", "phone_number": "0612345678"})
    status, body = sent[0]
    assert status == 201
    assert body["content"]["subject"] == "ptest sms t"
    handler.path = f"/v2/notifications/{body['id']}"
    handler.do_GET()
    assert sent[1][0] == 200
    assert sent[1][1]["phone_number"] == "0612345678"
    assert sent[1][1]["status"] == "delivered"


def test_fail_first_callback_path(env_factory):
    assert "/fail-first/" in Callback.new(env_factory(), "ptest-x", answer="fail-first").path


def test_in_cluster_statuses_runs_in_the_mock_server_pod(env_factory, fake_runner):
    fake_runner.answers[f"exec deploy/{NAME}"] = (0, json.dumps({"http://a:80/": 200, "http://b:80/": "TimeoutError"}))
    found = mock_server.in_cluster_statuses(env_factory(), ["http://a:80/", "http://b:80/"])
    assert found == {"http://a:80/": 200, "http://b:80/": "TimeoutError"}
    assert '"http://a:80/"' in fake_runner.calls[-1][-1]


def test_hosted_checkout_of_a_merchant_that_is_down_gets_503(tmp_path):
    handler = mock_server_handler("/v2/ptest-m/hostedcheckouts")
    handler.do_POST.__globals__["CHECKOUTS"] = tmp_path
    (tmp_path / "ptest-m.down").touch()
    handler.headers = {"Content-Length": "2"}
    handler.rfile = io.BytesIO(b"{}")
    sent = []
    handler.send_json = lambda status, body: sent.append((status, body))
    handler.do_POST()
    assert [status for status, _ in sent] == [503]


def test_cloudevent_matches_type_and_subject():
    match = mock_server.cloudevent("nl.overheid.taken.externetaak-verwerkt", "t-1")
    entry = {"body": {"type": "nl.overheid.taken.externetaak-verwerkt", "subject": "t-1"}}
    other = {"body": {"type": "nl.overheid.taken.externetaak-verwerkt", "subject": "t-2"}}
    assert [match(entry), match(other), match({})] == [True, False, False]
