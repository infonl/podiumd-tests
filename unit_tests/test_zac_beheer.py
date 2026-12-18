"""Unit tests for ZAC's beheer of referentietabellen and mailtemplates."""

import json

import pytest
import requests

from podiumd_tests import zac_beheer
from podiumd_tests.seed.registry import ResourceRegistry

ZAC = "https://zac.example.test"
RUN = "ptest-2611112000abcd"
TABELLEN = "/rest/referentietabellen"


def test_create_referentietabel_sends_a_run_tagged_upper_case_code_and_cleanup_deletes_it(fake_http):
    sent = fake_http({f"POST {TABELLEN}": (200, {"id": 7, "code": "C"}), f"DELETE {TABELLEN}/7": (404, {})})
    registry = ResourceRegistry(RUN)
    assert zac_beheer.create_referentietabel(requests.Session(), ZAC, registry, ["Een"]) == {"id": 7, "code": "C"}
    body = json.loads(sent[0].body)
    assert body["code"].startswith(f"{RUN}-ZAC-".upper())
    assert (body["name"], body["values"]) == (body["code"], [{"name": "Een"}])
    registry.cleanup()
    assert sent[-1].method == "DELETE"


def test_communicatiekanalen_are_those_zac_offers_without_e_formulier_unless_asked(fake_http):
    fake_http(
        {
            f"GET {TABELLEN}/communicatiekanaal/false": (200, ["Balie", "E-mail"]),
            f"GET {TABELLEN}/communicatiekanaal/true": (200, ["Balie", "E-formulier", "E-mail"]),
        }
    )
    assert zac_beheer.communicatiekanalen(requests.Session(), ZAC) == ["Balie", "E-mail"]
    assert zac_beheer.communicatiekanalen(requests.Session(), ZAC, inbox=True) == [
        "Balie",
        "E-formulier",
        "E-mail",
    ]


def test_update_referentietabel_sends_name_code_and_values(fake_http):
    sent = fake_http({f"PUT {TABELLEN}/7": (200, {})})
    tabel = {"id": 7, "code": "C", "name": "N", "values": [], "systemTable": False}
    zac_beheer.update_referentietabel(requests.Session(), ZAC, tabel, [{"name": "Een"}])
    assert json.loads(sent[0].body) == {"name": "N", "code": "C", "values": [{"name": "Een"}]}


BALIE = {"id": 1, "name": "Balie", "systemValue": False}
E_FORMULIER = {"id": 2, "name": "E-formulier", "systemValue": True}
TABEL = {"id": 5, "code": "K", "name": "Kanaal", "values": [BALIE, E_FORMULIER]}


@pytest.mark.parametrize(
    ("current", "puts"),
    [
        ([BALIE, E_FORMULIER], []),
        ([E_FORMULIER, BALIE], []),
        ([BALIE], [[BALIE, {**E_FORMULIER, "id": None}]]),
    ],
)
def test_guard_referentietabel_saves_the_table_back_only_when_its_values_changed(fake_http, current, puts):
    sent = fake_http({f"GET {TABELLEN}/code/K": (200, {**TABEL, "values": current}), f"PUT {TABELLEN}/5": (200, {})})
    registry = ResourceRegistry(RUN)
    zac_beheer.guard_referentietabel(requests.Session(), ZAC, registry, TABEL)
    registry.cleanup()
    assert [json.loads(request.body)["values"] for request in sent if request.method == "PUT"] == puts


def test_create_mailtemplate_is_never_a_default_and_cleanup_deletes_it(fake_http):
    templates = "/rest/beheer/mailtemplates"
    sent = fake_http({f"POST {templates}": (201, {"id": 3}), f"DELETE {templates}/3": (204, None)})
    registry = ResourceRegistry(RUN)
    assert zac_beheer.create_mailtemplate(requests.Session(), ZAC, registry) == {"id": 3}
    body = json.loads(sent[0].body)
    assert (body["mail"], body["defaultMailtemplate"]) == ("ZAAK_ALGEMEEN", False)
    assert body["mailTemplateNaam"].startswith(f"{RUN}-zac-")
    registry.cleanup()
    assert sent[-1].url == f"{ZAC}{templates}/3"


def test_link_mailtemplate_replaces_the_links_and_cleanup_restores_them(fake_http):
    path = "/rest/zaakafhandelparameters"
    before = {"id": 1, "mailtemplateKoppelingen": [{"mailtemplate": {"id": 1}}]}
    sent = fake_http({f"GET {path}/zt1": (200, before), f"PUT {path}": (200, {})})
    registry = ResourceRegistry(RUN)
    zac_beheer.link_mailtemplate(requests.Session(), ZAC, "zt1", {"id": 3}, registry)
    assert json.loads(sent[-1].body)["mailtemplateKoppelingen"] == [{"mailtemplate": {"id": 3}}]
    registry.cleanup()
    assert json.loads(sent[-1].body) == before


def test_mailtemplate_named_is_the_one_with_that_name(fake_http):
    found = [{"id": 1, "mailTemplateNaam": "Algemene e-mail"}, {"id": 2, "mailTemplateNaam": "Ontvangstbevestiging"}]
    fake_http({"GET /rest/beheer/mailtemplates": (200, found)})
    assert zac_beheer.mailtemplate_named(requests.Session(), ZAC, "Ontvangstbevestiging") == found[1]


def test_update_mailtemplate_sends_the_template_with_the_fields_and_gives_zacs_answer(fake_http):
    templates = "/rest/beheer/mailtemplates"
    sent = fake_http({f"PUT {templates}/3": (400, {"message": "msg.error"})})
    template = {"id": 3, "onderwerp": "Oud", "defaultMailtemplate": False}
    response = zac_beheer.update_mailtemplate(requests.Session(), ZAC, template, defaultMailtemplate=True)
    assert response.status_code == 400
    assert json.loads(sent[0].body) == {**template, "defaultMailtemplate": True}
