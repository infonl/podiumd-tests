"""Unit tests for the Open Inwoner page helpers, on a fake page."""

from contextlib import nullcontext
from datetime import UTC
from datetime import datetime
from types import SimpleNamespace

import pytest
import requests

from podiumd_tests import browser
from podiumd_tests import django_snippets
from podiumd_tests import openinwoner
from podiumd_tests.auth.keycloak_admin import user_email
from podiumd_tests.bootstrap.openinwoner import SITE_CONFIGURATION
from podiumd_tests.bootstrap.steps import BEDRIJF_KVK
from podiumd_tests.bootstrap.steps import OI_ZAAKTYPE_CONFIG
from podiumd_tests.clients.api import ApiClient
from podiumd_tests.openinwoner import BRANCH_CHOICE
from podiumd_tests.openinwoner import LOGINS
from podiumd_tests.openinwoner import MIJN_ZAKEN
from podiumd_tests.openinwoner import ask_about_zaak
from podiumd_tests.openinwoner import ask_anonymously
from podiumd_tests.openinwoner import ask_on_zaak
from podiumd_tests.openinwoner import begeleider_login
from podiumd_tests.openinwoner import configure_zaaktype
from podiumd_tests.openinwoner import count_accounts
from podiumd_tests.openinwoner import enabled_logins
from podiumd_tests.openinwoner import forget_zaken
from podiumd_tests.openinwoner import is_virus_scan_enabled
from podiumd_tests.openinwoner import kvk_api_root
from podiumd_tests.openinwoner import make_account
from podiumd_tests.openinwoner import mijn_pages
from podiumd_tests.openinwoner import notification_outcome
from podiumd_tests.openinwoner import portal_login
from podiumd_tests.openinwoner import portal_logout
from podiumd_tests.openinwoner import portal_session
from podiumd_tests.openinwoner import portal_zaak
from podiumd_tests.openinwoner import reset_begeleider
from podiumd_tests.openinwoner import search_data
from podiumd_tests.openinwoner import set_account
from podiumd_tests.openinwoner import set_config_fields
from podiumd_tests.openinwoner import solve_captcha
from podiumd_tests.openinwoner import upload_document
from podiumd_tests.openinwoner import zaak_status_url
from podiumd_tests.responses import UnexpectedStatusError
from podiumd_tests.seed.openzaak import ZaaktypeParts
from podiumd_tests.seed.registry import ResourceRegistry

PORTAL = "https://openinwoner.example.test"
BANNER = "button:Alles weigeren"


@pytest.fixture(autouse=True)
def no_login_lock(monkeypatch):
    monkeypatch.setattr(browser, "one_login_at_a_time", lambda _user: nullcontext())


@pytest.fixture
def env(page_env):
    return page_env(openinwoner, django_snippets)


def test_portal_login_logs_in_and_closes_the_cookie_banner(fake_page, env):
    user, method = LOGINS["inwoner"]
    page = fake_page(landings=[f"{PORTAL}/"], texts={BANNER: "Alles weigeren"})
    portal_login(page, env, method, user, "/zaken")
    assert not env.snippets
    assert page.actions[0] == ("goto", f"{PORTAL}/digid-oidc/authenticate/?next=/zaken")
    assert ("fill", "#password", f"pw-{user.store_key}") in page.actions
    assert page.actions[-1] == ("click", BANNER)
    landed = page.waits[0]
    assert landed(f"{PORTAL}/zaken")
    assert not landed("https://keycloak.example.test/realms/podiumd")


def test_portal_login_to_mijn_zaken_forgets_the_cached_zaken_first(fake_page, env):
    user, method = LOGINS["inwoner"]
    portal_login(fake_page(landings=[f"{PORTAL}{MIJN_ZAKEN}"]), env, method, user, MIJN_ZAKEN)
    assert env.snippets[0][1:] == ("oi_cache", {"identifiers": user.attributes["bsn"]})


def test_portal_logout_uses_the_user_menu_and_the_confirm_page(fake_page):
    page = fake_page()
    portal_logout(page)
    menu = openinwoner.USER_MENU
    assert page.actions == [
        ("click", f"{menu} .primary-navigation--toggle"),
        ("click", f"{menu} link:Uitloggen"),
        ("click", "button:Nu uitloggen"),
    ]
    assert page.waits[0].search(f"{PORTAL}/accounts/logout-confirm/")


