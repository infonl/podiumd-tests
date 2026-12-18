"""Unit tests for the Django snippets and how they are run."""

import ast
import datetime as dt
import json
import sys
import types

from importlib import resources
from typing import final

import pytest

from podiumd_tests.django_snippets import run_snippet
from podiumd_tests.django_snippets import run_snippets
from podiumd_tests.django_snippets import snippet_source
from podiumd_tests.kube import Kube

SNIPPETS = sorted(
    p.name.removesuffix(".py")
    for p in resources.files("podiumd_tests.snippets").iterdir()
    if p.name.endswith(".py") and not p.name.startswith("_")
)


@pytest.mark.parametrize("name", SNIPPETS)
def test_snippet_compiles_and_defines_run(name):
    tree = ast.parse(snippet_source(name))
    functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    assert "run" in functions
    # One parameter, the params dict; _params in a snippet that reads none.
    assert [a.arg for a in functions["run"].args.args] in (["params"], ["_params"])


def test_snippet_source_puts_its_includes_first():
    source = snippet_source("token_auth")
    assert source.index("def objecttype_models") < source.index("def run")


def test_run_snippet_sends_code_and_params_over_stdin(fake_runner):
    fake_runner.answers["exec -i deploy/openzaak"] = (0, 'chatter\nPTEST_VALUE={"ok": true}\n')
    result = run_snippet(Kube("ctx", "ns", fake_runner), "openzaak", "jwt_secret", {"client_id": "s3cret-client"})
    assert result == {"ok": True}
    assert "s3cret-client" not in " ".join(fake_runner.calls[0])
    code = fake_runner.stdins[0]
    assert "def run(params)" in code
    compile(code, "<snippet>", "exec")
    assert json.dumps({"client_id": "s3cret-client"}) in code


type _Call = tuple[str, dict[str, object]]


def test_run_snippets_runs_them_in_order_in_one_shell(fake_runner):
    fake_runner.answers["exec -i deploy/openzaak"] = (0, "chatter\nPTEST_VALUE=1\nPTEST_VALUE=[2]\n")
    calls: list[_Call] = [
        ("jwt_secret", {"client_id": "a"}),
        ("token_auth", {"identifier": "b"}),
    ]
    assert run_snippets(Kube("ctx", "ns", fake_runner), "openzaak", calls) == [1, [2]]
    assert len(fake_runner.calls) == 1
    code = fake_runner.stdins[0]
    compile(code, "<snippets>", "exec")
    assert code.index("snippets/jwt_secret.py") < code.index("snippets/token_auth.py")


def test_action_ensure_wraps_the_snippets_run(fake_runner):
    fake_runner.answers["exec -i deploy/openzaak"] = (0, 'PTEST_VALUE={"created": false}\n')
    kube = Kube("ctx", "ns", fake_runner)
    assert run_snippet(kube, "openzaak", "token_auth", {"action": "ensure", "stored": True}) == {"created": False}
    run_snippet(kube, "openzaak", "token_auth", {"action": "status"})
    ensure, status = fake_runner.stdins
    assert ensure.index("def run(params)") < ensure.index("_step_run = run")
    assert "_step_run" not in status


@final
class _Config:
    """A django-solo model's one row."""

    def __init__(self, **fields: object) -> None:
        self.__dict__.update(fields)
        self.saved = 0
        self.saved_fields: list[list[str] | None] = []

    def save(self, update_fields: list[str] | None = None) -> None:
        self.saved += 1
        self.saved_fields.append(update_fields)


def _services(**pks: int) -> types.SimpleNamespace:
    """zgw_consumers' Service.objects, with these slugs."""

    def found(slug: str) -> types.SimpleNamespace:
        pk = pks.get(slug)
        return types.SimpleNamespace(first=lambda: None if pk is None else types.SimpleNamespace(pk=pk))

    return types.SimpleNamespace(filter=found)


