"""Unit tests for the Open Archiefbeheer helpers."""

import io
import json
import zipfile

from datetime import date
from datetime import timedelta
from types import SimpleNamespace

import pytest
import requests

from podiumd_tests import django_snippets
from podiumd_tests import oab
from podiumd_tests import workloads
from podiumd_tests.bootstrap.names import PREFIX
from podiumd_tests.bootstrap.steps import django_secret_key
from podiumd_tests.seed.registry import ResourceRegistry

OAB = "https://openarchiefbeheer.example.test"


def test_ui_login_fills_the_form_once_the_spa_enabled_it(monkeypatch, fake_page, page_env):
    enabled = []
    monkeypatch.setattr(
        oab, "expect", lambda locator: type("E", (), {"to_be_enabled": lambda _s: enabled.append(locator.key)})()
    )
    page = fake_page(cookies=[{"name": "csrftoken"}])
    oab.ui_login(page, page_env(), "record-manager")
    assert enabled == ["button:Inloggen"]
    assert page.actions == [
        ("goto", f"{OAB}/login"),
        ("fill", "label:Gebruikersnaam", f"{PREFIX}-record-manager"),
        ("fill", "label:Wachtwoord", f"pw-{django_secret_key('openarchiefbeheer', 'record-manager')}"),
        ("click", "button:Inloggen"),
    ]
    assert page.waits == ["**/destruction-lists"]


def test_login_echoes_the_csrf_token_and_takes_the_rotated_one(fake_http, page_env, monkeypatch):
    sent = fake_http({"/api/v1/whoami/": (200, {}), "POST /api/v1/auth/login/": (204, None)})
    tokens = iter(["first", "rotated"])
    monkeypatch.setattr("requests.cookies.RequestsCookieJar.get", lambda *_a, **_k: next(tokens))
    http = oab.login(page_env(), "beoordelaar")
    assert sent[1].headers["X-CSRFToken"] == "first"
    assert json.loads(sent[1].body)["username"] == f"{PREFIX}-beoordelaar"
    assert http.headers["X-CSRFToken"] == "rotated"


def test_snippet_helpers_pass_their_parameters(page_env):
    env = page_env(oab, django_snippets)
    env.snippet_result = {"record": {"old": {"x": 0}, "applied": {"x": 1}}}
    oab.cache_zaken(env, ["z1"], cached=True)
    oab.cache_zaken(env, ["z1"], cached=False)
    assert oab.set_config(env, "EmailConfig", {"x": 1}) == {"x": 0}
    oab.destroy_now(env, "u-1")
    assert [(n, p) for _, n, p in env.snippets] == [
        ("oab_zaken", {"action": "cache", "urls": ["z1"]}),
        ("oab_zaken", {"action": "uncache", "urls": ["z1"]}),
        ("solo_config", {"action": "apply", "configs": {"openarchiefbeheer.emails.models.EmailConfig": {"x": 1}}}),
        ("oab_destroy_now", {"uuid": "u-1"}),
    ]


@pytest.mark.parametrize(
    ("expect", "version", "xfail"),
    [
        (oab.expect_admin_logout_bug, (2, 0, 0), False),
        (oab.expect_admin_logout_bug, (2, 1, 2), True),
        (oab.expect_admin_logout_bug, (2, 2, 0), False),
        (oab.expect_admin_logout_bug, None, False),
        (oab.expect_audit_log_lag, (2, 1, 2), False),
        (oab.expect_audit_log_lag, (2, 2, 0), True),
        (oab.expect_audit_log_lag, None, False),
    ],
)
def test_defect_is_expected_from_its_version(monkeypatch, expect, version, xfail):
    monkeypatch.setattr(
        workloads, "component_versions", lambda _env, _c: {} if version is None else {"openarchiefbeheer": version}
    )
    markers = []
    expect(SimpleNamespace(applymarker=markers.append), None)
    assert bool(markers) is xfail


API = f"{OAB}/api/v1"
USERS = [{"pk": 7, "username": f"{PREFIX}-reviewer"}, {"pk": 9, "username": f"{PREFIX}-archivist"}]


def _bodies(sent, suffix):
    return [json.loads(request.body) for request in sent if request.url.endswith(suffix) and request.body]


