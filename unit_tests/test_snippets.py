"""Unit tests for the Django snippets and how they are run."""

import ast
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

    def save(self) -> None:
        self.saved += 1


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
    assert applied["record"] == {"flag": False, "level": "openbaar", "service": None}
    assert (config.flag, config.level, config.service_id) == (True, "beperkt_openbaar", 7)
    assert run({"action": "status", "configs": WANTED}) == {"present": True}
    # A second apply keeps the first old values.
    assert run({"action": "apply", "configs": WANTED, "record": applied["record"]})["record"] == applied["record"]
    config.level = "geheim"  # changed by someone else since: remove leaves it
    run({"action": "remove", "configs": WANTED, "record": applied["record"]})
    assert (config.flag, config.level, config.service_id) == (False, "geheim", None)


def test_solo_config_reads_fields_and_notes_a_missing_service(solo_config):
    run, config = solo_config
    assert run({"action": "read", "configs": {"fake.models.Config": {"level": None}}}) == {"level": "openbaar"}
    missing = {"fake.models.Config": {"service": {"service": "kvk-api"}}}
    applied = run({"action": "apply", "configs": missing})
    assert applied["notes"] == ["no zgw_consumers Service kvk-api: service stays unlinked"]
    assert applied["record"] == {}
    assert run({"action": "status", "configs": missing}) == {"present": False}
    assert config.service_id is None