@pytest.fixture(name="solo_config")
def fixture_solo_config(monkeypatch):
    """Snippet solo_config's run, over a fake model fake.models.Config and Service brp-api (pk 7)."""
    config = _Config(flag=False, level="openbaar", service_id=None)
    models = types.SimpleNamespace(Config=types.SimpleNamespace(get_solo=lambda: config))
    consumers = types.SimpleNamespace(Service=types.SimpleNamespace(objects=_services(brp_api=7)))
    monkeypatch.setitem(sys.modules, "fake.models", models)
    monkeypatch.setitem(sys.modules, "zgw_consumers.models", consumers)
    namespace: dict[str, object] = {}
    exec(compile(snippet_source("solo_config"), "solo_config", "exec"), namespace)  # noqa: S102  # pylint: disable=exec-used  # as the Django shell runs it
    return namespace["run"], config


WANTED = {"fake.models.Config": {"flag": True, "level": "beperkt_openbaar", "service": {"service": "brp_api"}}}


def test_solo_config_records_old_values_and_restores_them(solo_config):
    run, config = solo_config
    assert run({"action": "status", "configs": WANTED}) == {"present": False}
    applied = run({"action": "apply", "configs": WANTED})
    assert applied["record"] == {
        "old": {"flag": False, "level": "openbaar", "service": None},
        "applied": {"flag": True, "level": "beperkt_openbaar", "service": 7},
    }
    assert (config.flag, config.level, config.service_id) == (True, "beperkt_openbaar", 7)
    assert run({"action": "status", "configs": WANTED}) == {"present": True}
    # A second apply keeps the first old values.
    assert run({"action": "apply", "configs": WANTED, "record": applied["record"]})["record"] == applied["record"]
    config.level = "geheim"  # changed by someone else since: remove leaves it
    run({"action": "remove", "configs": WANTED, "record": applied["record"]})
    assert (config.flag, config.level, config.service_id) == (False, "geheim", None)


def test_solo_config_moves_fields_to_changed_wanted_values_and_keeps_the_first_old_ones(solo_config):
    run, config = solo_config
    first = run({"action": "apply", "configs": WANTED})["record"]
    changed = {"fake.models.Config": {"flag": False, "level": "openbaar"}}
    assert run({"action": "status", "configs": changed}) == {"present": False}
    record = run({"action": "apply", "configs": changed, "record": first})["record"]
    assert record["old"] == first["old"]
    assert (config.flag, config.level) == (False, "openbaar")


def test_solo_config_remove_compares_with_the_applied_value_not_the_wanted_one(solo_config):
    run, config = solo_config
    record = run({"action": "apply", "configs": {"fake.models.Config": {"level": "geheim"}}})["record"]
    # The profile setting behind the wanted value changed between apply and remove.
    run({"action": "remove", "configs": {"fake.models.Config": {"level": "intern"}}, "record": record})
    assert config.level == "openbaar"


def test_solo_config_restores_a_record_without_applied_values_unconditionally(solo_config):
    run, config = solo_config
    config.level = "geheim"
    run({"action": "remove", "configs": {"fake.models.Config": {"level": "intern"}}, "record": {"level": "openbaar"}})
    assert config.level == "openbaar"


def test_solo_config_writes_only_the_fields_it_changes(solo_config):
    run, config = solo_config
    only_flag = {"fake.models.Config": {"flag": True}}
    record = run({"action": "apply", "configs": only_flag})["record"]
    run({"action": "apply", "configs": only_flag, "record": record})  # nothing left to change: no save
    run({"action": "remove", "configs": only_flag, "record": record})
    assert config.saved_fields == [["flag"], ["flag"]]
    assert config.flag is False


def test_solo_config_reads_fields_and_notes_a_missing_service(solo_config):
    run, config = solo_config
    assert run({"action": "read", "configs": {"fake.models.Config": {"level": None}}}) == {"level": "openbaar"}
    missing = {"fake.models.Config": {"service": {"service": "kvk-api"}}}
    applied = run({"action": "apply", "configs": missing})
    assert applied["notes"] == ["no zgw_consumers Service kvk-api: service stays unlinked"]
    assert applied["record"] == {"old": {}, "applied": {}}
    assert run({"action": "status", "configs": missing}) == {"present": False}
    assert config.service_id is None


