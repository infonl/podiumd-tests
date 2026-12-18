"""Unit tests for the podiumd-tests command."""

import argparse
import json
import os

from contextlib import contextmanager
from dataclasses import dataclass
from dataclasses import field
from pathlib import Path

import pytest
import yaml

from podiumd_tests import cli
from podiumd_tests import discovery
from podiumd_tests import doctor
from podiumd_tests import estate_profile
from podiumd_tests import estate_settings
from podiumd_tests import lock
from podiumd_tests import valid_results
from podiumd_tests import workloads
from podiumd_tests.bootstrap import runner
from podiumd_tests.bootstrap.runner import Outcome
from podiumd_tests.capabilities import CLUSTER
from podiumd_tests.capabilities import Capabilities
from podiumd_tests.config import ProfileError
from podiumd_tests.doctor import Check
from podiumd_tests.kube import Kube
from podiumd_tests.lock import LockBusyError
from podiumd_tests.process import ProcessError
from podiumd_tests.responses import UnexpectedStatusError
from podiumd_tests.seed import volume
from podiumd_tests.selection import default_workers
from podiumd_tests.selection import pytest_selection
from podiumd_tests.sweep import Swept
from podiumd_tests.tiers import CHECK_ENV
from podiumd_tests.tiers import TIERS


def test_run_refuses_a_tier_the_profile_does_not_allow(tmp_path, capsys):
    (tmp_path / "e.yaml").write_text(
        "estate: externals\nallowed_tiers: [smoke]\nkube: {context: c, namespace: podiumd}\nurls: {}\n"
    )
    code = cli.main(["--envs-dir", str(tmp_path), "run", "--env", "e", "--tier", "full"])
    assert code == cli.EXIT_NOT_ALLOWED
    assert "not allowed for e" in capsys.readouterr().err


def test_profile_errors_exit_with_config_code(tmp_path, capsys):
    code = cli.main(["--envs-dir", str(tmp_path), "doctor", "--env", "missing"])
    assert code == cli.EXIT_CONFIG
    assert "profile error" in capsys.readouterr().err


def test_env_list(capsys):
    assert cli.main(["env", "list"]) == cli.EXIT_OK
    listed = capsys.readouterr().out
    assert "minikube" in listed
    assert "smoke, core, full, perf, chaos; mock server; wiring on; bootstrap allowed" in listed


def test_unknown_bootstrap_step_is_a_profile_error():
    with pytest.raises(ProfileError, match="unknown bootstrap steps: nope"):
        cli.selected_steps(["nope"])
    assert [s.name for s in cli.selected_steps(["openklant-token"])] == ["openklant-token"]


def test_long_k_expression_is_no_path(tmp_path, profile_factory):
    expression = " or ".join(f"test_number_{n}" for n in range(40))
    args = argparse.Namespace(keep_data=False, envs_dir="envs", pytest_args=["-k", expression])
    selection = pytest_selection(profile_factory(), "smoke", "2610071230a3f1", tmp_path / "junit.xml", args)
    assert expression in selection


def test_run_keeps_screenshots_of_failed_browser_tests_but_no_traces(tmp_path, profile_factory):
    args = argparse.Namespace(keep_data=False, envs_dir="envs", pytest_args=[])
    selection = pytest_selection(profile_factory(), "smoke", "2610071230a3f1", tmp_path / "junit.xml", args)
    assert f"--output={tmp_path / 'artifacts'}" in selection
    assert "--screenshot=only-on-failure" in selection
    assert not any(a.startswith("--tracing") for a in selection)
    assert f"--html={tmp_path / 'report.html'}" in selection
    assert "--podiumd-envs-dir=envs" in selection


@pytest.mark.parametrize(
    ("tier", "settings", "workers"),
    [
        ("full", {}, "8"),
        ("full", {"pytest_workers": "2"}, "2"),
        ("full", {"pytest_workers": "1"}, None),
        ("smoke", {}, "8"),
        ("smoke", {"pytest_workers": "1"}, None),
    ],
)
def test_parallel_tiers_run_on_xdist_workers(tmp_path, profile_factory, monkeypatch, tier, settings, workers):
    monkeypatch.setattr(os, "cpu_count", lambda: 24)
    args = cli.build_parser().parse_args(["run", "--env", "x", "--tier", tier])
    selection = pytest_selection(profile_factory(settings=settings), tier, "2610071230a3f1", tmp_path / "j.xml", args)
    found = selection[selection.index("-n") + 1] if "-n" in selection else None
    assert found == workers


def test_check_env_selects_the_marked_tests_on_any_profile(tmp_path, profile_factory, monkeypatch):
    monkeypatch.setattr(os, "cpu_count", lambda: 2)
    args = argparse.Namespace(keep_data=False, envs_dir="envs", pytest_args=[])
    selection = pytest_selection(profile_factory(), CHECK_ENV, "2610071230a3f1", tmp_path / "j.xml", args)
    assert selection[selection.index("-m") + 1] == "check_env and not destructive"
    assert selection[selection.index("-n") + 1] == "4"  # a remote cluster, also from a 2-CPU pipeline agent
    assert CHECK_ENV not in TIERS  # no profile's allowed_tiers names it