def test_list_goes_from_new_to_destroyed(fake_http, page_env):
    sent = fake_http(
        {
            "/api/v1/users/": (200, USERS),
            "POST /api/v1/destruction-lists/": (201, {"uuid": "l-1"}),
            "/api/v1/destruction-lists/l-1/mark_ready_review/": (201, {}),
            "/api/v1/destruction-list-reviews/": (201, {"pk": 3}),
            "/api/v1/destruction-lists/l-1/make_final/": (201, {}),
            "/api/v1/destruction-lists/l-1/queue_destruction/": (200, {}),
            "GET /api/v1/destruction-lists/l-1/": (200, {"processingStatus": "failed", "status": "ready_to_delete"}),
        }
    )
    env = page_env(oab)
    http = requests.Session()
    registry = SimpleNamespace(tagged=lambda name: f"ptest-2612151200abcd-{name}", add_snippet=lambda *_args: None)
    lijst = oab.ready_to_delete(env, lambda _role: http, API, {"url": "z-1"}, registry)  # pyright: ignore[reportArgumentType]
    assert oab.run_destruction(env, lambda _role: http, API, lijst) == "failed"
    assert oab.list_status(lambda _role: http, API, lijst) == "ready_to_delete"
    created = _bodies(sent, "/destruction-lists/")[0]
    assert (
        created["add"],
        created["reviewer"],
        created["name"].startswith("ptest-2612151200abcd-vernietigingslijst-"),
    ) == (
        [{"zaak": "z-1"}],
        {"user": 7},
        True,
    )
    decisions = [body["decision"] for body in _bodies(sent, "/destruction-list-reviews/")]
    assert (_bodies(sent, "/make_final/")[0]["user"], decisions) == (9, ["accepted", "accepted"])
    assert env.snippets == [("openarchiefbeheer", "oab_destroy_now", {"uuid": "l-1"})]


def test_new_list_stays_new_unless_ready_and_goes_at_cleanup(fake_http, page_env):
    sent = fake_http({"/api/v1/users/": (200, USERS), "POST /api/v1/destruction-lists/": (201, {"uuid": "l-2"})})
    http = requests.Session()
    cleanup = []
    registry = SimpleNamespace(
        tagged=lambda name: f"ptest-2612151200abcd-{name}", add_snippet=lambda *args: cleanup.append(args)
    )
    zaken = [{"url": "z-1"}, {"url": "z-2"}]
    env = page_env(oab)
    assert oab.new_list(env, lambda _role: http, API, zaken, registry, ready=False) == "l-2"  # pyright: ignore[reportArgumentType]
    assert all(not request.url.endswith("/mark_ready_review/") for request in sent)
    name = _bodies(sent, "/destruction-lists/")[0]["name"]
    assert [(args[3], args[4]) for args in cleanup] == [("oab_destruction_lists", {"action": "delete", "name": name})]
    assert oab.user_pk(lambda _role: http, API, "archivist") == 9


def test_cache_for_test_runs_one_shell_per_chunk_and_uncaches_at_cleanup(page_env, monkeypatch):
    monkeypatch.setattr(oab, "CACHE_CHUNK", 2)
    env = page_env(oab)
    registry = ResourceRegistry("run")
    oab.cache_for_test(env, registry, ["z1", "z2", "z3"])
    registry.cleanup()
    assert [(p["action"], p["urls"]) for _, _, p in env.snippets] == [
        ("cache", ["z1", "z2"]),
        ("cache", ["z3"]),
        ("uncache", ["z1", "z2"]),
        ("uncache", ["z3"]),
    ]


def test_due_zaken_are_open_zaken_due_yesterday_in_the_cache(page_env, monkeypatch):
    made = []

    def maker(_env, _run_tag, _registry, zaaktype, **fields):
        def make():
            made.append((zaaktype, fields))
            return {"url": f"z{len(made)}"}

        return make

    monkeypatch.setattr(oab, "zaak_maker", maker)
    monkeypatch.setattr(oab, "PARALLEL", 1)
    env = page_env(oab)
    openzaak = SimpleNamespace(get=lambda url: {"selectielijstklasse": f"slk-of-{url}"})
    parts = SimpleNamespace(zaaktype="zt", resultaattypen=["rt"])
    zaken = oab.due_zaken(env, openzaak, parts, ResourceRegistry("run"), 2)  # pyright: ignore[reportArgumentType]
    yesterday = (date.today() - timedelta(days=1)).isoformat()  # noqa: DTZ011  # as due_date
    fields = {"archiefnominatie": "vernietigen", "archiefactiedatum": yesterday, "selectielijstklasse": "slk-of-rt"}
    due = ("zt", fields)
    assert made == [due, due]
    assert [zaak["url"] for zaak in zaken] == ["z1", "z2"]
    assert env.snippets == [("openarchiefbeheer", "oab_zaken", {"action": "cache", "urls": ["z1", "z2"]})]


