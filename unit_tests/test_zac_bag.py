"""Unit tests for ZAC's BAG objects and locatie of a zaak."""

import json

import requests

from podiumd_tests import zac_bag

ZAC = "https://zac.test"


def test_bag_object_and_the_zaak_bag_objecten_are_read_from_zac(fake_http):
    fake_http(
        {
            "GET /rest/bag/ADRES/a1": (200, {"identificatie": "a1", "bagObjectType": "ADRES"}),
            "GET /rest/bag/zaak/z1": (200, [{"zaakobject": {"identificatie": "a1"}}]),
        }
    )
    http = requests.Session()
    assert zac_bag.bag_object(http, ZAC, "ADRES", "a1") == {"identificatie": "a1", "bagObjectType": "ADRES"}
    assert zac_bag.zaak_bag_objecten(http, ZAC, {"uuid": "z1"}) == [{"zaakobject": {"identificatie": "a1"}}]


def test_bag_object_is_linked_and_unlinked_with_a_reden_and_the_locatie_set(fake_http):
    sent = fake_http(
        {
            "POST /rest/bag": (204, None),
            "DELETE /rest/bag": (204, None),
            "PATCH /rest/zaken/z1/zaaklocatie": (200, {}),
        }
    )
    http, zaak = requests.Session(), {"uuid": "z1"}
    zac_bag.koppel_bag_object(http, ZAC, zaak, {"identificatie": "a1"})
    assert json.loads(sent[-1].body) == {"zaakUuid": "z1", "zaakobject": {"identificatie": "a1"}}
    zac_bag.ontkoppel_bag_object(http, ZAC, zaak, {"uuid": "o1"}, "weg")
    assert json.loads(sent[-1].body) == {"uuid": "o1", "zaakUuid": "z1", "redenWijzigen": "weg"}
    zac_bag.zaaklocatie(http, ZAC, zaak, None, "weg")
    assert json.loads(sent[-1].body) == {"geometrie": None, "reden": "weg"}
