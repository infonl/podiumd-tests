"""ITA as the klantcontactmedewerker: closing a contactverzoek, and the historie lists.

Ported from ITA's own Playwright suite (InterneTaakAfhandeling.EndToEndTest), as the API calls of its pages.
"""

from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from podiumd_tests.bootstrap.steps import ITA_GROEP
from podiumd_tests.ita import afdeling_or_groep_historie
from podiumd_tests.ita import afgehandeld
from podiumd_tests.ita import answer_body
from podiumd_tests.ita import assign_to_me
from podiumd_tests.ita import close_with_klantcontact
from podiumd_tests.ita import make_contactverzoek
from podiumd_tests.ita import my_afdelingen_and_groepen
from podiumd_tests.ita import my_internetaken
from podiumd_tests.ita import uuids
from podiumd_tests.json_data import entries
from podiumd_tests.responses import expect_status
from podiumd_tests.seed.openklant import clean_up_klantcontacten
from podiumd_tests.seed.openklant import close_internetaak
from podiumd_tests.seed.openklant import klantcontact_body
from podiumd_tests.seed.openklant import klantcontacten_about
from podiumd_tests.seed.openklant import make_actor
from podiumd_tests.workloads import is_older_than

if TYPE_CHECKING:
    from collections.abc import Callable

    import requests

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [pytest.mark.component, pytest.mark.ui, pytest.mark.requires("ita", "openklant", "objecten", "keycloak")]

SCENARIOS = "upstream interne-taak-afhandeling/ITA InterneTaakAfhandeling.EndToEndTest/Contactverzoek/ContactverzoekScenarios.cs"
NAVIGATIE = (
    "upstream interne-taak-afhandeling/ITA InterneTaakAfhandeling.EndToEndTest/Contactverzoek/"
    "AlleContactverzoekenNavigatieScenarios.cs"
)
# ITA 3.5.0 gives a closed contactverzoek no urgentie in its lists (ITA#564).
NO_URGENTIE_WHEN_CLOSED = (3, 5, 0)


def close_contactverzoek(
    ita: requests.Session, urls: dict[str, str], openklant: ApiClient, registry: ResourceRegistry, taak: JsonObject
) -> str:
    """Close the internetaak in ITA with a contactmoment that succeeded; the contactmoment's onderwerp."""
    onderwerp = registry.tagged(f"afsluiten-{taak['nummer']}")
    clean_up_klantcontacten(openklant, registry, onderwerp)
    contactmoment = klantcontact_body(registry, onderwerp=onderwerp, indicatieContactGelukt=True)
    close_with_klantcontact(ita, urls["ita"], answer_body(taak, contactmoment))
    return onderwerp


