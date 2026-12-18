"""Unit tests for ZAC's BRP protocollering helpers."""

import pytest
import requests

from podiumd_tests import zac_brp
from podiumd_tests.zac import person_lookup
from podiumd_tests.zac_brp import Protocollering
from podiumd_tests.zac_brp import protocollering
from podiumd_tests.zac_brp import zaaktype_waarden

ON = {
    "BRP_PROTOCOLLERING_ENABLED": "true",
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
    ("variables", "deployments", "skipped"),
    [
        (ON, ["zac", "brp-personen-mock"], None),
        ({**ON, "BRP_PROTOCOLLERING_ENABLED": "false"}, ["zac", "brp-personen-mock"], "BRP_PROTOCOLLERING_ENABLED"),
        (ON, ["zac"], "no brp-personen-mock on .*the headers ZAC sends"),
    ],
)
def test_protocollering_skips_unless_zac_sends_the_headers_to_the_brp_mock(
    monkeypatch, env_factory, variables, deployments, skipped
):
    monkeypatch.setattr(zac_brp, "component_variables", lambda _env, _c: {k: {v} for k, v in variables.items()})
    env = env_factory()
    env.__dict__["deployment_names"] = deployments
    if skipped is None:
        assert protocollering(env).variables == ON
    else:
        with pytest.raises(pytest.skip.Exception, match=skipped):
            protocollering(env)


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


def test_person_lookup_names_the_zaaktype_in_a_header(fake_http):
    sent = fake_http({"PUT /rest/klanten/personen": (200, {"resultaten": [{"bsn": "999990019"}]})})
    assert person_lookup(requests.Session(), "https://zac.test", "999990019", "zt-uuid") == [{"bsn": "999990019"}]
    assert sent[-1].headers["X-ZAAKTYPE-UUID"] == "zt-uuid"
