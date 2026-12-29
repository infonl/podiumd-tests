"""Unit tests for the pytest plugin, run in a nested pytest session (pytester)."""

import pytest

from podiumd_tests import pytest_plugin
from podiumd_tests import workloads
from podiumd_tests.bootstrap import runner
from podiumd_tests.bootstrap.runner import Outcome
from podiumd_tests.pytest_plugin import requiring
from podiumd_tests.seed import openzaak as openzaak_seed
from podiumd_tests.seed import zac_zaaktype

pytest_plugins = ["pytester"]

INNER_CONFTEST = """
import subprocess

import pytest

from podiumd_tests.config import parse_profile
from podiumd_tests.environment import Environment
from podiumd_tests.pytest_plugin import ENVIRONMENT_KEY

pytest_plugins = ["podiumd_tests.pytest_plugin"]


def no_cluster(args, _timeout, _stdin=None):
    return subprocess.CompletedProcess(list(args), 1, "", "no cluster")


def pytest_configure(config):
    profile = parse_profile(
        {
            "estate": "podiumd-infra",
            "allowed_tiers": ["smoke"],
            "kube": {"context": "ctx", "namespace": "podiumd"},
            "urls": {"openzaak": "https://openzaak.example.test"},
        },
        name="inner",
    )
    config.stash[ENVIRONMENT_KEY] = Environment(profile, no_cluster, environ={})


def pytest_itemcollected(item):
    if not item.get_closest_marker("source"):
        item.add_marker(pytest.mark.source("podiumd-tests", "inner test of a unit test"))
"""

INNER_TESTS = """
import pytest


@pytest.fixture(scope="module")
def zac_client():
    raise AssertionError("module fixture ran for a skipped test")


@pytest.mark.requires("zac")
def test_needs_zac(zac_client):
    pass


@pytest.mark.requires("openzaak")
def test_needs_openzaak():
    pass


@pytest.mark.requires("cluster")
def test_needs_cluster():
    pass
"""


def test_requires_skips_before_module_fixtures_run(pytester):
    pytester.makeconftest(INNER_CONFTEST)
    pytester.makepyfile(INNER_TESTS)
    # pytest-playwright does not support a nested in-process session; the markers live in pyproject.toml.
    result = pytester.runpytest_inprocess("-rs", "-p", "no:playwright", "-W", "ignore::pytest.PytestUnknownMarkWarning")
    result.assert_outcomes(passed=1, skipped=2)
    result.stdout.fnmatch_lines(["*requires: zac (no URL in profile)*", "*requires: cluster (kube API of context ctx*"])
    result.stdout.no_fnmatch_line("*module fixture ran*")


REACHABILITY_TEST = """

@pytest.mark.reachability
@pytest.mark.requires("openzaak")
def test_answers():
    pass
"""


def test_unreachable_component_skips_its_tests_except_the_reachability_test(pytester):
    pytester.makeconftest(INNER_CONFTEST)
    pytester.makepyfile(INNER_TESTS + REACHABILITY_TEST)
    result = pytester.runpytest_inprocess(
        "-rs",
        "--podiumd-unreachable=openzaak=not reachable: TLS error",
        "-p",
        "no:playwright",
        "-W",
        "ignore::pytest.PytestUnknownMarkWarning",
    )
    result.assert_outcomes(passed=1, skipped=3)
    result.stdout.fnmatch_lines(["*requires: openzaak (not reachable: TLS error)*"])


def test_requiring_builds_a_param_that_requires_its_component():
    param = requiring("kiss", "kiss", "/healthz", test_id="kiss/healthz")
    assert param.values == ("kiss", "/healthz")
    assert param.id == "kiss/healthz"
    assert [(m.name, m.args) for m in param.marks] == [("requires", ("kiss",))]


def test_destructive_tests_share_one_xdist_group(pytester, monkeypatch):
    monkeypatch.setattr(workloads, "wait_for_workloads", lambda *_: [])
    pytester.makeconftest(INNER_CONFTEST)
    pytester.makepyfile(
        """
import pytest


@pytest.mark.destructive
def test_destructive(request):
    assert request.node.get_closest_marker("xdist_group").args == ("destructive",)


def test_other(request):
    assert request.node.get_closest_marker("xdist_group") is None
"""
    )
    result = pytester.runpytest_inprocess("-p", "no:playwright", "-W", "ignore::pytest.PytestUnknownMarkWarning")
    result.assert_outcomes(passed=2)