CMS_AUTHOR = "ptest-bootstrap-cms@example.invalid"


@final
class _Page:
    """A CMS page: its tree position, whether its contents are in the navigation, and their author."""

    def __init__(
        self,
        pk: int,
        parent_id: int | None,
        *,
        is_home: bool = False,
        in_navigation: bool = True,
        created_by: str = CMS_AUTHOR,
    ) -> None:
        self.pk = pk
        self.parent_id = parent_id
        self.is_home = is_home
        self.in_navigation = in_navigation
        self.created_by = created_by

    def move_page(self, target: "_Page", position: str) -> None:
        assert position == "last-child"
        self.parent_id = target.pk

    def refresh_from_db(self) -> None:
        """Nothing is stored."""


@final
class _Contents:
    """PageContent.admin_manager.filter(page=...): the page's contents, all in or all out of the navigation."""

    def __init__(self, page: _Page, **lookups: object) -> None:
        self._page = page
        self._lookups = lookups

    def filter(self, **lookups: object) -> "_Contents":
        return _Contents(self._page, **{**self._lookups, **lookups})

    def exists(self) -> bool:  # noqa: FNE005  # Django QuerySet method
        return all(getattr(self._page, field) == value for field, value in self._lookups.items() if field != "page")

    def update(self, **fields: bool) -> None:
        self._page.in_navigation = fields["in_navigation"]


@pytest.fixture(name="cms_pages")
def fixture_cms_pages(monkeypatch):
    """Snippet oi_cms_pages' namespace, over fake cms.models.PageContent."""
    content = types.SimpleNamespace(admin_manager=types.SimpleNamespace(filter=_Contents))
    monkeypatch.setitem(sys.modules, "cms", types.ModuleType("cms"))
    monkeypatch.setitem(sys.modules, "cms.models", types.SimpleNamespace(PageContent=content))
    namespace: dict[str, object] = {}
    exec(compile(snippet_source("oi_cms_pages"), "oi_cms_pages", "exec"), namespace)  # noqa: S102  # pylint: disable=exec-used  # as the Django shell runs it
    return namespace


HOME_PAGE: dict[str, object] = {"slug": "home", "home": True}
ZAKEN_PAGE: dict[str, object] = {"slug": "zaken"}


def test_cms_pages_at_the_root_or_out_of_the_navigation_are_not_in_place_and_apply_moves_them(cms_pages):
    home = _Page(1, None, is_home=True, in_navigation=False)
    zaken = _Page(2, None)
    existing = {"home": home, "zaken": zaken}
    in_place = cms_pages["_in_place"]
    assert not in_place(HOME_PAGE, home, home, CMS_AUTHOR)
    assert not in_place(ZAKEN_PAGE, zaken, home, CMS_AUTHOR)
    config = types.SimpleNamespace(register_contact_email="kcc@example.invalid")
    cms_pages["_apply"]({"pages": [HOME_PAGE, ZAKEN_PAGE], "author": CMS_AUTHOR}, existing, [], config, {})
    assert (home.in_navigation, zaken.parent_id, zaken.in_navigation) == (True, 1, True)
    assert in_place(HOME_PAGE, home, home, CMS_AUTHOR)
    assert in_place(ZAKEN_PAGE, zaken, home, CMS_AUTHOR)


def test_cms_pages_of_the_environment_are_in_place_and_apply_leaves_them_as_they_are(cms_pages):
    home = _Page(1, None, is_home=True, created_by="owner")
    zaken = _Page(2, None, in_navigation=False, created_by="owner")
    assert cms_pages["_in_place"](ZAKEN_PAGE, zaken, home, CMS_AUTHOR)
    config = types.SimpleNamespace(register_contact_email="kcc@example.invalid")
    params = {"pages": [HOME_PAGE, ZAKEN_PAGE], "author": CMS_AUTHOR}
    cms_pages["_apply"](params, {"home": home, "zaken": zaken}, [], config, {})
    assert (zaken.parent_id, zaken.in_navigation) == (None, False)


