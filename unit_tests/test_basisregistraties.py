"""Unit tests for the BRP and KvK helpers."""

import json
import time

import pytest
import requests

from podiumd_tests import basisregistraties
from podiumd_tests.basisregistraties import BRP_MOCK
from podiumd_tests.basisregistraties import BRP_MOCK_LOG
from podiumd_tests.basisregistraties import BRP_PERSONEN
from podiumd_tests.basisregistraties import BrpCall
from podiumd_tests.basisregistraties import brp_gevonden
from podiumd_tests.basisregistraties import brp_mock_calls
from podiumd_tests.basisregistraties import brp_persoon
from podiumd_tests.basisregistraties import kvk_foutcodes
from podiumd_tests.basisregistraties import wait_for_brp_call

PROXY = "https://api-proxy.example.test"
RAADPLEEG = "RaadpleegMetBurgerservicenummer"


def test_brp_persoon_posts_a_raadpleeg_query_and_returns_the_one_person(fake_http):
    sent = fake_http({f"POST {BRP_PERSONEN}": (200, {"type": RAADPLEEG, "personen": [{"leeftijd": 26}]})})
    assert brp_persoon(requests.Session(), PROXY, "999990019", ["leeftijd"]) == {"leeftijd": 26}
    query = {"type": RAADPLEEG, "burgerservicenummer": ["999990019"], "fields": ["leeftijd"]}
    assert json.loads(sent[0].body) == query


def test_brp_persoon_fails_when_the_bsn_finds_no_one(fake_http):
    fake_http({BRP_PERSONEN: (200, {"type": RAADPLEEG, "personen": []})})
    with pytest.raises(AssertionError, match="found 0 personen under BSN 999990019, expected 1"):
        brp_persoon(requests.Session(), PROXY, "999990019", ["leeftijd"])


def test_brp_gevonden_fails_on_an_answer_of_another_type(fake_http):
    fake_http({BRP_PERSONEN: (200, {"type": "ZoekMetPostcodeEnHuisnummer", "personen": []})})
    with pytest.raises(AssertionError, match=f"type ZoekMetPostcodeEnHuisnummer to a {RAADPLEEG} query"):
        brp_gevonden(requests.Session(), PROXY, {"type": RAADPLEEG})


def test_kvk_foutcodes_lists_the_codes_of_the_fout_list(response_factory):
    body = {"fout": [{"code": "IPD5200", "omschrijving": "Er zijn geen gegevens gevonden"}, {"code": "IPD0005"}]}
    assert kvk_foutcodes(response_factory(status=404, json_body=body)) == {"IPD5200", "IPD0005"}


def test_kvk_foutcodes_is_empty_without_a_fout_list(response_factory):
    assert kvk_foutcodes(response_factory(json_body={"resultaten": []})) == set()


def mock_record(headers, body):
    return json.dumps({"message": "HTTP POST", "metadata": {"request.headers": headers, "request.body": body}})


def test_brp_mock_calls_reads_the_query_type_and_the_received_headers():
    log = "\n".join(
        [
            mock_record({"x-gebruiker": ["kcc"], "X-API-KEY": "***MASKED***"}, {"type": RAADPLEEG}),
            json.dumps({"message": "Starting"}),
        ]
    )
    assert brp_mock_calls(log) == [BrpCall(RAADPLEEG, {"x-gebruiker": "kcc", "X-API-KEY": "***MASKED***"})]


def test_wait_for_brp_call_reads_the_brp_mocks_log_and_hides_the_other_headers(monkeypatch, env_factory, fake_runner):
    monkeypatch.setattr(basisregistraties, "wait_until", lambda probe, **_kw: probe())
    fake_runner.answers[f"get deployment {BRP_MOCK}"] = (
        0,
        json.dumps({"spec": {"selector": {"matchLabels": {"app": "m"}}}}),
    )
    fake_runner.answers["logs -l app=m"] = (
        0,
        mock_record({"x-gebruiker": ["kcc"], "X-API-KEY": ["k"]}, {"type": RAADPLEEG}),
    )
    started = time.monotonic()
    wait_for_brp_call(env_factory(), BRP_MOCK_LOG, started, BrpCall(RAADPLEEG, {"x-gebruiker": "kcc"}))
    with pytest.raises(AssertionError, match="The BRP mock logged fewer than 1") as failed:
        wait_for_brp_call(env_factory(), BRP_MOCK_LOG, started, BrpCall(RAADPLEEG, {"x-gebruiker": "pa"}))
    assert "X-API-KEY" not in str(failed.value)