def test_destructive_test_errors_while_a_workload_is_not_ready(pytester, monkeypatch):
    monkeypatch.setattr(workloads, "wait_for_workloads", lambda *_: ["Deployment/zac 0/1"])
    pytester.makeconftest(INNER_CONFTEST)
    pytester.makepyfile("import pytest\n\n\n@pytest.mark.destructive\ndef test_destructive():\n    pass\n")
    result = pytester.runpytest_inprocess("-p", "no:playwright", "-W", "ignore::pytest.PytestUnknownMarkWarning")
    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines(["*Deployment/zac 0/1*"])


# Inner sessions run in this process, so the plugin's module attributes can be patched from outside.
INNER_ARGS = ("-p", "no:playwright", "-W", "ignore::pytest.PytestUnknownMarkWarning")

REPLICAS_TEST = """
import pytest


def test_multi_pod(several_replicas, request):
    assert request.node.get_closest_marker("destructive") is None
"""


def test_several_replicas_is_destructive_where_the_profile_switches_pods(pytester):
    pytester.makeconftest(INNER_CONFTEST.replace('"urls"', '"settings": {"replicas_command": "replicas"}, "urls"'))
    pytester.makepyfile(REPLICAS_TEST)
    pytester.runpytest_inprocess(*INNER_ARGS, "-m", "not destructive").assert_outcomes(deselected=1)


def test_several_replicas_is_a_no_op_without_replicas_command(pytester):
    pytester.makeconftest(INNER_CONFTEST)
    pytester.makepyfile(REPLICAS_TEST)
    pytester.runpytest_inprocess(*INNER_ARGS, "-m", "not destructive").assert_outcomes(passed=1)


APPS = ("openzaak", "openklant", "objecten", "objecttypen", "opennotificaties", "mailpit", "zac", "openvtb", "kiss")
WRITABLE_CONFTEST = (
    INNER_CONFTEST.replace(
        '"allowed_tiers": ["smoke"]', '"allowed_tiers": ["smoke", "full"], "bootstrap": {"allowed": True}'
    )
    .replace(
        '"urls": {"openzaak": "https://openzaak.example.test"}',
        '"urls": {'
        + ", ".join(f'{a!r}: "https://{a}.example.test"' for a in APPS)
        + '}, "settings": {"productaanvraag_zaaktype": "ZT-PA", "productaanvraag_type": "PT-1"}',
    )
    .replace("environ={}", 'environ={"PODIUMD_TESTS_SECRET_" + k: "s3cr3t" for k in SECRETS}')
    + """
SECRETS = [
    "PTEST_BOOTSTRAP_ZGW_SECRET",
    "PTEST_BOOTSTRAP_ZGW_OPENBAAR_SECRET",
    "PTEST_BOOTSTRAP_ZGW_NOAUTH_SECRET",
    "PTEST_BOOTSTRAP_ZGW_PRODUCTAANVRAAG_SECRET",
    "PTEST_BOOTSTRAP_NRC_SECRET",
    "PTEST_BOOTSTRAP_OBJECTEN_TOKEN",
    "PTEST_BOOTSTRAP_OBJECTTYPEN_TOKEN",
    "PTEST_BOOTSTRAP_OPENKLANT_TOKEN",
    "PTEST_BOOTSTRAP_ADMIN_PASSWORD",
    "PTEST_BOOTSTRAP_OPENVTB_TOKEN",
    "PABC_API_KEY",
]
"""
)


def _check_all(action):
    return lambda _env, steps: [Outcome(s.name, action, "wiring off") for s in steps]