def test_without_check_env_leaves_the_check_env_tests_out_of_a_tier(tmp_path, profile_factory):
    args = argparse.Namespace(keep_data=False, envs_dir="envs", pytest_args=[], without_check_env=True)
    selection = pytest_selection(profile_factory(), "smoke", "2610071230a3f1", tmp_path / "j.xml", args)
    marker = selection[selection.index("-m") + 1]
    assert marker.startswith("(")
    assert marker.endswith(") and not check_env")


@pytest.mark.parametrize(("cpus", "workers"), [(24, 8), (16, 8), (12, 6), (8, 4), (4, 2), (2, 1), (1, 1), (None, 1)])
def test_default_workers_are_half_the_cpus_at_most_eight(cpus, workers):
    assert default_workers(cpus) == workers
    assert default_workers(cpus, remote=True) == max(workers, 4)


def test_a_path_after_dashes_narrows_the_tier(tmp_path, profile_factory):
    args = argparse.Namespace(
        keep_data=False, envs_dir="envs", pytest_args=["tests/integration/test_sso.py", "-k", "zac"]
    )
    selection = pytest_selection(profile_factory(), "full", "2610071230a3f1", tmp_path / "j.xml", args)
    assert not any(a.endswith(("tests/smoke", "tests/component", "tests/integration")) for a in selection)
    assert selection[-3:] == ["tests/integration/test_sso.py", "-k", "zac"]


def test_a_node_id_narrows_the_tier(tmp_path, profile_factory):
    node = "tests/integration/test_continuiteit.py::test_stopped_component_harms_no_other[zac]"
    args = argparse.Namespace(keep_data=False, envs_dir="envs", pytest_args=[node])
    assert pytest_selection(profile_factory(), "full", "2610071230a3f1", tmp_path / "j.xml", args)[-1] == node


@pytest.mark.parametrize(
    "node",
    [
        "tests/integration/test_continuiteit.py::test_does_not_exist",
        "tests/integration/test_continuiteit.py::test_without_open_zaak_the_apps_say_so@destructive",
    ],
)
def test_an_unknown_node_id_is_refused(tmp_path, profile_factory, node):
    args = argparse.Namespace(keep_data=False, envs_dir="envs", pytest_args=[node])
    with pytest.raises(ProfileError, match=r"no such test: "):
        pytest_selection(profile_factory(), "full", "2610071230a3f1", tmp_path / "j.xml", args)


def test_extra_tests_run_with_the_tier_and_this_repository_configuration(tmp_path, profile_factory):
    args = cli.build_parser().parse_args(["run", "--env", "x", "--extra-tests", str(tmp_path)])
    selection = pytest_selection(profile_factory(), "smoke", "2610071230a3f1", tmp_path / "j.xml", args)
    assert str(tmp_path) in selection
    assert any(a.endswith("tests/smoke") for a in selection)
    assert selection[selection.index("-c") + 1].endswith("pyproject.toml")


def test_missing_extra_tests_directory_is_refused(tmp_path, profile_factory):
    args = cli.build_parser().parse_args(["run", "--env", "x", "--extra-tests", str(tmp_path / "nope")])
    with pytest.raises(ProfileError, match=r"--extra-tests: no such directory: .*nope"):
        pytest_selection(profile_factory(), "smoke", "2610071230a3f1", tmp_path / "j.xml", args)


def test_a_path_outside_the_tier_is_refused(tmp_path, profile_factory):
    args = argparse.Namespace(keep_data=False, envs_dir="envs", pytest_args=["tests/integration/test_sso.py"])
    with pytest.raises(ProfileError, match=r"not in tier smoke: tests/integration/test_sso\.py"):
        pytest_selection(profile_factory(), "smoke", "2610071230a3f1", tmp_path / "j.xml", args)


def test_env_show_lists_where_each_secret_comes_from_but_no_value(tmp_path, capsys):
    (tmp_path / "x.yaml").write_text(
        "estate: minikube\nallowed_tiers: [smoke]\nkube: {context: minikube, namespace: podiumd}\nurls: {openzaak: https://openzaak.local}\n"
        "secrets:\n  a_password: {k8s_secret: {name: s, key: k}}\n  b_password: {keyvault: {vault: v, name: n}}\n",
        encoding="utf-8",
    )
    assert cli.main(["--envs-dir", str(tmp_path), "env", "show", "x"]) == 0
    out = capsys.readouterr().out
    assert "a_password                   k8s_secret key=k name=s\n" in out
    assert "b_password                   keyvault name=n vault=v\n" in out


