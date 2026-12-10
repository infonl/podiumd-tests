"""ZAC's search: date filters of one day."""

from __future__ import annotations

from datetime import date
from functools import partial
from typing import TYPE_CHECKING

import pytest

from podiumd_tests.wait import wait_until
from podiumd_tests.workloads import skip_older_than
from podiumd_tests.zac import INDEX_TIMEOUT
from podiumd_tests.zac_documents import uploaded_document
from podiumd_tests.zac_search import day_range
from podiumd_tests.zac_search import document_zoekresultaat
from podiumd_tests.zac_search import taak_zoekresultaat
from podiumd_tests.zac_search import zaak_query
from podiumd_tests.zac_search import zoekresultaat

if TYPE_CHECKING:
    from collections.abc import Callable

    import requests

    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.registry import ResourceRegistry

# ZAC updates its search index from Open Notificaties' notifications.
pytestmark = [pytest.mark.component, pytest.mark.requires("zac", "openzaak", "keycloak", "opennotificaties")]

# ZAC 5.13 (PZ-13370) counts a date filter's last day in: from today through today finds today's items.
WHOLE_LAST_DAY = (5, 13)


@pytest.mark.source(
    "PZW Sprint 84 PZ-13370",
    "Date filters from today through today show the taken, documents and zaken of today, not 0 results.",
)
@pytest.mark.scenario("""
    Given a zaak in ZAC, made today, with a taak whose fatale datum is today and a document of today
    When the behandelaar searches with a date filter from today through today
    Then the zaak is found on its startdatum
    And the taak on its creatiedatum and its fatale datum
    And the document on its creatiedatum
""")
def test_date_filter_of_one_day_finds_that_days_zaak_taak_and_document(  # fixtures
    zac: requests.Session,
    urls: dict[str, str],
    podiumd_env: Environment,
    zac_taken_zaak: Callable[[], JsonObject],
    start_taak: Callable[..., JsonObject],
    registry: ResourceRegistry,
) -> None:
    """A date filter whose from and through are today finds today's zaak, taak (creatie, fatale datum) and document."""
    skip_older_than(podiumd_env, "zac", WHOLE_LAST_DAY, "a date filter leaves out its last day")
    zac_url, today = urls["zac"], date.today().isoformat()  # noqa: DTZ011  # ZAC's local date
    zaak = zac_taken_zaak()
    taak = start_taak(zaak, fataledatum=today)
    document = uploaded_document(zac, zac_url, zaak, registry)
    zaak_by_start = {**zaak_query(zaak), "datums": {"STARTDATUM": day_range(today)}}
    probes = {
        "zaak STARTDATUM": partial(zoekresultaat, zac, zac_url, str(zaak["uuid"]), zaak_by_start),
        **{
            f"taak {veld}": partial(taak_zoekresultaat, zac, zac_url, taak, {veld: day_range(today)})
            for veld in ("TAAK_CREATIEDATUM", "TAAK_FATALEDATUM")
        },
        "document INFORMATIEOBJECT_CREATIEDATUM": partial(
            document_zoekresultaat, zac, zac_url, document, {"INFORMATIEOBJECT_CREATIEDATUM": day_range(today)}
        ),
    }
    for name, probe in probes.items():
        wait_until(probe, timeout=INDEX_TIMEOUT, description=f"the {name} filter of today finding it")
