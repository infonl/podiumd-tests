"""Unit tests for ZAC's BRP protocollering helpers."""

import json
import time

import pytest
import requests

from podiumd_tests import basisregistraties
from podiumd_tests import zac_brp
from podiumd_tests.basisregistraties import BrpCall
from podiumd_tests.basisregistraties import wait_for_brp_call
from podiumd_tests.zac import person_lookup
from podiumd_tests.zac_brp import RAADPLEEG
from podiumd_tests.zac_brp import ZAC_LOG
from podiumd_tests.zac_brp import Protocollering
from podiumd_tests.zac_brp import brp_calls
from podiumd_tests.zac_brp import protocollering
from podiumd_tests.zac_brp import zaaktype_waarden

ON = {
    "BRP_PROTOCOLLERING_ENABLED": "true",
    "BRP_LOG_LEVEL": "INFO",
    "BRP_DOELBINDING_HEADER": "x-doelbinding",
    "BRP_DOELBINDING_ZOEKMET": "BRPACT-ZoekenAlgemeen",
    "BRP_DOELBINDING_RAADPLEEGMET": "BRPACT-Totaal",
    "BRP_VERWERKING_HEADER": "x-verwerking",
    "BRP_VERWERKINGSREGISTER": "DigitaleDienstverlening",
    "BRP_VERWERKINGSREGISTER_EXT_WITH_ZAAKTYPE": "true",
    "BRP_GEBRUIKER_HEADER": "x-gebruiker",
    "BRP_ORIGIN_OIN_HEADER": "x-origin-oin",
    "BRP_ORIGIN_OIN": "00000001234567890000",
    "BRP_TOEPASSING_HEADER": "x-toepassing",
    "BRP_TOEPASSING": "ZAC",
}
CONTEXT = "x-doelbinding=BRPACT-Totaal, x-verwerking=DigitaleDienstverlening@zt, x-gebruiker=PA, x-api-key=k"


def record(message, logger="nl.info.client.brp.BrpClientService"):
    return json.dumps({"loggerName": logger, "level": "INFO", "message": message})


def test_brp_calls_reads_the_query_type_and_headers_of_each_logged_call():
    log = "\n".join(
        (
            record(f"PersonenApi.personen() >>>\nquery type = {RAADPLEEG}\ncontext = [{CONTEXT}]"),
            record("PersonenApi.personen() <<<\nduration = 3"),
            record("No zaak identification provided. Using default doelbinding 'BRPACT-Totaal'"),
            record("PersonenApi.personen() >>>", logger="other"),
            '{"cut short',
        )
    )
    headers = {
        "x-doelbinding": "BRPACT-Totaal",
        "x-verwerking": "DigitaleDienstverlening@zt",
        "x-gebruiker": "PA",
        "x-api-key": "k",
    }
    assert brp_calls(log) == [BrpCall(RAADPLEEG, headers)]
    assert brp_calls(record("PersonenApi.personen() >>>")) == [BrpCall("", {})]


def test_headers_extend_the_verwerking_with_the_zaaktype_and_leave_out_unconfigured_headers():
    settings = Protocollering(ON)
    assert settings.headers("BRPACT-Totaal", "u") == {
        "x-doelbinding": "BRPACT-Totaal",
        "x-verwerking": "DigitaleDienstverlening",
        "x-gebruiker": "u",
        "x-origin-oin": "00000001234567890000",
        "x-toepassing": "ZAC",
    }
    assert settings.headers("d", "u", "Algemeen", "zt")["x-verwerking"] == "Algemeen@zt"
    plain = Protocollering({**ON, "BRP_VERWERKINGSREGISTER_EXT_WITH_ZAAKTYPE": "false", "BRP_TOEPASSING_HEADER": ""})
    assert plain.headers("d", "u", zaaktype="zt")["x-verwerking"] == "DigitaleDienstverlening"
    assert "ZAC" not in plain.headers("d", "u").values()