def test_an_eherkenning_login_without_vestigingsnummer_keeps_the_rechtspersoon(fake_page, env):
    user, method = LOGINS["bedrijf-kvk"]
    page = fake_page(landings=[f"{PORTAL}{BRANCH_CHOICE}?next=/zaken"])
    portal_login(page, env, method, user, "/zaken")
    assert page.actions[-2:] == [("click", "button:Ga door"), ("goto", f"{PORTAL}/zaken")]


def test_a_first_eherkenning_login_completes_the_registration(fake_page, env):
    user, method = LOGINS["bedrijf"]
    page = fake_page(landings=[f"{PORTAL}/register/necessary/", f"{PORTAL}/"])
    portal_login(page, env, method, user, "/zaken")
    fill = next(a for a in page.actions if a[1:2] == ('input[name="email"]',))
    assert fill[2] == user_email(user.username)
    assert ("click", "button:Voltooi registratie") in page.actions
    assert page.actions[-1] == ("goto", f"{PORTAL}/zaken")
    assert not page.waits[1](f"{PORTAL}/register/necessary/")


def test_a_first_digid_login_without_brp_registers_a_name(fake_page, env):
    user, method = LOGINS["inwoner"]
    names = {"input[name='first_name']": "", "input[name='last_name']": "Bestaand"}
    page = fake_page(landings=[f"{PORTAL}/register/necessary/", f"{PORTAL}/"], texts=names)
    portal_login(page, env, method, user, "/zaken")
    filled = [action[1] for action in page.actions if action[0] == "fill"]
    assert filled[-2:] == ['input[name="email"]', "input[name='first_name']"]


def test_ask_anonymously_fills_the_contact_form_and_solves_the_captcha(fake_page, env):
    page = fake_page(texts={".captcha__check": "Wat is 6 - 3?"})
    ask_anonymously(page, env, "Afval", "Wanneer?", "a@example.test")
    form = "#contactmoment-form"
    assert ("select", f'{form} select[name="subject"]', "Afval") in page.actions
    assert ("fill", f'{form} textarea[name="question"]', "Wanneer?") in page.actions
    assert ("fill", 'input[name="captcha"]', "3") in page.actions
    assert page.actions[-1] == ("click", f"{form} button:Verzenden")


def test_captcha_adds_and_refuses_a_question_without_sum(fake_page):
    page = fake_page(texts={".captcha__check": "Wat is 2 + 5?"})
    solve_captcha(page)
    assert page.actions == [("fill", 'input[name="captcha"]', "7")]
    with pytest.raises(AssertionError, match="no sum"):
        solve_captcha(fake_page(texts={".captcha__check": "Typ het woord"}))


def test_begeleider_login_posts_the_password_with_the_csrf_token(fake_page, env):
    page = fake_page(texts={'input[name="csrfmiddlewaretoken"]': "tok"})
    begeleider_login(page, env)
    _, _, (url, body) = next(a for a in page.actions if a[0] == "evaluate")
    assert url == f"{PORTAL}/accounts/login/"
    assert body["csrfmiddlewaretoken"] == "tok"
    assert body["password"].startswith("pw-")


def test_upload_document_waits_for_the_post_to_the_document_form(fake_page):
    page = fake_page()
    upload_document(page, "a.txt", b"x")
    assert page.actions == [
        ("files", '#document-upload input[name="file"]', [{"name": "a.txt", "mimeType": "text/plain", "buffer": b"x"}]),
        ("click", "#document-upload button:Upload documenten"),
    ]
    posted = type("R", (), {"url": f"{PORTAL}/document-form/", "request": type("Q", (), {"method": "POST"})})
    assert page.waits[0](posted)


def test_ask_about_zaak_waits_for_the_form_and_sends_the_question(monkeypatch, fake_page):
    checked = []
    monkeypatch.setattr(
        openinwoner,
        "expect",
        lambda locator: SimpleNamespace(
            not_to_have_class=lambda _c: checked.append(locator.key),
            to_be_visible=lambda **_kw: checked.append(locator.key),
        ),
    )
    page = fake_page()
    ask_about_zaak(page, "Waar blijft mijn zaak?")
    question = '#contact-form textarea[name="question"]'
    assert page.actions == [
        ("wait", question),
        ("load", "networkidle"),
        ("fill", question, "Waar blijft mijn zaak?"),
        ("click", "#submit_contact"),
    ]
    assert checked == ["#submit_contact", ".notification--success"]


