"""Unit tests for playing Ogone: SHASIGN, the return URL and Open Formulieren's redirect."""

import base64
import hashlib
import hmac
import json

from contextlib import ExitStack
from typing import TYPE_CHECKING
from typing import cast
from urllib.parse import parse_qs
from urllib.parse import urlencode
from urllib.parse import urlsplit

import pytest

from podiumd_tests import payments
from podiumd_tests.bootstrap.names import WORLDLINE_STORE_KEY
from podiumd_tests.mock_server import mock_server_root
from podiumd_tests.payments import WORLDLINE_REDIRECT
from podiumd_tests.payments import WORLDLINE_SNIPPET
from podiumd_tests.payments import ogone_feedback
from podiumd_tests.payments import ogone_return_url
from podiumd_tests.payments import ogone_shasign
from podiumd_tests.payments import payment_return
from podiumd_tests.payments import worldline_down
from podiumd_tests.payments import worldline_merchant
from podiumd_tests.payments import worldline_return_url
from podiumd_tests.payments import worldline_webhook
from podiumd_tests.seed import registry as registry_module
from podiumd_tests.seed.registry import ResourceRegistry

if TYPE_CHECKING:
    import requests


def test_shasign_sorts_uppercased_names_and_skips_empty_values_and_itself():
    expected = hashlib.sha512(b"AMOUNT=1250pwORDERID=OF-1pw").hexdigest().upper()
    assert ogone_shasign({"orderID": "OF-1", "AMOUNT": 1250, "TITLE": " ", "SHASIGN": "x"}, "pw") == expected


def test_feedback_is_signed():
    feedback = ogone_feedback("OF-1", "9", "pw")
    assert (feedback["ORDERID"], feedback["STATUS"]) == ("OF-1", "9")
    assert feedback["SHASIGN"] == ogone_shasign(feedback, "pw")


@pytest.mark.parametrize(
    ("outcome", "base"),
    [("accept", "https://of.test/payment/1/return?action=accept"), ("cancel", "https://of.test/payment/1/return")],
)
def test_return_url_is_the_outcomes_url_with_the_feedback(outcome, base):
    request = {"ORDERID": "OF-1", "ACCEPTURL": base, "CANCELURL": base}
    url = ogone_return_url(request, outcome, "9", "pw")
    query = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
    assert url.startswith(base)
    assert query["SHASIGN"] == ogone_shasign({k: v for k, v in query.items() if k != "action"}, "pw")


class ReturnHttp:
    """A session whose GET of the payment's return URL, without redirects, answers response."""

    def __init__(self, response):
        self.response: requests.Response = response

    def get(self, url, *, allow_redirects):
        assert (url, allow_redirects) == ("https://of.test/payment/1/return", False)
        return self.response


def test_payment_return_reads_the_forms_action_params(response_factory):
    params = {"of_payment_status": "completed"}
    query = urlencode({"_of_action": "payment", "_of_action_params": json.dumps(params)})
    location = f"https://of.test/form/?{query}"
    response = response_factory(status=302)
    response.headers["Location"] = location

    http = ReturnHttp(response)
    assert payment_return(cast("requests.Session", http), "https://of.test/payment/1/return") == params


CHECKOUT = "0123456789abcdef0123456789abcdef"


def test_worldline_return_writes_the_status_and_returns_as_worldline(env_factory, fake_runner):
    checkout = {"returnUrl": "https://of.test/payment/1/return", "RETURNMAC": "mac", "merchantReference": "OF-1"}
    fake_runner.answers["exec deploy/ptest-bootstrap-mock-server"] = (0, json.dumps(checkout))
    url, reference = worldline_return_url(env_factory(), WORLDLINE_REDIRECT + CHECKOUT, "CAPTURED")
    assert url == f"https://of.test/payment/1/return?RETURNMAC=mac&hostedCheckoutId={CHECKOUT}"
    assert reference == "OF-1"
    assert fake_runner.calls[-1][-1] == (
        f"echo CAPTURED > /data/worldline/{CHECKOUT}.status && cat /data/worldline/{CHECKOUT}.json"
    )


@pytest.mark.parametrize(
    ("checkout", "status"), [("x; rm -rf /", "CAPTURED"), (CHECKOUT, "CAPTURED; id")], ids=["checkout", "status"]
)
def test_worldline_return_refuses_what_it_would_put_in_a_shell(env_factory, checkout, status):
    with pytest.raises(ValueError, match="unexpected hosted checkout"):
        worldline_return_url(env_factory(), WORLDLINE_REDIRECT + checkout, status)


def test_worldline_webhook_is_signed_as_the_sdk_checks():
    body, headers = worldline_webhook("OF-1", "CAPTURED", "key", "secret")
    expected = base64.b64encode(hmac.new(b"secret", body, hashlib.sha256).digest()).decode()
    assert (headers["X-GCS-Signature"], headers["X-GCS-KeyId"]) == (expected, "key")
    event = json.loads(body)
    assert (event["apiVersion"], event["payment"]["paymentOutput"]["references"]["merchantReference"]) == ("v1", "OF-1")


def test_worldline_merchant_is_played_by_the_mock_server_and_removed_at_cleanup(page_env):
    env = page_env(payments, registry_module)
    registry = ResourceRegistry("ptest-run-1")
    worldline_merchant(env, registry, "ptest-run-1-m")
    registry.cleanup()
    endpoint = mock_server_root(env)
    assert [(name, params["action"], params["endpoint"]) for _, name, params in env.snippets] == [
        (WORLDLINE_SNIPPET, "apply", endpoint),
        (WORLDLINE_SNIPPET, "remove", endpoint),
    ]
    assert env.snippets[0][2]["secret"] == f"pw-{WORLDLINE_STORE_KEY}"


def test_worldline_is_down_only_inside_the_block(env_factory, fake_runner):
    fake_runner.answers["exec deploy/ptest-bootstrap-mock-server"] = (0, "")
    with worldline_down(env_factory(), "ptest-run-1-m"):
        assert fake_runner.calls[-1][-1] == "mkdir -p /data/worldline && touch /data/worldline/ptest-run-1-m.down"
    assert fake_runner.calls[-1][-2:] == ["-f", "/data/worldline/ptest-run-1-m.down"]


def test_worldline_down_refuses_what_it_would_put_in_a_shell(env_factory):
    with pytest.raises(ValueError, match="unexpected pspid"), ExitStack() as stack:
        stack.enter_context(worldline_down(env_factory(), "m; id"))