@pytest.mark.parametrize(
    ("changed", "reason"),
    [
        ({}, None),
        ({"BRP_PROTOCOLLERING_ENABLED": "false"}, "BRP_PROTOCOLLERING_ENABLED is not true"),
        ({"BRP_LOG_LEVEL": "FINE"}, "BRP_LOG_LEVEL is FINE"),
        ({"BRP_LOG_LEVEL": ""}, "BRP_LOG_LEVEL is unset"),
    ],
)
def test_skip_reason_names_the_variable_that_hides_the_headers(changed, reason):
    found = Protocollering({**ON, **changed}).skip_reason()
    assert found == reason or (reason is not None and reason in str(found))


@pytest.mark.parametrize(
    ("variables", "version", "skipped"),
    [
        (ON, (5, 13, 0), None),
        ({**ON, "BRP_PROTOCOLLERING_ENABLED": "false"}, (5, 13, 0), "BRP_PROTOCOLLERING_ENABLED"),
        (ON, None, "version is unknown"),
        (ON, (5, 14, 0), "ZAC 5.14.0 logs only the names"),
    ],
)
def test_protocollering_skips_unless_zacs_log_shows_the_header_values(
    monkeypatch, env_factory, variables, version, skipped
):
    monkeypatch.setattr(zac_brp, "component_variables", lambda _env, _c: {k: {v} for k, v in variables.items()})
    monkeypatch.setattr(zac_brp, "component_versions", lambda _env, _c: {"zac": version} if version else {})
    if skipped is None:
        assert protocollering(env_factory()).variables == ON
    else:
        with pytest.raises(pytest.skip.Exception, match=skipped):
            protocollering(env_factory())


def test_zaaktype_waarden_takes_the_first_value_that_is_not_the_default(fake_http):
    tabellen = "/rest/referentietabellen/brp-"
    fake_http(
        {
            f"{tabellen}doelbinding-zoek-waarde": (200, ["BRPACT-ZoekenAlgemeen", "BRPACT-ZoekenAlgemeenGezag"]),
            f"{tabellen}doelbinding-raadpleeg-waarde": (200, ["BRPACT-WOZ"]),
            f"{tabellen}verwerkingregister-waarde": (200, ["Algemeen"]),
        }
    )
    found = zaaktype_waarden(requests.Session(), "https://zac.test", Protocollering(ON))
    assert found == {
        "zoekWaarde": "BRPACT-ZoekenAlgemeenGezag",
        "raadpleegWaarde": "BRPACT-WOZ",
        "verwerkingregisterWaarde": "Algemeen",
    }
    fake_http({f"{tabellen}doelbinding-zoek-waarde": (200, ["BRPACT-ZoekenAlgemeen"])})
    with pytest.raises(pytest.skip.Exception, match="brp-doelbinding-zoek-waarde has no value but"):
        zaaktype_waarden(requests.Session(), "https://zac.test", Protocollering(ON))


def test_wait_for_brp_call_counts_the_calls_with_the_headers_and_hides_the_others(
    monkeypatch, env_factory, fake_runner
):
    monkeypatch.setattr(basisregistraties, "wait_until", lambda probe, **_kw: probe())
    env = env_factory()
    env.__dict__["deployment_for"] = lambda _component: "zac"
    fake_runner.answers["get deployment zac"] = (0, json.dumps({"spec": {"selector": {"matchLabels": {"app": "zac"}}}}))
    fake_runner.answers["logs -l app=zac"] = (
        0,
        record(f"PersonenApi.personen() >>>\nquery type = {RAADPLEEG}\ncontext = [{CONTEXT}]"),
    )
    started = time.monotonic()
    wait_for_brp_call(env, ZAC_LOG, started, BrpCall(RAADPLEEG, {"x-gebruiker": "PA"}))
    with pytest.raises(AssertionError, match="fewer than 2") as failed:
        wait_for_brp_call(env, ZAC_LOG, started, BrpCall(RAADPLEEG, {"x-gebruiker": "PA"}), times=2)
    assert "x-api-key" not in str(failed.value)


def test_person_lookup_names_the_zaaktype_in_a_header(fake_http):
    sent = fake_http({"PUT /rest/klanten/personen": (200, {"resultaten": [{"bsn": "999990019"}]})})
    assert person_lookup(requests.Session(), "https://zac.test", "999990019", "zt-uuid") == [{"bsn": "999990019"}]
    assert sent[-1].headers["X-ZAAKTYPE-UUID"] == "zt-uuid"