def test_environment_comes_from_the_profile_named_by_option(pytester):
    (pytester.path / "envs").mkdir()
    (pytester.path / "envs" / "x.yaml").write_text(
        "estate: externals\nallowed_tiers: [smoke]\nkube: {context: c, namespace: podiumd}\nurls: {}\n",
        encoding="utf-8",
    )
    pytester.makeconftest('pytest_plugins = ["podiumd_tests.pytest_plugin"]')
    pytester.makepyfile(
        "import pytest\n\n\n@pytest.mark.source('podiumd-tests', 'x')\n"
        "def test_env(podiumd_env):\n    assert podiumd_env.profile.name == 'x'\n"
    )
    envs_dir = f"--podiumd-envs-dir={pytester.path / 'envs'}"
    pytester.runpytest_inprocess(*INNER_ARGS, "--podiumd-env=x", envs_dir).assert_outcomes(passed=1)
    result = pytester.runpytest_inprocess(*INNER_ARGS, envs_dir)
    assert result.ret == 2
    result.stdout.fnmatch_lines(["*no environment: use `podiumd-tests run --env <name>`*"])


def test_api_fixtures_check_their_bootstrap_step_once(pytester, monkeypatch):
    checked = []

    def check(_env, steps):
        checked.extend(s.name for s in steps)
        return [Outcome(s.name, "present") for s in steps]

    monkeypatch.setattr(runner, "check", check)
    pytester.makeconftest(WRITABLE_CONFTEST)
    pytester.makepyfile(
        """
def test_clients(openklant, objecten, objecttypen, openzaak, openzaak_openbaar, openzaak_noauth,
                 openzaak_productaanvraag, opennotificaties, mailpit, zgw_secret, run_tag,
                 openvtb_verzoeken, openvtb_taken, openvtb_berichten, productaanvraagtype, pabc_api_key):
    assert openklant.url("x") == "https://openklant.example.test/klantinteracties/api/v1/x"
    assert [c.url("x") for c in (openvtb_verzoeken, openvtb_taken, openvtb_berichten)] == [
        f"https://openvtb.example.test/{api}/api/v1/x" for api in ("verzoeken", "taken", "berichten")
    ]
    assert (productaanvraagtype, pabc_api_key) == ("PT-1", "s3cr3t")
    assert opennotificaties.url("x") == "https://opennotificaties.example.test/api/v1/x"
    assert zgw_secret == "s3cr3t"
    assert run_tag.startswith("ptest-")


def test_environment_fixtures(podiumd_env, kube, credentials, caps, urls, http):
    assert kube is podiumd_env.kube
    assert credentials is podiumd_env.credentials
    assert "cluster" not in caps.present
    assert urls["mailpit"] == "https://mailpit.example.test"
    assert http.get_adapter("https://mailpit.example.test")


def test_again(openzaak, callback, new_callback):
    assert callback.path != new_callback(answer="refuse").path
"""
    )
    pytester.runpytest_inprocess(*INNER_ARGS, "--podiumd-run-tag=ptest-unit").assert_outcomes(passed=3)
    assert checked.count("openzaak-client") == 1
    assert checked.count("infra-mock-server") == 1
    assert checked.count("openvtb-token") == 1


NEEDS_A_STEP = """
def test_needs(need_bootstrap):
    need_bootstrap("openklant-token")
"""


@pytest.mark.parametrize(
    ("action", "args", "outcome", "message"),
    [
        ("skipped", (), "skipped", "*bootstrap step openklant-token: wiring off*"),
        ("missing", (), "failed", "*bootstrap missing on inner (openklant-token): run `podiumd-tests*"),
        ("missing", ("--auto-bootstrap",), "failed", "*--auto-bootstrap refused: inner is smoke-only*"),
    ],
)
def test_need_bootstrap_skips_or_fails_on_absent_steps(pytester, monkeypatch, action, args, outcome, message):
    monkeypatch.setattr(runner, "check", _check_all(action))
    pytester.makeconftest(INNER_CONFTEST)
    pytester.makepyfile(NEEDS_A_STEP)
    result = pytester.runpytest_inprocess(*INNER_ARGS, "-rsf", *args)
    result.assert_outcomes(**{outcome: 1})
    result.stdout.fnmatch_lines([message])


READS_A_STORED_VALUE = """
def test_reads(podiumd_env):
    podiumd_env.credentials.get("ptest_bootstrap_openklant_token")
"""