@pytest.fixture(name="oidc_mock")
def fixture_oidc_mock():
    """Snippet oidc_mock's namespace."""
    namespace: dict[str, object] = {}
    exec(compile(snippet_source("oidc_mock"), "oidc_mock", "exec"), namespace)  # noqa: S102  # pylint: disable=exec-used  # as the Django shell runs it
    return namespace


OIDC_ENDPOINT = "https://keycloak.example.invalid/realms/podiumd/protocol/openid-connect"
OIDC_WANTED = {"provider": "ptest-bootstrap-eidas", "scopes": ["openid"], "options": {"loa_settings": {"default": ""}}}


def _oidc_client(**changes: object) -> types.SimpleNamespace:
    """An OIDCClient as snippet oidc_mock applies OIDC_WANTED, with changes."""
    provider = types.SimpleNamespace(
        identifier="ptest-bootstrap-eidas", oidc_op_token_endpoint=f"{OIDC_ENDPOINT}/token"
    )
    fields: dict[str, object] = {
        "enabled": True,
        "oidc_rp_client_id": "openinwoner",
        "oidc_provider": provider,
        "oidc_rp_scopes_list": ["openid"],
        "options": {"loa_settings": {"default": ""}, "identity_settings": {}},
    }
    return types.SimpleNamespace(**{**fields, **changes})


@pytest.mark.parametrize(
    ("changes", "present"),
    [
        ({}, True),
        ({"enabled": False}, False),
        ({"enabled": False, "wanted": {**OIDC_WANTED, "enabled": False}}, True),
        ({"wanted": {**OIDC_WANTED, "enabled": False}}, False),
        ({"oidc_provider": None}, False),
        ({"oidc_provider": types.SimpleNamespace(identifier="other")}, False),
        ({"oidc_rp_scopes_list": ["openid", "email"]}, False),
        ({"options": {"identity_settings": {}}}, False),
        ({"options": {"loa_settings": {"default": "x"}}}, False),
    ],
    ids=[
        "applied",
        "disabled",
        "disabled-as-wanted",
        "enabled-unwanted",
        "no-provider",
        "other-provider",
        "other-scopes",
        "no-loa",
        "other-loa",
    ],
)
def test_oidc_mock_client_is_present_only_with_the_wanted_provider_scopes_and_options(oidc_mock, changes, present):
    params = {"endpoint": OIDC_ENDPOINT, "client_id": "openinwoner"}
    wanted = changes.pop("wanted", OIDC_WANTED)
    assert oidc_mock["_client_present"](params, _oidc_client(**changes), wanted) is present


def test_oidc_mock_counts_a_client_enabled_only_with_a_provider(oidc_mock):
    clients = {
        "oidc-digid": types.SimpleNamespace(
            enabled=True, oidc_provider=types.SimpleNamespace(oidc_op_authorization_endpoint="https://b/auth")
        ),
        "oidc-eherkenning": types.SimpleNamespace(enabled=True, oidc_provider=None),
        "oidc-eidas": types.SimpleNamespace(enabled=False, oidc_provider=types.SimpleNamespace()),
    }
    assert oidc_mock["_enabled"](clients) == {"oidc-digid": "https://b/auth", "oidc-eherkenning": "", "oidc-eidas": ""}


@pytest.fixture(name="zgw_services_snippet")
def fixture_zgw_services_snippet():
    """Snippet zgw_services' namespace."""
    namespace: dict[str, object] = {}
    exec(compile(snippet_source("zgw_services"), "zgw_services", "exec"), namespace)  # noqa: S102  # pylint: disable=exec-used  # as the Django shell runs it
    return namespace


@pytest.mark.parametrize("field", ["expiry_date", "not_valid_after"])
def test_zgw_services_reads_a_certificate_end_of_either_certmanager_version(zgw_services_snippet, field):
    end = dt.datetime(2027, 1, 2, tzinfo=dt.UTC)
    assert zgw_services_snippet["_not_after"](types.SimpleNamespace(**{field: end})) == end
