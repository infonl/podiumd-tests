"""Tier presets: what `podiumd-tests run --tier X` and `podiumd-tests check-env` select."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Tier:
    """Test paths and marker expression of one tier."""

    paths: tuple[str, ...]
    marker_expression: str
    description: str
    # Run on pytest-xdist workers (profile setting pytest_workers).
    parallel: bool = False
    # Only reads: takes no lock and needs no bootstrapped infra.
    read_only: bool = False


TIERS: dict[str, Tier] = {
    "smoke": Tier(("tests/smoke",), "not destructive", "read-only: is it up and wired", parallel=True, read_only=True),
    "core": Tier(
        ("tests/smoke", "tests/component", "tests/integration"),
        "(smoke or core) and not destructive",
        "smoke plus the key user flows",
        parallel=True,
    ),
    "full": Tier(
        ("tests/smoke", "tests/component", "tests/integration"),
        "not destructive",
        "smoke, component and integration",
        parallel=True,
    ),
    "perf": Tier(("tests/perf",), "perf", "response-time thresholds (Locust)"),
    "cve": Tier(
        ("tests/cve-scenarios",), "not destructive", "read-only: is a triaged CVE exploitable here", read_only=True
    ),
    "chaos": Tier(
        ("tests/smoke", "tests/component", "tests/integration"),
        "destructive",
        "destructive and chaos tests; opt-in",
        parallel=True,
    ),
}
CHECK_ENV = "check-env"
# The run tiers and check-env, which is no tier: every profile may run it.
SELECTIONS: dict[str, Tier] = {
    **TIERS,
    CHECK_ENV: Tier(
        ("tests/smoke", "tests/component"),
        "check_env and not destructive",
        "read-only: is the environment healthy and set up right",
        parallel=True,
        read_only=True,
    ),
}
