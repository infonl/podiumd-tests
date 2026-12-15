"""Unit tests for environment profiles."""

import json

from pathlib import Path

import pytest

from podiumd_tests.config import ConfigMapKey
from podiumd_tests.config import ProfileError
from podiumd_tests.config import default_envs_dir
from podiumd_tests.config import list_profiles
from podiumd_tests.config import load_profile
from podiumd_tests.config import main_checkout


def test_parses_a_valid_profile(profile_factory):
    profile = profile_factory(
        secrets={"token": {"k8s_secret": {"name": "s", "key": "k"}}},
        access={"mode": "host-header", "ingress_service": {"namespace": "traefik", "name": "traefik"}},
        settings={"zgw_client_id": "formulier"},
    )
    assert profile.settings == {"zgw_client_id": "formulier"}
    assert profile.urls["openzaak"] == "https://openzaak.example.test"
    assert profile.secrets["token"].options == {"name": "s", "key": "k"}
    assert profile.secrets["token"].is_in_cluster
    assert profile.access.mode == "host-header"
    assert profile.access.ingress_service is not None
    assert profile.access.ingress_service.name == "traefik"


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"urls": {"nope": "https://x"}}, "unknown component"),
        ({"urls": {"openzaak": "ftp://x"}}, r"expected an http\(s\) URL"),
        ({"allowed_tiers": []}, "allowed_tiers must be a non-empty list"),
        ({"allowed_tiers": ["everything"]}, "unknown tier"),
        ({"estate": "elsewhere"}, "estate"),
        ({"secrets": {"pw": {"vault": {}}}}, "unknown source"),
        ({"kube": {"context": "ctx"}}, "missing namespace"),
        ({"access": {"mode": "magic"}}, "expected direct or host-header"),
        ({"settings": ["zgw_client_id"]}, "settings"),
        ({"bootstrap": {"wiring": "yes"}}, "expected true or false"),
    ],
)
def test_rejects_invalid_profiles(profile_factory, override, message):
    with pytest.raises(ProfileError, match=message):
        profile_factory(**override)


def test_duplicate_profile_names_are_an_error(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    (tmp_path / "a" / "env.yaml").write_text("{}")
    (tmp_path / "b" / "env.yaml").write_text("{}")
    with pytest.raises(ProfileError, match="duplicate profile name"):
        list_profiles(tmp_path)


def test_unknown_profile_lists_the_known_ones(tmp_path):
    (tmp_path / "known.yaml").write_text("{}")
    with pytest.raises(ProfileError, match="known: known"):
        load_profile("other", tmp_path)


@pytest.mark.parametrize("name", sorted(list_profiles(default_envs_dir())))
def test_every_committed_profile_loads(name):
    profile = load_profile(name, default_envs_dir())
    if profile.estate == "externals" and not (name.startswith("ontw-") or name == "test-dimp"):
        # The gemeenten's test and acc environments only ever run smoke.
        assert profile.allowed_tiers == ("smoke",)


def test_only_cluster_sources_need_the_cluster(profile_factory):
    secrets = {"a": {"keyvault": {"vault": "v", "name": "n"}}, "b": {"pod_env": {"deployment": "d", "var": "V"}}}
    profile = profile_factory(estate="minikube", secrets=secrets)
    assert not profile.secrets["a"].is_in_cluster
    assert profile.secrets["b"].is_in_cluster


@pytest.mark.parametrize(
    ("estate", "override", "expected"),
    [("podiumd-infra", None, True), ("externals", None, False), ("externals", True, True)],
)
def test_wiring_defaults_per_estate(profile_factory, estate, override, expected):
    bootstrap = {} if override is None else {"wiring": override}
    assert profile_factory(estate=estate, bootstrap=bootstrap).wiring is expected


@pytest.mark.parametrize(
    ("bootstrap", "expected"), [({}, "off"), ({"mode": False}, "off"), ({"mode": "per-run"}, "per-run")]
)
def test_bootstrap_mode_defaults_to_off(profile_factory, bootstrap, expected):
    assert profile_factory(bootstrap=bootstrap).bootstrap_mode == expected


def test_access_reads_the_ca_bundle(profile_factory):
    profile = profile_factory(access={"ca_bundle": {"configmap": "podiumd-ca", "key": "ca-bundle.pem"}})
    assert profile.access.ca_bundle == ConfigMapKey("podiumd-ca", "ca-bundle.pem")


def test_ca_bundle_is_written_whole(env_factory, fake_runner, profile_factory):
    profile = profile_factory(access={"ca_bundle": {"configmap": "podiumd-ca", "key": "ca-bundle.pem"}})
    fake_runner.answers["get configmap podiumd-ca"] = (0, json.dumps({"data": {"ca-bundle.pem": "PEM DATA"}}))
    path = env_factory(profile).ca_file
    assert path is not None
    assert Path(path).read_text(encoding="utf-8") == "PEM DATA"


def test_main_checkout_of_a_worktree_is_the_repository_holding_its_git_dir(tmp_path):
    main, worktree = tmp_path / "podiumd-tests", tmp_path / "podiumd-tests/.claude/worktrees/agent-x"
    worktree.mkdir(parents=True)
    (main / ".git").mkdir()
    (worktree / ".git").write_text(f"gitdir: {main}/.git/worktrees/agent-x\n", encoding="utf-8")
    assert (main_checkout(worktree), main_checkout(main)) == (main, main)


def test_setting_list_splits_on_commas(profile_factory):
    profile = profile_factory(settings={"admin_allowlist": "openzaak, objecten,"})
    assert profile.setting_list("admin_allowlist") == ("openzaak", "objecten")
    assert profile.setting_list("unset") == ()
