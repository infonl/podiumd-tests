"""The latest run of each tier, kept in the environment, and whether a pipeline may count it instead of a new run."""

from __future__ import annotations

import sys

from datetime import datetime
from datetime import timedelta
from typing import TYPE_CHECKING

from podiumd_tests import cluster_records
from podiumd_tests.kube import KubeError
from podiumd_tests.results import GREEN

if TYPE_CHECKING:
    from collections.abc import Sequence

    from podiumd_tests.kube import Kube
    from podiumd_tests.results import RunInfo

NAME = "podiumd-tests-results"
# How long a green run of the tier counts in the ExternalsPodiumD test flow (the user, 2026-12-15); a tier not listed
# always runs. A deploy ends it earlier.
VALID_FOR = {"smoke": timedelta(hours=30), "full": timedelta(days=4)}


def deployment(releases: Sequence[dict[str, object]]) -> str:
    """Return the Helm releases as one comparable text: namespace/name:revision, sorted."""
    return " ".join(sorted(map(_release, releases)))


def _release(row: dict[str, object]) -> str:
    return f"{row['namespace']}/{row['name']}:{row['revision']}"


def record(kube: Kube, info: RunInfo) -> None:
    """Keep the run as the tier's latest: its id, end, outcome, suite commit and the deployment it ended on.

    A cluster that refuses the write only loses the record: the run's own results stand.
    """
    entry: cluster_records.Entry = {
        "run_id": info.run_id,
        "finished": info.finished,
        "outcome": info.outcome,
        "suite": info.suite_commit,
        "deployment": deployment(info.helm.get("end", [])),
    }
    try:
        cluster_records.write(kube, NAME, {info.tier: entry})
    except KubeError as exc:
        print(f"ConfigMap {NAME} not written: {exc}", file=sys.stderr)


def invalid_reason(kube: Kube, tier: str, current: str, now: datetime) -> str:
    """Return why the tier's latest run does not count for the current deployment; "" when it does."""
    limit = VALID_FOR.get(tier)
    if limit is None:
        return f"tier {tier} always runs"
    entry = cluster_records.read(kube, NAME).get(tier)
    if entry is None:
        return f"no {tier} run recorded in ConfigMap {NAME}"
    run = f"{tier} run {entry['run_id']} of {entry['finished']}"
    problems = (
        (entry["outcome"] != GREEN, f"is {entry['outcome']}"),
        (now - datetime.fromisoformat(str(entry["finished"])) > limit, f"is older than {limit}"),
        (entry["deployment"] != current, "ran on another deployment"),
    )
    return next((f"{run} {problem}" for found, problem in problems if found), "")