def test_ask_on_zaak_cleans_up_and_returns_the_klantcontacten_about_the_zaak(monkeypatch, fake_page, env):
    calls = []
    monkeypatch.setattr(openinwoner, "clean_up_object_klantcontacten", lambda *args: calls.append(("clean", args[2])))
    monkeypatch.setattr(openinwoner, "open_zaak_status", lambda *args: calls.append(("open", args[3])))
    monkeypatch.setattr(openinwoner, "ask_about_zaak", lambda _page, vraag: calls.append(("ask", vraag)))
    monkeypatch.setattr(openinwoner, "object_klantcontacten", lambda _client, uuid: [f"kc-{uuid}"])
    zaak = {"uuid": "u1"}
    openklant = ApiClient(requests.Session(), "https://openklant.example.test", {})
    registry = ResourceRegistry("ptest-x", keep=True)
    found = ask_on_zaak(fake_page(), env, openklant, registry, zaak, "Waar blijft mijn zaak?", "bedrijf")
    assert calls == [("clean", "u1"), ("open", "bedrijf"), ("ask", "Waar blijft mijn zaak?")]
    assert found == ["kc-u1"]


def test_mijn_pages_follow_the_environments_own_slugs(env):
    env.snippet_result = {"ProfileApphook": "/profiel/", "CasesApphook": "/aanvragen/"}
    assert mijn_pages(env) == ["/profiel/", "/profiel/edit/", "/aanvragen/"]
    assert env.snippets == [("openinwoner", "oi_apphook_paths", {"apphooks": ["CasesApphook", "ProfileApphook"]})]
    env.snippet_result = {"ProfileApphook": "/profiel/"}
    with pytest.raises(LookupError, match="no page with apphook CasesApphook"):
        mijn_pages(env)


def test_snippet_helpers_pass_their_parameters(env):
    env.snippet_result = {
        "old": 1,
        "record": {"old": {"name": "y"}, "applied": {"name": "x"}},
        "enable_virus_scan": True,
        "api_root": "https://kvk.example.invalid/api/v1/",
    }
    reset_begeleider(env)
    assert set_account(env, "999", phonenumber="06")["old"] == 1
    assert set_config_fields(env, SITE_CONFIGURATION, name="x") == {"name": "y"}
    assert search_data(env, "read", "ptest")["old"] == 1
    assert is_virus_scan_enabled(env)
    assert kvk_api_root(env) == "https://kvk.example.invalid/api/v1/"
    assert [(d, n) for d, n, _ in env.snippets] == [
        ("openinwoner", "oi_begeleider_reset"),
        ("openinwoner", "oi_account"),
        ("openinwoner", "solo_config"),
        ("openinwoner", "oi_search_data"),
        ("openinwoner", "solo_config"),
        ("openinwoner", "solo_config"),
    ]
    assert env.snippets[1][2] == {"bsn": "999", "fields": {"phonenumber": "06"}}
    assert env.snippets[2][2] == {"action": "apply", "configs": {SITE_CONFIGURATION: {"name": "x"}}}
    assert env.snippets[3][2] == {"action": "read", "tag": "ptest", "products": []}


@pytest.mark.parametrize(("site", "logins"), [(True, {"eherkenning": "https://b/auth"}), (False, {})])
def test_enabled_logins_are_the_methods_whose_client_is_enabled(env, site, logins):
    env.snippet_result = {"clients": {"oidc-digid": "", "oidc-eherkenning": "https://b/auth"}, "eherkenning_site": site}
    assert enabled_logins(env) == logins
    assert env.snippets[0][:2] == ("openinwoner", "oidc_mock")
    assert env.snippets[0][2]["action"] == "enabled"


PREPARED = {"bsn": "999", "email": "a@example.invalid", "first": "PodiumD", "last": "a"}


@pytest.mark.parametrize(
    ("prepared", "params"),
    [(None, {"delete": "999"}), (PREPARED, {"delete": "999", "prepare": [PREPARED]})],
)
def test_account_deletion_names_the_bsn_and_the_account_to_prepare(env, prepared, params):
    openinwoner.delete_account(env, "999", prepared)
    assert [sent[1:] for sent in env.snippets] == [("oi_account", params)]


