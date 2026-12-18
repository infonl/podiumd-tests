"""Fixtures for Open Archiefbeheer: a session per role, its API root and a closed zaak in its cache."""

from __future__ import annotations

from datetime import UTC
from datetime import datetime
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from podiumd_tests.oab import API
from podiumd_tests.oab import cache_for_test
from podiumd_tests.oab import due_date
from podiumd_tests.oab import expect_audit_log_lag
from podiumd_tests.oab import expect_documents_kept
from podiumd_tests.oab import login
from podiumd_tests.oab import set_config
from podiumd_tests.seed.openzaak import close_zaak
from podiumd_tests.seed.openzaak import make_zaak

if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Iterator

    import requests

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.openzaak import ZaaktypeParts
    from podiumd_tests.seed.registry import ResourceRegistry


@pytest.fixture(name="oab")
def fixture_oab(podiumd_env: Environment, need_bootstrap: Callable[..., None]) -> Callable[[str], requests.Session]:
    """A logged-in session per role, made once per test."""
    sessions: dict[str, requests.Session] = {}

    def session(role: str) -> requests.Session:
        if role not in sessions:
            need_bootstrap(f"openarchiefbeheer-user-{role}")
            sessions[role] = login(podiumd_env, role)
        return sessions[role]

    return session


@pytest.fixture(name="audit_log_lags")
def fixture_audit_log_lags(request: pytest.FixtureRequest, podiumd_env: Environment) -> None:
    """Expect open-archiefbeheer-15 from Open Archiefbeheer 2.2 on."""
    expect_audit_log_lag(request, podiumd_env)


@pytest.fixture(name="documents_kept")
def fixture_documents_kept(request: pytest.FixtureRequest, podiumd_env: Environment) -> None:
    """Expect open-archiefbeheer-8 below Open Archiefbeheer 2.2."""
    expect_documents_kept(request, podiumd_env)


@pytest.fixture(name="api")
def fixture_api(urls: dict[str, str]) -> str:
    """OAB's API root."""
    return urls["openarchiefbeheer"] + API


@pytest.fixture(name="closed_zaak")
def fixture_closed_zaak(
    podiumd_env: Environment, openzaak: ApiClient, registry: ResourceRegistry, parts: ZaaktypeParts
) -> Callable[..., JsonObject]:
    """Makes a zaak of the test that ended two days ago with archiefnominatie vernietigen, in OAB's zaken cache.

    Its archiefactiedatum is yesterday, not ten years ahead: queue_destruction accepts it. Keyword fields set other
    zaak fields (archiefactiedatum None: none); of, the types of another zaaktype.
    """
    if not parts.resultaattypen:
        pytest.skip("test zaaktype has no resultaattype (Selectielijst API was unreachable at bootstrap)")
    return lambda of=None, **fields: _closed_zaak(podiumd_env, openzaak, registry, of or parts, **fields)


@pytest.fixture(name="zaak")
def fixture_zaak(closed_zaak: Callable[..., JsonObject]) -> JsonObject:
    """One closed zaak of the test, in OAB's zaken cache."""
    return closed_zaak()


def _closed_zaak(
    podiumd_env: Environment,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    parts: ZaaktypeParts,
    **fields: object,
) -> JsonObject:
    gezet = datetime.now(UTC) - timedelta(days=2)
    zaak = close_zaak(openzaak, make_zaak(openzaak, registry, parts.zaaktype), parts, gezet)
    changed = {"archiefactiedatum": due_date(), **fields}
    zaak = openzaak.request("PATCH", str(zaak["url"]), HTTPStatus.OK, json=changed).json()
    cache_for_test(podiumd_env, registry, [str(zaak["url"])])
    return zaak


@pytest.fixture(name="oab_config")
def fixture_oab_config(podiumd_env: Environment) -> Iterator[Callable[..., None]]:
    """set(model, **fields): change OAB's global ArchiveConfig or EmailConfig for this test; the old values come back."""
    old: dict[str, dict[str, object]] = {}

    def change(model: str, **fields: object) -> None:
        for field, value in set_config(podiumd_env, model, fields).items():
            old.setdefault(model, {}).setdefault(field, value)

    yield change
    for model, fields in old.items():
        set_config(podiumd_env, model, fields)