@pytest.mark.parametrize(
    ("action", "outcome", "message"),
    [
        ("skipped", "skipped", "*bootstrap step openklant-token: wiring off*"),
        ("missing", "failed", "*bootstrap missing on inner (openklant-token): run `podiumd-tests*"),
    ],
)
def test_a_missing_bootstrap_credential_gets_its_steps_verdict(pytester, monkeypatch, action, outcome, message):
    monkeypatch.setattr(runner, "check", _check_all(action))
    pytester.makeconftest(INNER_CONFTEST)
    pytester.makepyfile(READS_A_STORED_VALUE)
    result = pytester.runpytest_inprocess(*INNER_ARGS, "-rsf")
    result.assert_outcomes(**{outcome: 1})
    result.stdout.fnmatch_lines([message])


@pytest.mark.parametrize(("created", "outcome"), [("created", "passed"), ("failed", "failed")])
def test_auto_bootstrap_applies_the_missing_steps(pytester, monkeypatch, created, outcome):
    monkeypatch.setattr(runner, "check", _check_all("missing"))
    monkeypatch.setattr(runner, "bootstrap", lambda _env, steps: [Outcome(s.name, created, "403") for s in steps])
    pytester.makeconftest(WRITABLE_CONFTEST)
    pytester.makepyfile(NEEDS_A_STEP)
    result = pytester.runpytest_inprocess(*INNER_ARGS, "-rf", "--auto-bootstrap")
    result.assert_outcomes(**{outcome: 1})
    if outcome == "failed":
        result.stdout.fnmatch_lines(["*--auto-bootstrap: openklant-token failed: 403*"])


def test_need_bootstrap_fails_on_an_unknown_step(pytester):
    pytester.makeconftest(INNER_CONFTEST)
    pytester.makepyfile("def test_needs(need_bootstrap):\n    need_bootstrap('nope')\n")
    result = pytester.runpytest_inprocess(*INNER_ARGS, "-rf")
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*unknown bootstrap steps: nope*"])


def test_profile_settings_fixtures_skip_without_their_setting(pytester):
    pytester.makeconftest(INNER_CONFTEST)
    pytester.makepyfile(
        """
def test_type(productaanvraagtype):
    pass


def test_key(pabc_api_key):
    pass
"""
    )
    result = pytester.runpytest_inprocess(*INNER_ARGS, "-rs")
    result.assert_outcomes(skipped=2)
    result.stdout.fnmatch_lines(
        ["*profile inner has no settings.productaanvraag_type*", "*no secret pabc_api_key in the profile*"]
    )


def test_keep_data_leaves_registered_resources_behind(pytester):
    pytester.makeconftest(INNER_CONFTEST)
    pytester.makepyfile(
        """
def test_create(registry):
    registry.add("zaak Z1", lambda: (_ for _ in ()).throw(AssertionError("deleted")))
"""
    )
    result = pytester.runpytest_inprocess(*INNER_ARGS, "-s", "--keep-data")
    result.assert_outcomes(passed=1)
    result.stdout.fnmatch_lines(["*--keep-data: left behind zaak Z1*"])


def test_a_non_strict_xpass_is_recorded_as_a_junit_property(pytester):
    pytester.makeconftest(INNER_CONFTEST)
    pytester.makepyfile(
        """
import pytest


@pytest.mark.xfail(reason="known defect ZAC-1")
def test_fixed():
    pass
"""
    )
    junit = pytester.path / "junit.xml"
    pytester.runpytest_inprocess(*INNER_ARGS, f"--junitxml={junit}")
    assert '<property name="xpass" value="known defect ZAC-1"' in junit.read_text(encoding="utf-8")


