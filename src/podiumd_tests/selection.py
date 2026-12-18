"""The pytest arguments of a run: the tier's tests, markers, workers and results files."""

import argparse
import os
import re

from pathlib import Path

from podiumd_tests import config
from podiumd_tests import results
from podiumd_tests import tiers

# pytest-xdist workers of a parallel tier at most: 8 need Open Zaak at 2 pods (the Maykin chart default) or 3 uWSGI
# processes; one pod of 2 processes overloads at 8, so such a profile sets pytest_workers 6. 1 runs serially.
MAX_WORKERS = 8
# A remote cluster leaves the machine idle while it waits for answers, so a 2-CPU pipeline agent runs this many.
REMOTE_WORKERS = 4


def default_workers(cpus: int | None, *, remote: bool = False) -> int:
    """Half this machine's CPUs (browsers and a local cluster share them), at most MAX_WORKERS; remote: at least 4."""
    workers = max(1, min(MAX_WORKERS, (cpus or 2) // 2))
    return max(workers, REMOTE_WORKERS) if remote else workers


def _is_defined(node_id: str) -> bool:
    """Whether the node id's file defines its test function; pytest on xdist runs nothing for an unknown one."""
    name = node_id.rsplit("::", maxsplit=1)[-1].split("[", maxsplit=1)[0]
    source = (config.REPO_ROOT / node_id.split("::", maxsplit=1)[0]).read_text(encoding="utf-8")
    return re.search(rf"^\s*(?:async\s+)?def {re.escape(name)}\(", source, re.MULTILINE) is not None


def _is_repo_path(arg: str) -> bool:
    """Whether a pytest argument names a path in the repository; an option's value (a -k expression) is none."""
    try:
        return (config.REPO_ROOT / arg.split("::", 1)[0]).exists()
    except OSError:  # longer than a file name may be
        return False


def _markers(tier: tiers.Tier, args: argparse.Namespace) -> str:
    """Return the tier's marker expression, without the tests of check-env under --without-check-env."""
    if getattr(args, "without_check_env", False):
        return f"({tier.marker_expression}) and not check_env"
    return tier.marker_expression


def pytest_selection(
    profile: config.Profile, tier_name: str, run_id: str, junit: Path, args: argparse.Namespace
) -> list[str]:
    """Return the pytest arguments of a run: the tier's paths and markers, the run tag and the results files."""
    tier = tiers.SELECTIONS[tier_name]
    paths = [str(config.REPO_ROOT / path) for path in tier.paths if (config.REPO_ROOT / path).is_dir()]
    positional = [arg for arg in args.pytest_args if not arg.startswith("-")]
    given = [arg for arg in positional if _is_repo_path(arg)]
    outside = [
        arg for arg in given if not any((config.REPO_ROOT / arg).resolve().is_relative_to(path) for path in paths)
    ]
    if outside:
        msg = f"not in tier {tier_name}: {', '.join(outside)} (its paths: {', '.join(tier.paths)})"
        raise config.ProfileError(msg)
    unknown = [arg for arg in given if "::" in arg and not _is_defined(arg)]
    if unknown:
        msg = (
            f"no such test: {', '.join(unknown)} (a node id names a test function, without the report's @group suffix)"
        )
        raise config.ProfileError(msg)
    extra = [str(Path(path).resolve()) for path in getattr(args, "extra_tests", [])]
    missing = [path for path in extra if not Path(path).is_dir()]
    if missing:
        msg = f"--extra-tests: no such directory: {', '.join(missing)}"
        raise config.ProfileError(msg)
    # Paths after -- narrow the tier; pytest would otherwise run them and the tier's paths.
    selection = [
        *([] if given else paths),
        *extra,
        # Outside the repository pytest would find no configuration: keep this repository's.
        *(["-c", str(config.REPO_ROOT / "pyproject.toml")] if extra else []),
        "-m",
        _markers(tier, args),
        f"--podiumd-env={profile.name}",
        f"--podiumd-envs-dir={args.envs_dir}",
        f"--junitxml={junit}",
        f"--podiumd-progress={junit.parent / 'progress.log'}",
    ]
    selection.append(f"--podiumd-run-tag={results.run_tag(run_id)}")
    # A screenshot of each failed browser test in artifacts/<test-id>/. No Playwright traces:
    # they record what a test types, test passwords included (R8).
    selection += [f"--output={junit.parent / 'artifacts'}", "--screenshot=only-on-failure"]
    selection += [f"--html={junit.parent / 'report.html'}", "--self-contained-html"]
    if args.keep_data:
        selection.append("--keep-data")
    workers = int(
        profile.settings.get("pytest_workers", default_workers(os.cpu_count(), remote=profile.estate != "minikube"))
    )
    if tier.parallel and workers > 1:
        selection += ["-n", str(workers)]
    return [*selection, *args.pytest_args]