def test_register_anew_forgets_the_account_and_its_addresses_before_the_login(monkeypatch, fake_page, env):
    user, method = LOGINS["inwoner"]
    deleted = []
    monkeypatch.setattr(openinwoner, "partijen_of", lambda _client, bsn: [f"p-{bsn}"])
    monkeypatch.setattr(openinwoner, "delete_digitale_adressen", lambda _client, partij: deleted.append(partij))
    page = fake_page(landings=[f"{PORTAL}/"])
    openinwoner.register_anew(page, env, ApiClient(requests.Session(), "https://openklant.example.test", {}), user)
    bsn = user.attributes["bsn"][0]
    assert env.snippets == [("openinwoner", "oi_account", {"delete": bsn})]
    assert deleted == [f"p-{bsn}"]
    assert page.actions[0] == ("goto", f"{PORTAL}/{method}-oidc/authenticate/?next=/")
    assert page.actions[-1] == ("clear_cookies",)


def test_count_accounts_asks_the_account_snippet_for_a_count(env):
    env.snippet_result = 1
    assert count_accounts(env, kvk="68750110") == 1
    assert env.snippets[-1][1:] == ("oi_account", {"count": {"kvk": "68750110"}})


def test_make_account_registers_its_deletion(env):
    registry = ResourceRegistry("ptest-x", keep=True)
    make_account(env, registry, "999", "a@example.invalid", notifications=False)
    account = {"bsn": "999", "email": "a@example.invalid", "cases_notifications": False}
    assert env.snippets == [("openinwoner", "oi_account", {"create": account})]
    assert registry.cleanup() == ["Open Inwoner account 999"]


def test_configure_zaaktype_sets_notify_and_registers_the_undo(env):
    env.snippet_result = {"present": True, "record": {"created": [["zaaktype", 1]]}}
    registry = ResourceRegistry("ptest-x", keep=True)
    configure_zaaktype(env, registry, "ptest-x-zaaktype", notify=False)
    sent = env.snippets[0][2]
    assert (sent["identificatie"], sent["notify"], sent["action"]) == ("ptest-x-zaaktype", False, "apply")
    assert sent["iot_omschrijving"] == OI_ZAAKTYPE_CONFIG.params["iot_omschrijving"]
    assert registry.cleanup() == ["Open Inwoner zaaktype ptest-x-zaaktype"]


def test_configure_informatieobjecttype_names_its_omschrijving(env):
    env.snippet_result = {"present": True, "record": {}}
    registry = ResourceRegistry("ptest-x", keep=True)
    openinwoner.configure_informatieobjecttype(env, registry, "ptest-x-zaaktype", "ptest-iot")
    sent = env.snippets[0][2]
    assert (sent["iot_omschrijving"], sent["fields"]) == ("ptest-iot", {})
    assert registry.cleanup() == ["Open Inwoner zaaktype ptest-x-zaaktype"]


def test_notification_outcome_asks_for_the_resource(env):
    env.snippet_result = {"status": "success", "output": "processed"}
    assert notification_outcome(env, "https://oz/statussen/1") == {"status": "success", "output": "processed"}
    assert env.snippets[-1][1:] == ("oi_notification_record", {"resource_url": "https://oz/statussen/1"})


@pytest.mark.parametrize(("status", "error"), [(200, None), (400, UnexpectedStatusError)])
def test_portal_session_logs_in_through_the_portal_login(monkeypatch, env, response_factory, status, error):
    logins = []

    def form_login(_http, url, user, password):
        logins.append((url, user, password))
        return response_factory(status=status)

    monkeypatch.setattr(openinwoner, "form_login", form_login)
    user = LOGINS["inwoner"][0]
    with pytest.raises(error) if error else nullcontext():
        portal_session(env, "digid", user)
    assert logins == [(f"{PORTAL}/digid-oidc/authenticate/?next={MIJN_ZAKEN}", user.username, f"pw-{user.store_key}")]
    assert env.snippets[0][1:] == ("oi_cache", {"identifiers": user.attributes["bsn"]})


INWONER_ATTRIBUTES = LOGINS["inwoner"][0].attributes
BEDRIJF_ATTRIBUTES = LOGINS["bedrijf"][0].attributes
KVK_ONLY = BEDRIJF_KVK.attributes["kvk"][0]


