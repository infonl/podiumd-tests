"""KISS's BRP protocollering headers, as the BRP mock's log shows them for each BRP call."""

from __future__ import annotations

import time

from typing import TYPE_CHECKING

import pytest

from podiumd_tests.basisregistraties import BRP_MOCK_LOG
from podiumd_tests.basisregistraties import EREBOS
from podiumd_tests.basisregistraties import BrpCall
from podiumd_tests.basisregistraties import wait_for_brp_call
from podiumd_tests.bootstrap.steps import KCC
from podiumd_tests.kcc import kiss_brp_headers
from podiumd_tests.kcc import kiss_brp_personen

if TYPE_CHECKING:
    from collections.abc import Callable

    import requests

    from podiumd_tests.bootstrap.keycloak import KeycloakUser
    from podiumd_tests.environment import Environment

pytestmark = [
    pytest.mark.component,
    pytest.mark.requires("kiss", "keycloak", "cluster"),
    pytest.mark.source(
        "upstream klantinteractie-servicesysteem/KISS-frontend docs/installation/configuratie.md",
        "KISS sends the medewerker in HAAL_CENTRAAL_USER_HEADER_NAME and each HAAL_CENTRAAL_CUSTOM_HEADERS__ header "
        "with its BRP calls, a __<zoektype> one only with that zoektype.",
    ),
]

RAADPLEEG = "RaadpleegMetBurgerservicenummer"
ZOEK_NAAM_GEBOORTEDATUM = "ZoekMetGeslachtsnaamEnGeboortedatum"
QUERIES = {
    RAADPLEEG: {"burgerservicenummer": [EREBOS]},
    ZOEK_NAAM_GEBOORTEDATUM: {"geslachtsnaam": "Kierkegaard", "geboortedatum": "1931-07-06"},
}


@pytest.mark.scenario("""
    Given KISS sends BRP protocollering headers
    When the KCC medewerker looks up a person by BSN and searches one by geslachtsnaam and geboortedatum
    Then KISS sends with each search the headers its configuration sets, the doelbinding per kind of search
    And names the medewerker as gebruiker
""")
def test_brp_calls_carry_the_configured_protocollering_headers(
    podiumd_env: Environment, kiss_session: Callable[[KeycloakUser], requests.Session], urls: dict[str, str]
) -> None:
    """KISS sends its HAAL_CENTRAAL_CUSTOM_HEADERS__ and the medewerker in HAAL_CENTRAAL_USER_HEADER_NAME."""
    expected = {query_type: kiss_brp_headers(podiumd_env, KCC, query_type) for query_type in QUERIES}
    kiss = kiss_session(KCC)
    started = time.monotonic()
    for query_type, query in QUERIES.items():
        kiss_brp_personen(kiss, urls["kiss"], {"type": query_type, **query, "fields": ["burgerservicenummer"]})
    for query_type, headers in expected.items():
        wait_for_brp_call(podiumd_env, BRP_MOCK_LOG, started, BrpCall(query_type, headers))