@pytest.mark.tc("ITA-013", "ITA-024", "ITA-026")
@pytest.mark.source(
    "TA interaction/74-ita-claim-flow.spec.ts",
    "Checks a KCC employee can claim an open internetaak in ITA, which assigns it to their own actor.",
)
@pytest.mark.source(
    "TA regression/73-ita-assigned-list.spec.ts",
    "Checks ITA's assigned-to-me list, the werkbak where a KCC employee sees their daily work.",
)
@pytest.mark.source(SCENARIOS, "Opslaan en afsluiten sets the contactverzoek verwerkt, with afgehandeldOp.")
@pytest.mark.source(SCENARIOS, "An unassigned contactverzoek, assigned to oneself and closed, is in Mijn historie.")
@pytest.mark.source(NAVIGATIE, "Mijn historie shows when a closed contactverzoek was afgehandeld.")
@pytest.mark.scenario("""
    Given the KCC medewerker is logged in to ITA
    And an unassigned contactverzoek in Open Klant
    When the medewerker assigns it to themselves
    Then the contactverzoek is assigned in Open Klant and on the medewerker's own list in ITA
    When the medewerker closes it with a contactmoment that succeeded
    Then the contactverzoek is verwerkt in Open Klant, with the moment it was afgehandeld
    And the contactmoment is in Open Klant, marked gelukt
    And the contactverzoek left the medewerker's open list for Mijn historie
    And Mijn historie shows the moment it was afgehandeld instead of an urgentie
""")
def test_closing_a_contactverzoek_moves_it_to_mijn_historie(
    ita: requests.Session,
    urls: dict[str, str],
    openklant: ApiClient,
    registry: ResourceRegistry,
    internetaak: JsonObject,
    podiumd_env: Environment,
) -> None:
    """Closing sets the internetaak verwerkt with afgehandeldOp; Mijn historie lists it with that afgehandeldOp."""
    assign_to_me(ita, urls["ita"], internetaak)
    assert entries(openklant.get(f"internetaken/{internetaak['uuid']}")["toegewezenAanActoren"])
    assert internetaak["uuid"] in uuids(my_internetaken(ita, urls["ita"]))
    onderwerp = close_contactverzoek(ita, urls, openklant, registry, internetaak)
    closed = openklant.get(f"internetaken/{internetaak['uuid']}")
    assert (closed["status"], bool(closed.get("afgehandeldOp"))) == ("verwerkt", True), closed
    assert [k["indicatieContactGelukt"] for k in klantcontacten_about(openklant, onderwerp)] == [True]
    assert internetaak["uuid"] not in uuids(my_internetaken(ita, urls["ita"]))
    historie = [t for t in my_internetaken(ita, urls["ita"], afgerond=True) if t.get("uuid") == internetaak["uuid"]]
    assert [afgehandeld(t) for t in historie] == [afgehandeld(closed)]
    if not is_older_than(podiumd_env, "ita", NO_URGENTIE_WHEN_CLOSED):
        assert [t.get("urgentie") for t in historie] == [None]


@pytest.mark.provokes_errors("ita")
@pytest.mark.xfail(
    strict=True,
    reason="[ita-5] ITA 3.3.4 closes a contactverzoek with an empty informatie (KlantcontactRequest.Inhoud is optional; "
    "only the frontend requires it); not yet reported upstream",
)
@pytest.mark.source(SCENARIOS, "Informatie is mandatory when closing a contactverzoek, even for Contact niet gelukt.")
@pytest.mark.scenario("""
    Given the KCC medewerker has assigned a contactverzoek to themselves in ITA
    When the medewerker closes it with a contactmoment without informatie
    Then ITA refuses it as a bad request
    And the contactverzoek stays open in Open Klant
""")
def test_closing_without_informatie_is_refused(
    ita: requests.Session,
    urls: dict[str, str],
    openklant: ApiClient,
    registry: ResourceRegistry,
    internetaak: JsonObject,
) -> None:
    """close-with-klantcontact with an empty inhoud answers 400; the internetaak stays te_verwerken."""
    assign_to_me(ita, urls["ita"], internetaak)
    onderwerp = registry.tagged(f"zonder-informatie-{internetaak['nummer']}")
    clean_up_klantcontacten(openklant, registry, onderwerp)
    contactmoment = klantcontact_body(registry, onderwerp=onderwerp, inhoud="", indicatieContactGelukt=False)
    response = ita.post(
        f"{urls['ita']}/api/internetaken/close-with-klantcontact", json=answer_body(internetaak, contactmoment)
    )
    expect_status(response, HTTPStatus.BAD_REQUEST)
    assert openklant.get(f"internetaken/{internetaak['uuid']}")["status"] == "te_verwerken"