@pytest.mark.parametrize(
    ("who", "vestigingsnummer", "betrokkene_type", "identificatie"),
    [
        ("inwoner", "", "natuurlijk_persoon", {"inpBsn": INWONER_ATTRIBUTES["bsn"][0]}),
        (
            "bedrijf",
            "",
            "niet_natuurlijk_persoon",
            {"kvkNummer": BEDRIJF_ATTRIBUTES["kvk"][0], "vestigingsNummer": BEDRIJF_ATTRIBUTES["vestigingsnummer"][0]},
        ),
        ("bedrijf-kvk", "", "niet_natuurlijk_persoon", {"kvkNummer": KVK_ONLY}),
        (
            "bedrijf-kvk",
            "000000000001",
            "niet_natuurlijk_persoon",
            {"kvkNummer": KVK_ONLY, "vestigingsNummer": "000000000001"},
        ),
    ],
)
def test_portal_zaak_has_a_status_and_the_identity_as_initiator(  # parameters
    monkeypatch, who, vestigingsnummer, betrokkene_type, identificatie
):
    calls = []
    monkeypatch.setattr(openinwoner, "make_zaak", lambda _oz, _registry, zaaktype: {"zaaktype": zaaktype})
    monkeypatch.setattr(openinwoner, "make_rol", lambda *args, **kwargs: calls.append(("rol", args[3:], kwargs)))
    monkeypatch.setattr(openinwoner, "make_status", lambda _oz, _zaak, statustype: calls.append(("status", statustype)))
    parts = ZaaktypeParts("zt", [{"url": "st1"}, {"url": "st2"}], {"initiator": "rt"}, "iot", {}, "", [])
    client = ApiClient(requests.Session(), "https://openzaak.example.test", {})
    made = portal_zaak(client, ResourceRegistry("ptest-x"), parts, LOGINS[who][0], vestigingsnummer=vestigingsnummer)
    assert made == {"zaaktype": "zt"}
    assert calls == [("rol", ("rt", betrokkene_type, ""), identificatie), ("status", "st1")]


def test_zaak_status_url_finds_the_zaaks_link_in_mijn_zaken():
    zaak = {"uuid": "u-1", "identificatie": "ZAAK-1"}
    fragment = '<a class="cases__link" href="/mijn-zaken/2/u-0/status/"></a><a href="/mijn-zaken/2/u-1/status/">'
    listed = f"{PORTAL}/mijn-zaken/content/"
    assert zaak_status_url(fragment, listed, zaak) == f"{PORTAL}/mijn-zaken/2/u-1/status/"
    with pytest.raises(LookupError, match="does not list zaak ZAAK-1"):
        zaak_status_url("<p>Geen zaken</p>", listed, zaak)


@pytest.mark.parametrize(
    ("page", "error"),
    [(b"<form><input name='query'></form>", None), (b"De zoekfunctie is tijdelijk niet beschikbaar.", AssertionError)],
)
def test_search_page_fails_when_open_inwoner_says_search_is_down(fake_http, page, error):
    fake_http({"/search/": (200, page)})
    with pytest.raises(error) if error else nullcontext():
        assert openinwoner.search_page(requests.Session(), PORTAL, query="x") == page.decode()


@pytest.mark.parametrize(
    ("fragment", "link"),
    [(b'<a href="/mijn-zaken/2/u-1/status/">', f"{PORTAL}/mijn-zaken/2/u-1/status/"), (b"<p></p>", None)],
)
def test_mijn_zaken_link_searches_mijn_zaken_on_the_identificatie(fake_http, env, fragment, link):
    sent = fake_http({"/mijn-zaken/content/": (200, fragment)})
    zaak = {"uuid": "u-1", "identificatie": "ZAAK-1"}
    assert openinwoner.mijn_zaken_link(requests.Session(), env, zaak) == link
    assert sent[0].url == f"{PORTAL}/mijn-zaken/content/?search=ZAAK-1"
    assert sent[0].headers["HX-Request"] == "true"