def _fake_zac_and_open_zaak(monkeypatch):
    """Replace the ZAC and Open Zaak calls of the fixtures; the list collects the deleted zaak URLs."""
    deleted = []
    monkeypatch.setattr(runner, "check", lambda _env, steps: [Outcome(s.name, "present") for s in steps])
    fakes = {
        "zac_session": lambda _env, user, password: f"{user}:{password}",
        "is_confirmation_on": lambda _zac, _url, _zaaktype: False,
        "versioned_objecttype_url": lambda _env, _objecttypen, name: f"objecttype {name}",
        "zaaktype_parts": lambda _client, zaaktype: f"parts of {zaaktype['url']}",
        "create_zaak": lambda _zac, _url, _parameters, **fields: {"uuid": "u1", "identificatie": "ZAAK-1", **fields},
        "clean_up_zaak": lambda _zac, _url, client, _registry, zaak: deleted.append(
            client.url(f"zaken/{zaak['uuid']}")
        ),
        "user_groups": lambda _zac, _url: ["beheerders"],
        "published_zaaktype": lambda _openzaak, identificatie, _step: (
            {"url": "zt/zt-b", "omschrijving": "b"} if identificatie.endswith("bpmn") else {"url": "zt-1"}
        ),
        "challenge_session": lambda _env, url, user, password: (url, user, password),
    }
    for name, fake in fakes.items():
        # The plugin calls Open Zaak's seed helpers through their module.
        owner = openzaak_seed if name in {"zaaktype_parts", "published_zaaktype"} else pytest_plugin
        monkeypatch.setattr(owner, name, fake)
    monkeypatch.setattr(
        zac_zaaktype, "user_session", lambda env, user: f"{user.username}:{env.credentials.get(user.store_key)}"
    )
    monkeypatch.setattr(
        "podiumd_tests.zac.zaakafhandelparameters", lambda _zac, _url, zaaktype: [{"zaaktype": zaaktype}]
    )
    return deleted


def test_zac_and_zaaktype_fixtures(pytester, monkeypatch, fake_http):
    fake_http({"/catalogi/api/v1/zaaktypen": (200, {"results": [{"url": "zt-1"}], "next": None})})
    deleted = _fake_zac_and_open_zaak(monkeypatch)
    monkeypatch.setattr("podiumd_tests.seed.catalogi.component_versions", lambda _env, _components: {"zac": (5, 13, 0)})
    pytester.makeconftest(WRITABLE_CONFTEST)
    pytester.makepyfile(
        """
def test_fixtures(zac, zac_parameters, zac_zaak, parts, productaanvraag_objecttype, zac_group, bpmn_zaak):
    assert zac == "ptest-bootstrap-admin:s3cr3t"
    assert zac_group == "beheerders"
    assert bpmn_zaak["omschrijving"] == "ptest-unit-bpmn"
    assert zac_parameters == {"zaaktype": "ZT-PA"}
    assert zac_zaak(toelichting="t")["omschrijving"] == "ptest-unit-zac-zaak"
    assert parts == "parts of zt-1"
    assert productaanvraag_objecttype.startswith("objecttype ")


def test_confirmation(ontvangstbevestiging):
    pass


def test_kiss(kiss_session):
    from podiumd_tests.bootstrap.steps import ADMIN

    assert kiss_session(ADMIN) == ("https://kiss.example.test", "ptest-bootstrap-admin", "s3cr3t")
"""
    )
    result = pytester.runpytest_inprocess(*INNER_ARGS, "-rs", "--podiumd-run-tag=ptest-unit")
    result.assert_outcomes(passed=2, skipped=1)
    result.stdout.fnmatch_lines(["*ZAC sends no ontvangstbevestiging for ZT-PA*"])
    assert deleted == [
        "https://openzaak.example.test/zaken/u1",
        "https://openzaak.example.test/zaken/u1",
    ]


def test_bpmn_parameters_skip_on_zac_5_14_without_zac_catalogus_writes(pytester, monkeypatch, fake_http):
    fake_http({"/catalogi/api/v1/zaaktypen": (200, {"results": [{"url": "zt-1"}], "next": None})})
    _fake_zac_and_open_zaak(monkeypatch)
    monkeypatch.setattr("podiumd_tests.seed.catalogi.component_versions", lambda _env, _components: {"zac": (5, 14, 0)})
    pytester.makeconftest(WRITABLE_CONFTEST)
    pytester.makepyfile("def test_parameters(bpmn_parameters):\n    pass\n")
    result = pytester.runpytest_inprocess(*INNER_ARGS, "-rs", "--podiumd-run-tag=ptest-unit")
    result.assert_outcomes(skipped=1)
    result.stdout.fnmatch_lines(["*ZAC 5.14.0 starts zaken only of zaaktypen in its own catalogus*"])