def _xlsx(text):
    body = io.BytesIO()
    with zipfile.ZipFile(body, "w") as workbook:
        workbook.writestr("xl/sharedStrings.xml", text)
    return body.getvalue()


def _destroy(fake_http, page_env, registry, lijst, *, retry=False):
    fake_http(
        {
            "/api/v1/destruction-lists/l-1/queue_destruction/": (200, {}),
            "GET /api/v1/destruction-lists/l-1/": (200, {"name": "lijst", **lijst}),
            "/api/v1/destruction-lists/l-1/download_report/": (200, _xlsx("ZAAK-1")),
        }
    )
    http = requests.Session()
    parts = SimpleNamespace(zaaktype="zt")
    env = page_env(oab)
    text = oab.destroy(env, lambda _role: http, API, "l-1", openzaak=None, parts=parts, registry=registry, retry=retry)  # pyright: ignore[reportArgumentType]
    return text, env.snippets


def test_destroy_returns_the_report_text_and_registers_the_report_zaak(fake_http, page_env):
    registry = ResourceRegistry("run")
    text, snippets = _destroy(fake_http, page_env, registry, {"processingStatus": "succeeded", "status": "deleted"})
    assert (text, len(registry)) == ("ZAAK-1", 1)
    assert snippets == [("openarchiefbeheer", "oab_destroy_now", {"uuid": "l-1"})]


def test_a_retried_destruction_is_only_queued_again(fake_http, page_env):
    deleted = {"processingStatus": "succeeded", "status": "deleted"}
    text, snippets = _destroy(fake_http, page_env, ResourceRegistry("run"), deleted, retry=True)
    assert (text, snippets) == ("ZAAK-1", [])


def test_destroy_fails_when_the_list_is_not_deleted(fake_http, page_env):
    failed = {"processingStatus": "failed", "status": "ready_to_delete"}
    with pytest.raises(AssertionError, match="ended failed with status ready_to_delete"):
        _destroy(fake_http, page_env, ResourceRegistry("run"), failed)


def test_other_selectielijstklasse_skips_the_current_and_blijvend_bewaren(fake_http):
    choices = [
        {"value": "slk-current", "extraData": {"bewaartermijn": "P10Y"}},
        {"value": "slk-blijvend", "extraData": {"bewaartermijn": None}},
        {"value": "slk-other", "extraData": {"bewaartermijn": "P5Y"}},
    ]
    sent = fake_http({"/api/v1/_selectielijstklasse-choices/": (200, choices)})
    assert oab.other_selectielijstklasse(requests.Session(), API, "z-1", "slk-current") == "slk-other"
    assert "zaak=z-1" in str(sent[0].url)
    fake_http({"/api/v1/_selectielijstklasse-choices/": (200, choices[:2])})
    with pytest.raises(AssertionError, match="no selectielijstklasse with a bewaartermijn other than slk-current"):
        oab.other_selectielijstklasse(requests.Session(), API, "z-1", "slk-current")


def test_report_zaken_are_the_zaken_naming_the_list():
    zaken = [{"toelichting": "Destruction report of list: lijst-1"}, {"toelichting": None}, {"toelichting": "other"}]
    openzaak = SimpleNamespace(list=lambda _path, params: zaken if params == {"zaaktype": "zt"} else [])
    found = oab.report_zaken(openzaak, SimpleNamespace(zaaktype="zt"), "lijst-1")  # pyright: ignore[reportArgumentType]
    assert found == zaken[:1]


def test_waiting_period_is_7_days_unless_the_profile_sets_it(profile_factory):
    default = SimpleNamespace(profile=profile_factory())
    none = SimpleNamespace(profile=profile_factory(settings={"oab_waiting_period_days": "0"}))
    assert (oab.waiting_period_days(default), oab.waiting_period_days(none)) == (7, 0)  # pyright: ignore[reportArgumentType]
    assert oab.due_date(1) == (date.today() + timedelta(days=1)).isoformat()  # noqa: DTZ011  # as due_date


@pytest.mark.parametrize(
    ("versions", "skips"),
    [({"openarchiefbeheer": (2, 1, 2)}, True), ({"openarchiefbeheer": (2, 2, 0)}, False), ({}, False)],
)
def test_resultaattype_cases_skip_below_2_2_0_only(monkeypatch, versions, skips):
    monkeypatch.setattr(oab, "component_versions", lambda _env, _names: versions)
    if skips:
        with pytest.raises(pytest.skip.Exception, match="#1118"):
            oab.skip_without_resultaattype(None)  # pyright: ignore[reportArgumentType]
    else:
        oab.skip_without_resultaattype(None)  # pyright: ignore[reportArgumentType]
