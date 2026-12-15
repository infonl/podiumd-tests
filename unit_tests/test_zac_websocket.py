"""Unit tests for ZAC's websocket: its URL, the subscriptions and waiting for pushed screen events."""

import pytest
import requests

from podiumd_tests.wait import WaitTimeoutError
from podiumd_tests.zac_websocket import OPEN_TIMEOUT
from podiumd_tests.zac_websocket import listen
from podiumd_tests.zac_websocket import pushed
from podiumd_tests.zac_websocket import subscription
from podiumd_tests.zac_websocket import wait_pushed
from podiumd_tests.zac_websocket import websocket_url

ZAC = "https://zac.example.test"
VERDELEN = {"opcode": "UPDATED", "objectType": "ZAKEN_VERDELEN", "objectId": {"resource": "job-1"}}
OPEN = {"events": [], "closed": None}


@pytest.mark.parametrize(
    ("zac_url", "expected"),
    [(ZAC, "wss://zac.example.test/websocket"), ("http://zac.local", "ws://zac.local/websocket")],
)
def test_websocket_url_follows_the_scheme_of_zac(zac_url, expected):
    assert websocket_url(zac_url) == expected


def test_listen_opens_the_socket_on_zacs_origin_with_the_sessions_cookies(fake_page):
    page = fake_page()
    added = []
    page.context.add_cookies = added.extend
    http = requests.Session()
    http.cookies.set("JSESSIONID", "s1", domain="zac.example.test")
    listen(page, http, ZAC, ["job-1", "zaak-1"])
    assert [cookie["name"] for cookie in added] == ["JSESSIONID"]
    assert page.actions[0] == ("goto", f"{ZAC}/rest/identity/loggedInUser")
    _, _, (url, subscriptions, timeout_ms) = page.actions[1]
    assert timeout_ms == OPEN_TIMEOUT * 1000
    assert url == "wss://zac.example.test/websocket"
    assert subscriptions == [subscription("job-1"), subscription("zaak-1")]
    assert subscriptions[0]["event"] == {"opcode": "ANY", "objectType": "ANY", "objectId": {"resource": "job-1"}}


def test_pushed_fails_once_zac_closed_the_socket(fake_page):
    with pytest.raises(AssertionError, match="1008 no logged in user"):
        pushed(fake_page(evaluated=[{"events": [], "closed": "1008 no logged in user"}]))


def test_wait_pushed_returns_an_event_of_the_type_per_resource(fake_page):
    other = {**VERDELEN, "objectId": {"resource": "job-2"}}
    vrijgeven = {**VERDELEN, "objectType": "ZAKEN_VRIJGEVEN", "objectId": {"resource": "job-3"}}
    page = fake_page(
        evaluated=[
            OPEN,
            {"events": [VERDELEN, vrijgeven], "closed": None},
            {"events": [other, VERDELEN], "closed": None},
        ]
    )
    assert wait_pushed(page, "ZAKEN_VERDELEN", ["job-2", "job-1"], timeout=5) == [other, VERDELEN]


def test_wait_pushed_times_out_without_the_event(fake_page):
    page = fake_page(evaluated=[{"events": [VERDELEN], "closed": None} for _ in range(50)])
    with pytest.raises(WaitTimeoutError, match="ZAKEN_VRIJGEVEN for job-1"):
        wait_pushed(page, "ZAKEN_VRIJGEVEN", ["job-1"], timeout=0)