# Intermittent: 1 in 259 full runs; a parallel test's cleanup deletes its klantcontacten while ITA builds the list.
@pytest.mark.tc("ITA-026")
@pytest.mark.xfail(
    strict=False,
    reason="[ita-4] ITA 3.3.4 answers 500 for Mijn historie when a listed contactverzoek is deleted before it fetches "
    "its klantcontact; not yet reported upstream",
)
@pytest.mark.source(SCENARIOS, "Mijn historie lists the contactverzoek assigned and closed last on top.")
@pytest.mark.scenario("""
    Given the KCC medewerker is logged in to ITA
    And two contactverzoeken the medewerker assigned to themselves one after the other
    When the medewerker closes both in the same order
    Then Mijn historie lists the second above the first
""")
def test_mijn_historie_lists_the_latest_first(
    ita: requests.Session,
    urls: dict[str, str],
    openklant: ApiClient,
    objecten: ApiClient,
    registry: ResourceRegistry,
    logboek_type: str,
) -> None:
    """Mijn historie orders the closed contactverzoeken newest first (ITA sorts on toegewezenOp)."""
    taken = [make_contactverzoek(openklant, objecten, registry, logboek_type) for _ in range(2)]
    for taak in taken:
        assign_to_me(ita, urls["ita"], taak)
    for taak in taken:
        close_contactverzoek(ita, urls, openklant, registry, taak)
    ours = uuids(taken)
    historie = [uuid for uuid in uuids(my_internetaken(ita, urls["ita"], afgerond=True)) if uuid in ours]
    assert historie == list(reversed(ours))


@pytest.mark.tc("ITA-023", "ITA-028")
@pytest.mark.parametrize(("soort", "objecttype"), [("afdeling", "afd"), ("groep", "grp")])
@pytest.mark.source(SCENARIOS, "Afdelings- and Groephistorie list the closed contactverzoeken of an afdeling or groep.")
@pytest.mark.source(NAVIGATIE, "The Afdelingshistorie shows when a closed contactverzoek was afgehandeld.")
@pytest.mark.scenario("""
    Given the KCC medewerker is logged in to ITA
    And an open and a closed contactverzoek of an afdeling or groep
    When the medewerker opens the Afdelings- or Groephistorie of it
    Then ITA lists the closed contactverzoek with the moment it was afgehandeld instead of an urgentie
    And not the open one
    And lists the open one among the afdeling's or groep's open contactverzoeken
""")
def test_afdelings_and_groepshistorie_list_the_closed_contactverzoeken(
    ita: requests.Session,
    urls: dict[str, str],
    openklant: ApiClient,
    objecten: ApiClient,
    registry: ResourceRegistry,
    logboek_type: str,
    soort: str,
    objecttype: str,
    podiumd_env: Environment,
) -> None:
    """ITA's afdelingen-groepen overview lists an afdeling's or groep's verwerkt internetaken with afgehandeldOp."""
    naam = registry.tagged(soort)
    actor = make_actor(openklant, registry, "organisatorische_eenheid", naam, objecttype)
    taken = [make_contactverzoek(openklant, objecten, registry, logboek_type, [actor]) for _ in range(2)]
    open_taak, closed_taak = taken
    closed = close_internetaak(openklant, closed_taak)
    historie = afdeling_or_groep_historie(ita, urls["ita"], naam)
    assert [afgehandeld(t) for t in historie] == [afgehandeld(closed)]
    if not is_older_than(podiumd_env, "ita", NO_URGENTIE_WHEN_CLOSED):
        assert [t.get("urgentie") for t in historie] == [None]
    assert uuids(afdeling_or_groep_historie(ita, urls["ita"], naam, afgerond=False)) == uuids([open_taak])


@pytest.mark.source(SCENARIOS, "The Afdelingshistorie offers the medewerker's own afdelingen and groepen to choose.")
@pytest.mark.scenario("""
    Given the KCC medewerker is a member of a groep in the Objecten register
    When the medewerker opens the Afdelingshistorie in ITA
    Then ITA offers that groep to choose
""")
def test_afdelingshistorie_offers_the_medewerkers_groepen(
    ita: requests.Session, urls: dict[str, str], need_bootstrap: Callable[..., None]
) -> None:
    """ITA's gebruiker-groepen-and-afdelingen names the groep of the KCC user's Medewerker object."""
    need_bootstrap("objecten-medewerker-kcc")
    assert ITA_GROEP in my_afdelingen_and_groepen(ita, urls["ita"])