def test_zac_parameters_skip_without_parameters_in_zac(pytester, monkeypatch):
    monkeypatch.setattr(runner, "check", lambda _env, steps: [Outcome(s.name, "present") for s in steps])
    monkeypatch.setattr(zac_zaaktype, "user_session", lambda _env, _user: None)
    monkeypatch.setattr("podiumd_tests.zac.zaakafhandelparameters", lambda _zac, _url, _zaaktype: [])
    pytester.makeconftest(WRITABLE_CONFTEST)
    pytester.makepyfile("def test_parameters(zac_parameters):\n    pass\n")
    result = pytester.runpytest_inprocess(*INNER_ARGS, "-rs")
    result.assert_outcomes(skipped=1)
    result.stdout.fnmatch_lines(["*ZAC has no zaakafhandelparameters for ZT-PA*"])


def test_tests_without_a_valid_source_stop_the_run(pytester):
    pytester.makeconftest(INNER_CONFTEST)
    pytester.makepyfile(
        """
import pytest


@pytest.mark.source("somewhere", "a reason")
def test_unknown_origin():
    pass
"""
    )
    result = pytester.runpytest_inprocess(*INNER_ARGS)
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*source origin 'somewhere' starts with none of TA, MK*"])


AS_XDIST_WORKER = """

@pytest.hookimpl(tryfirst=True)
def pytest_sessionstart(session):
    session.config.workerinput = {}
"""


def test_a_malformed_scenario_errors_its_test_in_an_xdist_worker(pytester):
    pytester.makeconftest(f"{INNER_CONFTEST}{AS_XDIST_WORKER}")
    pytester.makepyfile(
        """
import pytest


@pytest.mark.scenario(\"\"\"
    Given a test
    Then its scenario is fine
      and this line is not
\"\"\")
def test_bad():
    pass


def test_good():
    pass
"""
    )
    result = pytester.runpytest_inprocess(*INNER_ARGS)
    result.assert_outcomes(errors=1, passed=1)
    result.stdout.fnmatch_lines(["*scenario line starts with none of*'and this line is not'*"])


def test_sources_become_junit_properties(pytester):
    pytester.makeconftest(INNER_CONFTEST)
    pytester.makepyfile(
        """
import pytest

pytestmark = pytest.mark.source("TA regression/1-x.spec.ts", "the module's reason")


@pytest.mark.source("ZAC features/1-login.feature", "the test's reason")
def test_sourced(request):
    assert [v for k, v in request.node.user_properties if k == "source"] == [
        "ZAC features/1-login.feature: the test's reason",
        "TA regression/1-x.spec.ts: the module's reason",
    ]
"""
    )
    pytester.runpytest_inprocess(*INNER_ARGS).assert_outcomes(passed=1)


def test_scenarios_become_junit_properties_and_malformed_ones_stop_the_run(pytester):
    pytester.makeconftest(INNER_CONFTEST)
    pytester.makepyfile(
        r"""
import pytest


@pytest.mark.source("podiumd-tests", "why")
@pytest.mark.scenario('''
    Given a zaak
    When it is read
    Then it answers
''')
def test_told(request):
    assert dict(request.node.user_properties)["scenario"] == "Given a zaak\nWhen it is read\nThen it answers"
"""
    )
    pytester.runpytest_inprocess(*INNER_ARGS).assert_outcomes(passed=1)
    pytester.makepyfile(
        """
import pytest


@pytest.mark.source("podiumd-tests", "why")
@pytest.mark.scenario("Given a zaak")
def test_untold():
    pass
"""
    )
    result = pytester.runpytest_inprocess(*INNER_ARGS)
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*scenario has no Then*"])


def test_public_url_skips_a_component_the_profile_reaches_in_the_cluster(env_factory, profile_factory):
    gateway = "http://frankgateway-outway.podiumd.svc.cluster.local:9080"
    env = env_factory(profile_factory(urls={"zac": "https://zac.example.test", "frankgateway": gateway}))
    urls = {"zac": "https://zac.example.test", "frankgateway": "http://127.0.0.1:41235"}
    assert pytest_plugin.public_url(env, urls, "zac") == "https://zac.example.test"
    with pytest.raises(pytest.skip.Exception, match="frankgateway has no public host in this profile"):
        pytest_plugin.public_url(env, urls, "frankgateway")