def test_configure_zaaktype_sends_the_fields_of_each_configuration(env):
    env.snippet_result = {"present": True, "record": {}}
    registry = ResourceRegistry("ptest-x", keep=True)
    configure_zaaktype(env, registry, "ptest-x-zaaktype", zaaktype={"zaken_visible_from": "2026-12-02"})
    sent = env.snippets[0][2]
    assert sent["fields"] == {"zaaktype": {"zaken_visible_from": "2026-12-02"}}
    assert "notify" not in sent


def test_action_deadline_is_fifteen_days_on_in_dutch():
    assert openinwoner.action_deadline(datetime(2026, 12, 20, 12, tzinfo=UTC)) == "4 januari 2027"


def test_openklant_settings_reads_the_fields(env):
    env.snippet_result = {"mijn_vragen_kanaal": "contactformulier"}
    assert openinwoner.openklant_settings(env, "mijn_vragen_kanaal") == {"mijn_vragen_kanaal": "contactformulier"}
    assert env.snippets[-1][1:] == ("oi_openklant", {"action": "read", "fields": ["mijn_vragen_kanaal"]})


def test_add_page_puts_it_under_the_home_page_and_registers_its_removal(env):
    env.snippet_result = {"present": True, "record": {"app_configs": [["InboxApphook", 3]]}}
    registry = ResourceRegistry("ptest-x", keep=True)
    openinwoner.add_page(env, registry, {"slug": "berichten", "apphook": "InboxApphook"})
    sent = env.snippets[0][2]
    assert [wanted["slug"] for wanted in sent["pages"]] == ["welkom", "berichten"]
    assert sent["author"].endswith("@example.invalid")
    assert registry.cleanup() == ["Open Inwoner page berichten"]


def test_sidenav_items_read_the_menu_data(fake_page):
    data = '[{"label": "Mijn zaken", "href": "/mijn-zaken/", "current": true}]'
    assert openinwoner.sidenav_items(fake_page(texts={"#sidenav-menu-data": data}))[0]["label"] == "Mijn zaken"
    assert openinwoner.sidenav_items(fake_page()) == []


def test_portal_login_hands_the_registration_form_over_first(fake_page, env):
    user, method = LOGINS["inwoner"]
    page = fake_page(landings=[f"{PORTAL}/register/necessary/", f"{PORTAL}/"], texts={BANNER: "Alles weigeren"})
    seen = []
    portal_login(page, env, method, user, "/zaken", registration=lambda form: seen.append(form.url))
    assert seen == [f"{PORTAL}/register/necessary/"]


def test_a_login_on_the_verification_page_marks_the_address_verified_and_goes_on(fake_page, env):
    user, method = LOGINS["bedrijf"]
    verification = f"{PORTAL}/mijn-profiel{openinwoner.EMAIL_VERIFICATION}?next=/zaken"
    page = fake_page(landings=[verification])
    portal_login(page, env, method, user, "/zaken")
    account = {"email": user_email(user.username)}  # an eHerkenning identity has no BSN
    assert env.snippets == [("openinwoner", "oi_account", {"verify": account})]
    assert page.actions[-1] == ("goto", f"{PORTAL}/zaken")


def test_an_inwoners_account_is_found_by_bsn():
    user, _ = LOGINS["inwoner"]
    assert openinwoner.account_lookup(user) == {"bsn": user.attributes["bsn"][0]}


def test_a_login_that_tests_the_verification_stays_on_its_page(fake_page, env):
    user, method = LOGINS["inwoner"]
    page = fake_page(landings=[f"{PORTAL}/mijn-profiel{openinwoner.EMAIL_VERIFICATION}"])
    portal_login(page, env, method, user, "/zaken", verify_email=False)
    assert not env.snippets
    assert openinwoner.EMAIL_VERIFICATION in page.url


def test_follow_verification_link_opens_the_mails_link(fake_page, env):
    page = fake_page()
    openinwoner.follow_verification_link(page, env, '<a href="/mail/verification/?token=a&amp;b=1">Bevestig</a>')
    assert page.actions == [("goto", f"{PORTAL}/mail/verification/?token=a&b=1")]
    with pytest.raises(AssertionError, match=r"no link with ./verification/."):
        openinwoner.follow_verification_link(page, env, "<p>geen link</p>")


def test_forget_zaken_names_a_companys_kvk_number(env):
    user = LOGINS["bedrijf"][0]
    forget_zaken(env, user)
    assert env.snippets[-1][1:] == ("oi_cache", {"identifiers": user.attributes["kvk"]})