def test_env_show_prints_the_urls_as_json(tmp_path, capsys):
    (tmp_path / "x.yaml").write_text(
        "estate: minikube\nallowed_tiers: [smoke]\nkube: {context: no-such-context, namespace: podiumd}\n"
        "urls: {openzaak: https://openzaak.local}\nsecrets: {}\n",
        encoding="utf-8",
    )
    assert cli.main(["--envs-dir", str(tmp_path), "env", "show", "x", "--urls-json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"openzaak": "https://openzaak.local"}


PROFILE = (
    "estate: externals\nallowed_tiers: [{tiers}]\nkube: {{context: c, namespace: podiumd}}\nurls: {{}}\n"
    "secrets: {{a_password: {{k8s_secret: {{name: s, key: k}}}}}}\nbootstrap: {{allowed: {allowed}}}\n"
)


@pytest.fixture
def envs(tmp_path):
    """Writes profile e.yaml with the given allowed tiers; returns the CLI's leading arguments."""

    def write(tiers="smoke, full, perf", allowed="true"):
        (tmp_path / "e.yaml").write_text(PROFILE.format(tiers=tiers, allowed=allowed), encoding="utf-8")
        return ["--envs-dir", str(tmp_path)]

    return write


@dataclass
class Offline:
    present: frozenset[str] = frozenset()
    checks: list[Check] = field(default_factory=lambda: [Check("kubectl", "ok")])
    locks: list[str] = field(default_factory=list[str])
    infra: list[bool] = field(default_factory=list[bool])


@pytest.fixture
def offline(monkeypatch, env_factory):
    """Commands get an Environment on fake_runner with the given capabilities, and record the locks they take."""
    state = Offline()

    def environment(profile):
        env = env_factory(profile, environ={"PODIUMD_TESTS_SECRET_A_PASSWORD": "s3cr3t"})
        env.capabilities = Capabilities(state.present, {CLUSTER: "kubectl failed"})
        return env

    @contextmanager
    def held(_env, what):
        state.locks.append(what)
        yield

    monkeypatch.setattr(cli, "Environment", environment)
    monkeypatch.setattr(lock, "held", held)

    def run_checks(_env, *, infra=False):
        state.infra.append(infra)
        return state.checks

    monkeypatch.setattr(doctor, "run_checks", run_checks)
    return state


def test_env_init_writes_a_draft_and_names_the_unmapped_hosts(tmp_path, monkeypatch, fake_runner, capsys):
    routes = {"items": [{"spec": {"hostnames": ["ontw-zac.x.nl", "wiki.x.nl"]}}]}
    fake_runner.answers["get ingresses"] = (0, json.dumps({"items": []}))
    fake_runner.answers["get httproutes"] = (0, json.dumps(routes))
    monkeypatch.setattr(discovery, "Kube", lambda context, namespace: Kube(context, namespace, fake_runner))
    argv = ["--envs-dir", str(tmp_path), "env", "init", "ontw", "--estate", "externals", "--context", "aks"]
    assert cli.main(argv) == cli.EXIT_OK
    written = yaml.safe_load((tmp_path / "externals" / "ontw.yaml").read_text(encoding="utf-8"))
    assert written["urls"] == {"zac": "https://ontw-zac.x.nl"}
    assert written["kube"] == {"context": "aks", "namespace": "podiumd"}
    assert written["allowed_tiers"] == ["smoke"]
    assert "hosts not mapped to a component: wiki.x.nl" in capsys.readouterr().out
    assert cli.main(argv) == cli.EXIT_CONFIG
    assert "use --force to overwrite" in capsys.readouterr().err


def test_env_init_falls_back_to_configured_hosts_and_writes_minikube_profiles_at_the_top(
    tmp_path, monkeypatch, fake_runner
):
    fake_runner.answers["get ingresses"] = (0, json.dumps({"items": []}))
    fake_runner.answers["get httproutes"] = (0, json.dumps({"items": []}))
    fake_runner.answers["get deployments"] = (0, json.dumps({"items": []}))
    fake_runner.answers["get configmaps"] = (0, json.dumps({"items": [{"data": {"u": "https://zac.mk.local"}}]}))
    monkeypatch.setattr(discovery, "Kube", lambda context, namespace: Kube(context, namespace, fake_runner))
    argv = ["--envs-dir", str(tmp_path), "env", "init", "mk", "--estate", "minikube", "--context", "minikube"]
    assert cli.main([*argv, "--scheme", "http"]) == cli.EXIT_OK
    written = yaml.safe_load((tmp_path / "mk.yaml").read_text(encoding="utf-8"))
    assert written["urls"] == {"zac": "http://zac.mk.local"}


def test_doctor_for_a_writing_tier_refuses_a_tier_the_profile_lacks_and_fails_on_a_held_lock(envs, offline, capsys):
    assert cli.main([*envs("smoke"), "doctor", "--env", "e", "--tier", "full"]) == cli.EXIT_NOT_ALLOWED
    assert "tier 'full' is not allowed for e" in capsys.readouterr().err
    offline.checks = [Check("lock", "warn", "held by kees")]
    assert cli.main([*envs(), "doctor", "--env", "e", "--tier", "full"]) == cli.EXIT_CONFIG
    assert cli.main([*envs(), "doctor", "--env", "e", "--tier", "smoke"]) == cli.EXIT_OK


def test_doctor_exits_6_when_only_the_bootstrap_check_failed(envs, offline):
    offline.checks = [Check("bootstrap", "fail", "missing: openklant-token")]
    assert cli.main([*envs(), "doctor", "--env", "e"]) == cli.EXIT_BOOTSTRAP
    offline.checks = [Check("bootstrap", "fail", "missing"), Check("cluster", "fail", "no access")]
    assert cli.main([*envs(), "doctor", "--env", "e"]) == cli.EXIT_CONFIG


def test_doctor_writes_the_checks_as_json_and_fails_on_a_failed_check(envs, offline, tmp_path, capsys):
    offline.checks = [Check("kubectl", "ok"), Check("cluster", "fail", "no access", "az login")]
    target = tmp_path / "checks.json"
    assert cli.main([*envs(), "doctor", "--env", "e", "--json", str(target)]) == cli.EXIT_CONFIG
    assert json.loads(target.read_text(encoding="utf-8"))[1] == {
        "name": "cluster",
        "status": "fail",
        "detail": "no access",
        "hint": "az login",
    }
    assert "hint: az login" in capsys.readouterr().out
    assert offline.infra == [True]


@pytest.mark.usefixtures("offline")
def test_standards_prints_or_writes_the_report(envs, fake_runner, tmp_path, capsys):
    for kind in ("deployments", "statefulsets", "services", "poddisruptionbudgets", "horizontalpodautoscalers"):
        fake_runner.answers[f"get {kind}"] = (0, json.dumps({"items": []}))
    assert cli.main([*envs(), "standards", "--env", "e"]) == cli.EXIT_OK
    assert "# PodiumD hosting standards on e, " in capsys.readouterr().out
    target = tmp_path / "standards.md"
    assert cli.main([*envs(), "standards", "--env", "e", "--output", str(target)]) == cli.EXIT_OK
    assert "| secrets | COMP012 | 0 / 0 |" in target.read_text(encoding="utf-8")


@pytest.mark.usefixtures("offline")
def test_bootstrap_refuses_a_smoke_only_environment_and_one_that_does_not_allow_it(envs, capsys):
    assert cli.main([*envs("smoke"), "bootstrap", "--env", "e"]) == cli.EXIT_NOT_ALLOWED
    assert "refused: e is smoke-only" in capsys.readouterr().err
    assert cli.main([*envs(allowed="false"), "bootstrap", "--env", "e"]) == cli.EXIT_NOT_ALLOWED
    assert "refused: e has bootstrap.allowed false" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("reason", "code", "line"), [("", 0, "smoke: the latest run counts"), ("is red", 1, "run smoke: is red")]
)
def test_valid_exits_1_when_the_tier_must_run(envs, monkeypatch, capsys, reason, code, line):
    monkeypatch.setattr(workloads, "helm_releases", lambda _env: [])
    monkeypatch.setattr(valid_results, "invalid_reason", lambda _kube, _tier, _current, _now: reason)
    assert cli.main([*envs(), "valid", "--env", "e", "--tier", "smoke"]) == code
    assert capsys.readouterr().out == f"{line}\n"


def test_env_show_json_prints_what_a_pipeline_reads_without_the_cluster(envs, capsys):
    assert cli.main([*envs(allowed="true"), "env", "show", "e", "--json"]) == cli.EXIT_OK
    assert json.loads(capsys.readouterr().out) == {
        "name": "e",
        "estate": "externals",
        "allowed_tiers": ["smoke", "full", "perf"],
        "bootstrap_allowed": True,
        "wiring": False,
    }


def test_bootstrap_stops_on_a_failed_preflight_and_without_cluster_access(envs, offline, capsys):
    offline.checks = [Check("cluster", "fail", "no access")]
    assert cli.main([*envs(), "bootstrap", "--env", "e"]) == cli.EXIT_CONFIG
    assert "no access" in capsys.readouterr().err
    assert offline.infra == [False]  # bootstrap creates the infra, so its preflight does not ask for it
    assert cli.main([*envs(), "unbootstrap", "--env", "e", "--skip-doctor"]) == cli.EXIT_CONFIG
    assert "bootstrap needs kubectl access to e: requires: cluster (kubectl failed)" in capsys.readouterr().err
    assert offline.locks == []


def test_bootstrap_runs_the_selected_steps_under_the_lock(envs, offline, monkeypatch, capsys):
    offline.present = frozenset((CLUSTER,))
    calls = []

    def fake_bootstrap(_env, steps, *, rotate):
        calls.append(([s.name for s in steps], rotate))
        return [Outcome("openklant-token", "created")]

    monkeypatch.setattr(runner, "bootstrap", fake_bootstrap)
    argv = [*envs(), "bootstrap", "--env", "e", "--step", "openklant-token", "--rotate"]
    assert cli.main(argv) == cli.EXIT_OK
    assert calls == [(["openklant-token"], True)]
    assert offline.locks == ["bootstrap e"]
    assert "created  openklant-token" in capsys.readouterr().out


def test_unbootstrap_exits_with_config_code_when_a_step_fails(envs, offline, monkeypatch):
    offline.present = frozenset((CLUSTER,))
    monkeypatch.setattr(runner, "unbootstrap", lambda _env, _steps: [Outcome("openklant-token", "failed", "403")])
    assert cli.main([*envs(), "unbootstrap", "--env", "e"]) == cli.EXIT_CONFIG
    assert offline.locks == ["unbootstrap e"]


def test_sweep_rejects_a_bad_age_and_a_smoke_only_environment(envs, offline, capsys):
    assert cli.main([*envs(), "sweep", "--env", "e", "--older-than", "soon"]) == cli.EXIT_CONFIG
    assert "--older-than:" in capsys.readouterr().err
    assert cli.main([*envs("smoke"), "sweep", "--env", "e"]) == cli.EXIT_NOT_ALLOWED
    offline.checks = [Check("cluster", "fail")]
    assert cli.main([*envs(), "sweep", "--env", "e"]) == cli.EXIT_CONFIG


def test_sweep_locks_only_when_it_deletes(envs, offline, monkeypatch, capsys):
    runs = []

    def fake_sweep(_env, _cutoff, *, dry_run):
        runs.append(dry_run)
        return [Swept("zaken", "z1", "found" if dry_run else "failed")]

    monkeypatch.setattr(cli, "sweep", fake_sweep)
    assert cli.main([*envs(), "sweep", "--env", "e", "--dry-run"]) == cli.EXIT_OK
    assert offline.locks == []
    assert cli.main([*envs(), "sweep", "--env", "e"]) == cli.EXIT_CONFIG
    assert offline.locks == ["sweep e"]
    assert runs == [True, False]
    assert "failed   zaken" in capsys.readouterr().out


def test_volume_commands_need_the_perf_tier(envs, offline, capsys):
    assert cli.main([*envs("smoke, full"), "seed-volume", "--env", "e"]) == cli.EXIT_NOT_ALLOWED
    assert "does not allow tier perf" in capsys.readouterr().err
    offline.checks = [Check("cluster", "fail")]
    assert cli.main([*envs(), "unseed-volume", "--env", "e"]) == cli.EXIT_CONFIG


def test_volume_commands_seed_and_unseed_under_the_lock(envs, offline, monkeypatch, capsys):
    scaled = []

    @contextmanager
    def faster(_env, replicas):
        scaled.append(replicas)
        yield

    monkeypatch.setattr(volume, "faster", faster)
    monkeypatch.setattr(volume, "seed", lambda _env, scale, parallel: {f"{scale}/{parallel}": 1})
    monkeypatch.setattr(volume, "unseed", lambda _env: {"unseeded": 2})
    monkeypatch.setattr(volume, "seed_report", lambda counts: f"counts {counts}")
    argv = [*envs(), "seed-volume", "--env", "e", "--scale", "perf", "--parallel", "2", "--scale-cluster", "3"]
    assert cli.main(argv) == cli.EXIT_OK
    assert cli.main([*envs(), "unseed-volume", "--env", "e"]) == cli.EXIT_OK
    assert scaled == [3]
    assert offline.locks == ["seed-volume e", "unseed-volume e"]
    assert capsys.readouterr().out == "counts {'perf/2': 1}\ncounts {'unseeded': 2}\n"


def test_run_stops_on_a_failed_preflight(envs, offline, tmp_path, monkeypatch):
    offline.checks = [Check("cluster", "fail")]
    monkeypatch.setattr(pytest, "main", lambda _args: pytest.fail("pytest must not run"))
    assert cli.main([*envs(), "run", "--env", "e", "--results-dir", str(tmp_path / "r")]) == cli.EXIT_CONFIG
    assert offline.infra == [False]  # a smoke run needs no bootstrapped infra


def test_run_goes_on_without_the_components_doctor_could_not_reach(envs, offline, tmp_path, monkeypatch):
    offline.checks = [Check("url openbao", "fail", "https://openbao.example.test: TLS error")]
    selections = []
    monkeypatch.setattr(pytest, "main", lambda args: selections.append(args) or pytest.ExitCode.OK)
    monkeypatch.setattr(cli, "publish_summary", lambda _summary: None)
    assert cli.main([*envs(), "run", "--env", "e", "--results-dir", str(tmp_path / "r")]) == cli.EXIT_TESTS_FAILED
    assert selections[0][0] == "--podiumd-unreachable=openbao=not reachable: https://openbao.example.test: TLS error"


JUNIT = (
    '<testsuites><testsuite name="pytest" tests="1" failures="1">'
    '<testcase classname="tests.smoke.test_a" name="test_a"><failure message="token s3cr3t">s3cr3t</failure>'
    "</testcase></testsuite></testsuites>"
)


def fake_pytest(monkeypatch, junit_text, exit_code):
    """pytest.main writes junit_text to the run's junit.xml and returns exit_code; no CI summary."""

    def main(args):
        junit = Path(next(a for a in args if a.startswith("--junitxml=")).removeprefix("--junitxml="))
        junit.write_text(junit_text, encoding="utf-8")
        return exit_code

    monkeypatch.setattr(pytest, "main", main)
    monkeypatch.setattr(cli, "publish_summary", lambda _summary: None)


@pytest.mark.parametrize(
    ("exit_code", "expected"),
    [
        (pytest.ExitCode.TESTS_FAILED, cli.EXIT_TESTS_FAILED),
        (pytest.ExitCode.NO_TESTS_COLLECTED, cli.EXIT_OK),
        (pytest.ExitCode.USAGE_ERROR, cli.EXIT_CONFIG),
    ],
)
def test_run_records_redacted_results_under_the_lock(envs, offline, tmp_path, monkeypatch, exit_code, expected):
    results = tmp_path / "r"
    offline.present = frozenset((CLUSTER,))
    fake_pytest(monkeypatch, JUNIT, exit_code)
    assert cli.main([*envs(), "run", "--env", "e", "--tier", "full", "--results-dir", str(results), "--", "-x"]) == (
        expected
    )
    assert offline.locks == ["run full e"]
    runs = list(results.glob("*/*/run.json"))
    assert len(runs) == 1, runs
    run = runs[0]
    info = json.loads(run.read_text(encoding="utf-8"))
    assert info["selection"][-1] == "-x"
    assert info["versions"] == {}
    assert info["chart_version"] is None
    junit = (run.parent / "junit.xml").read_text(encoding="utf-8")
    assert "s3cr3t" not in junit


ON_FINDINGS = "--exit-5-on-findings"
KNOWN_DEFECT_JUNIT = (
    '<testsuites><testsuite name="pytest"><testcase classname="tests.smoke.test_up" name="test_known">'
    '<skipped type="pytest.xfail" message="[x-1] symptom"/></testcase></testsuite></testsuites>'
)


@pytest.mark.usefixtures("offline")
@pytest.mark.parametrize(
    ("junit", "flags", "expected", "outcome"),
    [
        (KNOWN_DEFECT_JUNIT, [ON_FINDINGS], cli.EXIT_OK, "green"),
        (KNOWN_DEFECT_JUNIT.replace("[x-1] ", ""), [], cli.EXIT_OK, "orange"),
        (KNOWN_DEFECT_JUNIT.replace("[x-1] ", ""), [ON_FINDINGS], cli.EXIT_FINDINGS, "orange"),
    ],
    ids=["registered defect", "no report id", "no report id, exit 5 asked"],
)
def test_a_passed_run_is_orange_only_for_a_known_defect_without_a_report_id(
    envs, tmp_path, monkeypatch, junit, flags, expected, outcome
):
    fake_pytest(monkeypatch, junit, pytest.ExitCode.OK)
    assert cli.main([*envs(), "run", "--env", "e", "--results-dir", str(tmp_path), *flags]) == expected
    run = json.loads(next(tmp_path.glob("*/*/run.json")).read_text(encoding="utf-8"))
    assert run["outcome"] == outcome
    assert f"- Outcome: {outcome}" in next(tmp_path.glob("*/*/summary.md")).read_text(encoding="utf-8")


@pytest.mark.usefixtures("offline")
def test_a_deploy_during_the_run_makes_it_red_and_exit_1(envs, tmp_path, monkeypatch, capsys):
    release = {"namespace": "podiumd", "name": "podiumd", "revision": 12, "chart": "podiumd-4.11.0"}
    seen = iter([[release], [{**release, "revision": 13}]])
    monkeypatch.setattr(workloads, "helm_releases", lambda _env: next(seen))
    fake_pytest(monkeypatch, "<testsuites/>", pytest.ExitCode.OK)
    assert cli.main([*envs(), "run", "--env", "e", "--results-dir", str(tmp_path)]) == cli.EXIT_TESTS_FAILED
    run = json.loads(next(tmp_path.glob("*/*/run.json")).read_text(encoding="utf-8"))
    assert (run["outcome"], run["reason"], run["helm_changed_during_run"]) == ("red", "deploy during the run", True)
    assert [row["revision"] for row in (*run["helm"]["start"], *run["helm"]["end"])] == [12, 13]
    assert "e smoke: deploy during the run" in capsys.readouterr().err
    assert "- Outcome: red (deploy during the run)" in next(tmp_path.glob("*/*/summary.md")).read_text("utf-8")


CHECK_ENV_JUNIT = (
    '<testsuites><testsuite name="pytest">'
    '<testcase classname="tests.smoke.test_cluster" name="test_jobs_succeeded"><properties>'
    '<property name="check_env" value="platform"/><property name="fix" value="rerun the Job"/></properties>'
    '<failure message="AssertionError: failed jobs: s3cr3t-job"/></testcase>'
    '<testcase classname="tests.smoke.test_cilium" name="test_cilium_config">'
    '<skipped type="pytest.skip" message="requires: cilium"/></testcase>'
    "</testsuite></testsuites>"
)


def test_check_env_runs_on_a_smoke_only_profile_without_lock_and_reports_per_owner(
    envs, offline, tmp_path, monkeypatch, capsys
):
    results = tmp_path / "r"
    offline.checks = [Check("url zac", "fail", "HTTP 503", "environment down?")]
    fake_pytest(monkeypatch, CHECK_ENV_JUNIT, pytest.ExitCode.TESTS_FAILED)
    assert cli.main([*envs("smoke"), "check-env", "--env", "e", "--results-dir", str(results)]) == cli.EXIT_TESTS_FAILED
    assert offline.locks == []
    assert offline.infra == [True]
    text = next(results.glob("*/*_e_check-env_*/findings.md")).read_text(encoding="utf-8")
    assert text in capsys.readouterr().out
    assert "- Platform, `test_cluster::test_jobs_succeeded`: failed jobs: ***-job; fix: rerun the Job" in text
    assert "- Test prerequisites, `url zac`: HTTP 503; fix: environment down?" in text
    run = json.loads(next(results.glob("*/*_e_check-env_*/run.json")).read_text(encoding="utf-8"))
    assert run["selection"][0] == "--podiumd-unreachable=zac=not reachable: HTTP 503"
    assert "- requires: cilium (1)" in text


WARNS = Check("zac users", "warn", "no ZAC role")


@pytest.mark.parametrize(
    ("checks", "exit_code", "flags", "expected", "outcome"),
    [
        ([], pytest.ExitCode.NO_TESTS_COLLECTED, [], cli.EXIT_OK, "green"),
        ([WARNS], pytest.ExitCode.OK, [], cli.EXIT_TESTS_FAILED, "orange"),
        ([WARNS], pytest.ExitCode.OK, [ON_FINDINGS], cli.EXIT_FINDINGS, "orange"),
        ([Check("url zac", "fail", "HTTP 503")], pytest.ExitCode.OK, [ON_FINDINGS], cli.EXIT_TESTS_FAILED, "red"),
        ([], pytest.ExitCode.USAGE_ERROR, [ON_FINDINGS], cli.EXIT_CONFIG, "red"),
    ],
)
def test_check_env_exits_1_on_any_finding_or_5_on_one_that_does_not_block(
    envs, offline, tmp_path, monkeypatch, checks, exit_code, flags, expected, outcome
):
    offline.checks = checks
    fake_pytest(monkeypatch, "<testsuites/>", exit_code)
    assert cli.main([*envs(), "check-env", "--env", "e", "--results-dir", str(tmp_path), *flags]) == expected
    run = json.loads(next(tmp_path.glob("*/*_e_check-env_*/run.json")).read_text(encoding="utf-8"))
    assert run["outcome"] == outcome


@pytest.mark.parametrize(
    ("error", "code", "prefix"),
    [
        (ProcessError(["kubectl"], "boom"), cli.EXIT_CONFIG, "error: "),
        (LockBusyError("held by podiumd-minikube"), cli.EXIT_BUSY, "busy: "),
    ],
)
def test_main_turns_process_and_lock_errors_into_exit_codes(envs, monkeypatch, capsys, error, code, prefix):
    def fail(_args):
        raise error

    monkeypatch.setattr(cli, "cmd_doctor", fail)
    assert cli.main([*envs(), "doctor", "--env", "e"]) == code
    assert capsys.readouterr().err.startswith(prefix)


@pytest.mark.parametrize(("chaos", "smoke", "result"), [(0, 0, 0), (0, 1, 1), (1, 0, 1), (3, 0, 3)])
def test_a_chaos_run_ends_with_a_smoke_run(monkeypatch, chaos, smoke, result):
    tiers = []

    def run_tier(args):
        tiers.append((args.tier, args.pytest_args))
        return {"chaos": chaos, "smoke": smoke}[args.tier]

    monkeypatch.setattr(cli, "_run_tier", run_tier)
    args = argparse.Namespace(tier="chaos", pytest_args=["-k", "continuiteit"])
    code = cli.cmd_run(args)
    if chaos == cli.EXIT_NOT_ALLOWED:
        assert tiers == [("chaos", ["-k", "continuiteit"])]
    else:
        assert tiers == [("chaos", ["-k", "continuiteit"]), ("smoke", [])]
    assert code == result


def test_lower_priority_nices_outside_ci_only(monkeypatch):
    niced = []
    monkeypatch.setattr(os, "nice", niced.append)
    monkeypatch.setenv("CI", "true")
    cli.lower_priority()
    monkeypatch.delenv("CI")
    cli.lower_priority()
    assert niced == [cli.WORKSTATION_NICE]


def test_lock_shows_the_holders_and_breaks_only_on_request(envs, monkeypatch, capsys):
    broken = []
    monkeypatch.setattr(lock, "holds", lambda _env: ["lease podiumd-tests-lock: free"])
    monkeypatch.setattr(lock, "break_holds", lambda _env: broken.append(True) or [])
    assert cli.main([*envs(), "lock", "--env", "e"]) == cli.EXIT_OK
    assert "lease podiumd-tests-lock: free" in capsys.readouterr().out
    assert broken == []
    assert cli.main([*envs(), "lock", "--env", "e", "break"]) == cli.EXIT_OK
    assert "no podiumd-tests hold" in capsys.readouterr().out
    assert broken == [True]


@pytest.mark.usefixtures("offline")
def test_estate_profile_export_writes_or_prints_the_profile(envs, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(estate_profile, "export", lambda env, since: {"estate": env.profile.estate, "since": since})
    target = tmp_path / "out" / "profile.yaml"
    argv = [*envs(), "estate-profile", "export", "--env", "e"]
    assert cli.main([*argv, "--out", str(target), "--since", "2h"]) == cli.EXIT_OK
    assert yaml.safe_load(target.read_text(encoding="utf-8")) == {"estate": "externals", "since": "2h"}
    assert cli.main(argv) == cli.EXIT_OK
    assert "since: 24h" in capsys.readouterr().out
    assert cli.main([*argv, "--since", "soon"]) == cli.EXIT_CONFIG
    assert "--since:" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("master", "code"),
    [("{direct_grant_otp: required, operator_client: absent}", 1), ("{operator_client: present}", 0)],
)
def test_estate_profile_check_exits_1_when_an_action_is_needed(tmp_path, capsys, master, code):
    path = tmp_path / "profile.yaml"
    path.write_text(
        f"estate: e\nsource: manual\nkeycloak_master: {master}\nopenformulieren: {{service_defined: present}}\n",
        encoding="utf-8",
    )
    assert cli.main(["estate-profile", "check", "--profile", str(path), "--target", "v4.10.1"]) == code
    assert "| keycloak-operator-client-under-master-otp | podiumd-chart-55 |" in capsys.readouterr().out


@pytest.mark.usefixtures("offline")
def test_estate_profile_report_writes_each_env_and_a_row_for_a_failing_one(envs, monkeypatch, tmp_path, capsys):
    argv = envs()
    (tmp_path / "broken.yaml").write_text(PROFILE.format(tiers="smoke", allowed="false"), encoding="utf-8")
    (tmp_path / "podiumd-infra").mkdir()
    (tmp_path / "podiumd-infra" / "x.yaml").write_text(
        PROFILE.format(tiers="smoke", allowed="false").replace("externals", "podiumd-infra"), encoding="utf-8"
    )

    def export(env, _since):
        if env.profile.name == "broken":
            raise ProcessError(
                ["kubectl", "--context", "c", "get", "--raw", "/readyz"], "dial tcp 10.1.2.3:443: i/o timeout"
            )
        master = {"direct_grant_otp": "required", "operator_client": "absent"}
        return {
            "estate": "externals",
            "env": env.profile.name,
            "chart": {"podiumd": "4.10.1"},
            "keycloak_master": master,
            "openformulieren": {"deployed": False},
        }

    monkeypatch.setattr(estate_profile, "export", export)
    out = tmp_path / "out"
    code = cli.main(
        [*argv, "estate-profile", "report", "--estate", "externals", "--out", str(out), "--target", "4.10.1"]
    )
    assert code == cli.EXIT_CONFIG
    readme = (out / "README.md").read_text(encoding="utf-8")
    assert "| e | 4.10.1 | podiumd-chart-55 (action needed) |" in readme
    assert "| broken | unknown | error: dial tcp <host>: i/o timeout |" in readme
    assert "| x |" not in readme
    assert "podiumd-chart-55 | action needed" in (out / "e" / "actions.md").read_text(encoding="utf-8")
    assert yaml.safe_load((out / "e" / "profile.yaml").read_text(encoding="utf-8"))["env"] == "e"
    assert cli.main([*argv, "estate-profile", "report", "--envs", "e", "--out", str(out)]) == cli.EXIT_ACTION_NEEDED
    assert cli.main([*argv, "estate-profile", "report", "--envs", "e", "--out", str(out), "--since", "x"]) == 2
    assert f"written: {out / 'README.md'}" in capsys.readouterr().out


@pytest.fixture
def test_env(tmp_path):
    """Writes profile t.yaml, a podiumd-infra test environment, and a profile file; returns the leading arguments."""
    (tmp_path / "t.yaml").write_text(
        PROFILE.format(tiers="smoke, full", allowed="true").replace("externals", "podiumd-infra")
    )
    (tmp_path / "profile.yaml").write_text("estate: x\nsource: manual\n", encoding="utf-8")
    return ["--envs-dir", str(tmp_path)]


@pytest.mark.usefixtures("offline")
def test_estate_profile_apply_and_restore_keep_their_exit_codes(test_env, envs, monkeypatch, tmp_path, capsys):
    profile, state = str(tmp_path / "profile.yaml"), tmp_path / "state.json"
    apply = [*test_env, "estate-profile", "apply", "--env", "t", "--profile", profile, "--state", str(state)]
    restore = [*test_env, "estate-profile", "restore", "--env", "t", "--state", str(state)]

    def applied(_env, _profile, path):
        path.write_text("{}", encoding="utf-8")
        return ["applied"]

    monkeypatch.setattr(estate_settings, "apply", applied)
    assert cli.main(apply) == cli.EXIT_OK
    assert "applied" in capsys.readouterr().out
    assert cli.main(apply) == cli.EXIT_CONFIG
    assert "run `estate-profile restore` first" in capsys.readouterr().err
    state.unlink()
    assert cli.main(restore) == cli.EXIT_STATE

    def refused(*_args):
        msg = "POST /realms/master/protocol/openid-connect/token: 500"
        raise UnexpectedStatusError(msg)

    monkeypatch.setattr(estate_settings, "apply", refused)
    assert cli.main(apply) == cli.EXIT_KEYCLOAK
    assert "Keycloak admin access failed on t: POST" in capsys.readouterr().err
    externals = [*envs(), "estate-profile", "restore", "--env", "e", "--state", str(state)]
    assert cli.main(externals) == cli.EXIT_CONFIG
    assert "refused: e is in estate externals" in capsys.readouterr().err
    assert cli.main([*externals[:3], "apply", "--env", "e", "--profile", profile, "--state", str(state)]) == 2


def test_estate_profile_apply_refuses_while_another_holds_the_lock(
    test_env, env_factory, monkeypatch, tmp_path, capsys
):
    def busy(_env, _what):
        msg = "lease podiumd-tests-lock is held by podiumd-infra deploy"
        raise LockBusyError(msg)

    monkeypatch.setattr(lock, "held", busy)
    monkeypatch.setattr(cli, "Environment", env_factory)
    argv = [*test_env, "estate-profile", "apply", "--env", "t", "--profile", str(tmp_path / "profile.yaml")]
    assert cli.main([*argv, "--state", str(tmp_path / "state.json")]) == cli.EXIT_CONFIG
    assert "busy: lease podiumd-tests-lock is held by podiumd-infra deploy" in capsys.readouterr().err


def test_estate_profile_check_refuses_an_invalid_target_or_profile(tmp_path, capsys):
    path = tmp_path / "profile.yaml"
    path.write_text("estate: e\nsource: manual\n", encoding="utf-8")
    assert cli.main(["estate-profile", "check", "--profile", str(path), "--target", "next"]) == cli.EXIT_CONFIG
    assert "--target 'next'" in capsys.readouterr().err
    assert cli.main(["estate-profile", "check", "--profile", str(tmp_path / "absent.yaml")]) == cli.EXIT_CONFIG