def test_progress_file_counts_the_tests_of_all_xdist_workers(pytester):
    pytester.makeconftest(INNER_CONFTEST)
    pytester.makepyfile(test_two="def test_one():\n    pass\n\n\ndef test_two():\n    pass\n")
    path = pytester.path / "progress.log"

    pytester.runpytest_inprocess(*INNER_ARGS, "-n", "2", f"--podiumd-progress={path}").assert_outcomes(passed=2)

    fields = [line.split(" ")[1:4] for line in path.read_text(encoding="utf-8").splitlines()]
    assert fields[0] == ["collected", "2", "tests"]
    assert [f[:2] for f in fields[1:]] == [["1/2", "passed"], ["2/2", "passed"]]
    assert sorted(f[2] for f in fields[1:]) == ["test_two.py::test_one", "test_two.py::test_two"]


def test_check_env_becomes_junit_properties_and_a_malformed_one_stops_the_run(pytester):
    pytester.makeconftest(INNER_CONFTEST)
    pytester.makepyfile(
        """
import pytest

pytestmark = pytest.mark.check_env("platform", "redeploy")


@pytest.mark.check_env("wiring", "fix the Service", blocks=True)
def test_checked(request):
    assert [p for p in request.node.user_properties if p[0] in {"check_env", "fix", "blocks"}] == [
        ("check_env", "wiring"),
        ("fix", "fix the Service"),
        ("blocks", "true"),
    ]


def test_unchecked():
    pass
"""
    )
    pytester.runpytest_inprocess(*INNER_ARGS, "-m", "check_env").assert_outcomes(passed=2)
    pytester.makepyfile(
        """
import pytest


@pytest.mark.check_env("elsewhere", "fix")
def test_unknown_group():
    pass


@pytest.mark.check_env("platform", "fix")
def test_seeded(need_bootstrap):
    pass
"""
    )
    result = pytester.runpytest_inprocess(*INNER_ARGS)
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(
        [
            "*test_unknown_group: check_env needs a group of platform, *",
            "*test_seeded: check_env test needs bootstrap (fixture need_bootstrap)",
        ]
    )


def test_component_option_runs_only_the_tests_requiring_it(pytester):
    (pytester.path / "envs").mkdir()
    (pytester.path / "envs" / "x.yaml").write_text(
        "estate: externals\nallowed_tiers: [smoke]\nkube: {context: c, namespace: podiumd}\nurls: {}\n",
        encoding="utf-8",
    )
    pytester.makeconftest('pytest_plugins = ["podiumd_tests.pytest_plugin"]')
    pytester.makepyfile(
        "import pytest\n\n\n@pytest.mark.source('podiumd-tests', 'x')\n"
        "def test_none():\n    pass\n\n\n@pytest.mark.source('podiumd-tests', 'x')\n"
        "@pytest.mark.requires('omc')\ndef test_omc():\n    pass\n"
    )
    args = (*INNER_ARGS, "--podiumd-env=x", f"--podiumd-envs-dir={pytester.path / 'envs'}", "--collect-only", "-q")
    pytester.runpytest_inprocess(*args, "--component=omc").stdout.fnmatch_lines(["*::test_omc", "*1 deselected*"])


def test_report_property_lands_in_the_junit_report_without_a_warning(pytester):
    (pytester.path / "envs").mkdir()
    (pytester.path / "envs" / "x.yaml").write_text(
        "estate: externals\nallowed_tiers: [smoke]\nkube: {context: c, namespace: podiumd}\nurls: {}\n",
        encoding="utf-8",
    )
    pytester.makeconftest('pytest_plugins = ["podiumd_tests.pytest_plugin"]')
    pytester.makepyfile(
        "import pytest\n\n\n@pytest.mark.source('podiumd-tests', 'x')\n"
        "def test_x(report_property):\n    report_property('report', 'hello')\n"
    )
    junit = pytester.path / "junit.xml"
    envs = ("--podiumd-env=x", f"--podiumd-envs-dir={pytester.path / 'envs'}")
    result = pytester.runpytest_inprocess(*INNER_ARGS, *envs, f"--junitxml={junit}")
    result.assert_outcomes(passed=1)
    assert "incompatible with junit_family" not in result.stdout.str()
    assert '<property name="report" value="hello"' in junit.read_text(encoding="utf-8")
