"""ZAC with run-tagged zaaktypen in its own catalogus: the zaakafhandelparameters list and the inrichtingscheck, which
ZAC computes for the zaaktypen of that catalogus only.

Tests run only where profile setting zac_catalogus_writes allows them to publish there.
"""

from __future__ import annotations

import dataclasses
import functools

from typing import TYPE_CHECKING

import pytest

from podiumd_tests.bootstrap.bpmn import ZacBpmnProcess
from podiumd_tests.bootstrap.bpmn import uuid_of
from podiumd_tests.bootstrap.steps import ADMIN
from podiumd_tests.defects import symptom
from podiumd_tests.json_data import entries
from podiumd_tests.json_data import section
from podiumd_tests.json_data import strings
from podiumd_tests.seed.catalogi import CATALOGUS_TYPES
from podiumd_tests.seed.openzaak import today
from podiumd_tests.seed.zac_zaaktype import ZAC_TYPES
from podiumd_tests.seed.zac_zaaktype import publish_zac_zaaktype
from podiumd_tests.wait import wait_until
from podiumd_tests.workloads import expect_defect
from podiumd_tests.workloads import is_older_than
from podiumd_tests.workloads import skip_older_than
from podiumd_tests.zac import HEROPEND
from podiumd_tests.zac import clear_ztc_cache
from podiumd_tests.zac import configure_zaaktype
from podiumd_tests.zac import get_page
from podiumd_tests.zac import inrichtingscheck_problems
from podiumd_tests.zac import inrichtingschecks
from podiumd_tests.zac import is_eformulier_kanaal_present
from podiumd_tests.zac import read_zaakafhandelparameters
from podiumd_tests.zac import user_groups
from podiumd_tests.zac import zaakafhandelparameters_page
from podiumd_tests.zac import zaakafhandelparameters_rows

if TYPE_CHECKING:
    from collections.abc import Callable

    import requests

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [
    pytest.mark.component,
    # A throwaway zaaktype is deleted with a Django snippet.
    pytest.mark.requires("zac", "openzaak", "keycloak", "cluster"),
    pytest.mark.xdist_group("zac-catalogus"),
    pytest.mark.source(
        "podiumd-tests",
        "ZAC team's regression scenarios before PodiumD 4.10 (docs/research/zac-scenario-gaps.md, beheer-zaps).",
    ),
]

# Seconds ZAC takes to list a zaaktype Open Zaak published: its zaaktype notificatie clears ZAC's cache.
LIST_TIMEOUT = 60


def _listed(zac: requests.Session, zac_url: str, zaaktype: JsonObject) -> JsonObject | None:
    """Return ZAC's row of the zaaktype version in its list of zaakafhandelparameters; None when not listed."""
    found = zaakafhandelparameters_rows(zac, zac_url, str(zaaktype["identificatie"]))
    return next((item for item in found if section(item, "zaaktype").get("uuid") == uuid_of(zaaktype["url"])), None)


# ZAC's one zaakafhandelparameters resource, which reads no resultaattypen for its list (#7476, zac-9).
ONE_PARAMETERS_RESOURCE = (5, 11, 0)


@pytest.mark.tc("FB-011")
@pytest.mark.source(
    "podiumd-tests",
    "zac-9: a configuration whose resultaattype no longer exists in Open Zaak must not break ZAC's list.",
)
@pytest.mark.parametrize("archiefactietermijn", [True, False], ids=["met-archieftermijn", "zonder-archieftermijn"])
@pytest.mark.scenario("""
    Given ZAC's own catalogus in Open Zaak
    When a new zaaktype is published there, with or without archieftermijn on its resultaattype
    Then the beheerder finds it in ZAC's list of zaakafhandelparameters, not configured and without creatiedatum
    And its zaakafhandelparameters offer the afzenders gemeente and medewerker
    When the beheerder saves them
    Then the list shows today as their creatiedatum
    When their niet-ontvankelijk resultaattype is deleted in Open Zaak
    Then the list still shows the zaaktype with that creatiedatum
    And its zaakafhandelparameters open without a niet-ontvankelijk resultaattype
""")
def test_new_zaaktype_in_zacs_catalogus_is_listed(  # fixtures
    request: pytest.FixtureRequest,
    podiumd_env: Environment,
    zac: requests.Session,
    urls: dict[str, str],
    openzaak: ApiClient,
    test_zaaktype: JsonObject,
    eigen_catalogus: JsonObject,
    registry: ResourceRegistry,
    *,
    archiefactietermijn: bool,
) -> None:
    """GET zaakafhandelparameters lists a zaaktype published in ZAC's catalogus, without a cache clear, also once its
    niet-ontvankelijk resultaattype is gone."""
    expect_defect(
        request,
        podiumd_env,
        "zac",
        lambda version: version < ONE_PARAMETERS_RESOURCE,
        reason="[zac-9] ZAC before 5.11.0 answers 404 for a zaaktype whose niet-ontvankelijk resultaattype is gone;"
        " fixed in ZAC 5.11.0 (#7476)",
    )
    types = dataclasses.replace(ZAC_TYPES, archiefactietermijn=archiefactietermijn)
    zaaktype = publish_zac_zaaktype(
        podiumd_env, openzaak, registry, test_zaaktype, types=types, catalogus=eigen_catalogus["url"]
    )
    zac_url, uuid = urls["zac"], uuid_of(zaaktype["url"])
    listed = wait_until(
        lambda: _listed(zac, zac_url, zaaktype), timeout=LIST_TIMEOUT, description=f"{zaaktype['omschrijving']} in ZAC"
    )
    assert (listed.get("id"), listed.get("creatiedatum"), listed.get("valide")) == (None, None, False)
    found = read_zaakafhandelparameters(zac, zac_url, uuid)
    assert {str(afzender.get("mail")) for afzender in entries(found.get("zaakAfzenders"))} == {"GEMEENTE", "MEDEWERKER"}
    saved = configure_zaaktype(zac, zac_url, uuid, user_groups(zac, zac_url)[0])
    configured = _listed(zac, zac_url, zaaktype) or {}
    assert str(configured.get("creatiedatum")).startswith(today())

    resultaattype = str(section(saved, "zaakNietOntvankelijkResultaattype")["naam"])
    CATALOGUS_TYPES.remove(podiumd_env, str(zaaktype["identificatie"]), resultaattype=resultaattype)
    clear_ztc_cache(zac, zac_url)
    with symptom():
        assert (_listed(zac, zac_url, zaaktype) or {}).get("creatiedatum") == configured["creatiedatum"]
        assert read_zaakafhandelparameters(zac, zac_url, uuid).get("zaakNietOntvankelijkResultaattype") is None


# From this release ZAC lists the zaakafhandelparameters in pages, with filters (#7972).
PAGED_LIST = (5, 13, 0)


def _uuids(rows: list[JsonObject]) -> list[str]:
    return [str(section(row, "zaaktype").get("uuid")) for row in rows]


@pytest.mark.source(
    "PZW Sprint 84 PZ-12505", "The list of zaakafhandelparameters no longer loads all at once but pages per 25."
)
@pytest.mark.scenario("""
    Given ZAC's own catalogus has a configured zaaktype and a new one that is not configured
    When the beheerder pages through ZAC's list of zaakafhandelparameters one row at a time
    Then the pages hold the rows of the whole list, in its order, and each page names its total
    And a filter on the zaaktype's identificatie lists only that zaaktype
    And a filter on valide or not valide splits the list, and the not valide part holds the new zaaktype
    And the list offers the identificaties of its zaaktypen as filter options
""")
def test_zaakafhandelparameters_list_pages_and_filters(
    podiumd_env: Environment,
    zac: requests.Session,
    urls: dict[str, str],
    openzaak: ApiClient,
    test_zaaktype: JsonObject,
    eigen_catalogus: JsonObject,
    registry: ResourceRegistry,
) -> None:
    """GET zaakafhandelparameters pages with page and rows, and filters on zaaktypeIdentificatie and isValide."""
    skip_older_than(podiumd_env, "zac", PAGED_LIST, "its list of zaakafhandelparameters has no pages or filters")
    zaaktype = publish_zac_zaaktype(podiumd_env, openzaak, registry, test_zaaktype, catalogus=eigen_catalogus["url"])
    zac_url = urls["zac"]
    wait_until(
        lambda: _listed(zac, zac_url, zaaktype), timeout=LIST_TIMEOUT, description=f"{zaaktype['omschrijving']} in ZAC"
    )
    listed = zaakafhandelparameters_rows(zac, zac_url)
    read_page = functools.partial(zaakafhandelparameters_page, zac, zac_url)
    pages = [read_page(page=page, rows=1) for page in range(len(listed) + 1)]
    assert {page["totaal"] for page in pages} == {len(listed)}
    assert [_uuids(entries(page["resultaten"])) for page in pages] == [[uuid] for uuid in _uuids(listed)] + [[]]
    mine = read_page(zaaktypeIdentificatie=str(zaaktype["identificatie"]))
    assert (_uuids(entries(mine["resultaten"])), mine["totaal"]) == ([uuid_of(zaaktype["url"])], 1)
    split = {
        valide: _uuids(entries(read_page(isValide=str(valide).lower(), rows=len(listed))["resultaten"]))
        for valide in (True, False)
    }
    assert split == {valide: _uuids([row for row in listed if row.get("valide") is valide]) for valide in (True, False)}
    assert uuid_of(zaaktype["url"]) in split[False]
    options = {str(option.get("identificatie")) for option in entries(pages[0].get("filterZaaktypes"))}
    assert options == {str(section(row, "zaaktype").get("identificatie")) for row in listed}


# What a broken zaaktype lacks, as ZAC's inrichtingscheck reports it (inrichtingscheck_problems), and its types.
BELANGHEBBENDE = ("Belanghebbende", "belanghebbende")
BROKEN = {
    "aantalBehandelaarroltypen=0": dataclasses.replace(
        ZAC_TYPES, roltypen=(("Initiator", "initiator"), BELANGHEBBENDE)
    ),
    "aantalInitiatorroltypen=0": dataclasses.replace(
        ZAC_TYPES, roltypen=(("Behandelaar", "behandelaar"), BELANGHEBBENDE)
    ),
    "statustypeAanvullendeInformatieVereist": dataclasses.replace(
        ZAC_TYPES, statustypen=("Intake", "In behandeling", HEROPEND, "Afgerond")
    ),
    "aantalInitiatorroltypen=2": dataclasses.replace(
        ZAC_TYPES, roltypen=(*ZAC_TYPES.roltypen, ("Aanvrager", "initiator"))
    ),
    "statustypeAfgerondLaatsteVolgnummer": dataclasses.replace(
        ZAC_TYPES, statustypen=("Intake", "Wacht op aanvullende informatie", HEROPEND, "Afgerond", "In behandeling")
    ),
    # Only one of the two parts of zaakspecifieke autorisatie.
    "heeftWaarschuwingen": dataclasses.replace(ZAC_TYPES, eigenschappen=("ZAAK_GEAUTORISEERD",)),
}


@pytest.mark.source(
    "PZW Sprint 84 PZ-12506",
    "The inrichtingscheck pages per 25 zaaktypen and filters on the title text and on goedgekeurd or not.",
)
@pytest.mark.scenario("""
    Given ZAC's own catalogus has a zaaktype with every statustype and roltype ZAC needs
    And broken ones without roltype Behandelaar, without or with two roltypen Initiator
    And one without statustype Wacht op aanvullende informatie, one with Afgerond before the last statustype
    And one with only the eigenschap of zaakspecifieke autorisatie
    When the beheerder runs ZAC's inrichtingscheck
    Then it reports each broken zaaktype for what it lacks, besides what the complete one lacks
    And it finds the communicatiekanaal E-formulier, which it checks once, not per zaaktype
    And its filter on Aandacht nodig lists each broken zaaktype, In orde none, and a search on one omschrijving only it
""")
def test_inrichtingscheck_reports_what_a_broken_zaaktype_lacks(
    podiumd_env: Environment,
    zac: requests.Session,
    urls: dict[str, str],
    openzaak: ApiClient,
    test_zaaktype: JsonObject,
    eigen_catalogus: JsonObject,
    registry: ResourceRegistry,
) -> None:
    """ZAC's inrichtingscheck reports each broken zaaktype for its roltypen, statustypen or zaakspecifieke autorisatie.

    Two roltypen Behandelaar cannot be made: Open Zaak keeps a roltype omschrijving unique per zaaktype.
    """
    zaaktypen = {
        lacks: publish_zac_zaaktype(
            podiumd_env, openzaak, registry, test_zaaktype, types=types, catalogus=eigen_catalogus["url"]
        )["omschrijving"]
        for lacks, types in {"": ZAC_TYPES, **BROKEN}.items()
    }
    checks = {
        section(check, "zaaktype").get("omschrijving"): set(inrichtingscheck_problems(check))
        for check in inrichtingschecks(zac, urls["zac"])
    }
    complete = checks[zaaktypen[""]]
    assert {lacks: checks[omschrijving] - complete for lacks, omschrijving in zaaktypen.items()} == {
        lacks: {lacks} - {""} for lacks in zaaktypen
    }
    assert is_eformulier_kanaal_present(zac, urls["zac"])
    if is_older_than(podiumd_env, "zac", PAGED_LIST):
        return
    read_page = functools.partial(get_page, zac, f"{urls['zac']}/rest/health-check/zaaktypes")
    broken = {zaaktypen[lacks] for lacks in BROKEN}
    aandacht = read_page(status="AANDACHT_NODIG", rows=len(checks))
    assert broken <= {section(check, "zaaktype").get("omschrijving") for check in entries(aandacht["resultaten"])}
    in_orde = read_page(status="IN_ORDE", rows=len(checks))
    assert not broken & {section(check, "zaaktype").get("omschrijving") for check in entries(in_orde["resultaten"])}
    one = next(iter(broken))
    found = read_page(zoekterm=str(one))
    assert [section(check, "zaaktype").get("omschrijving") for check in entries(found["resultaten"])] == [one]


# ZAC reports a resultaattype whose brondatum it cannot derive from this release on (PZ-13306).
REPORTS_UNSUPPORTED_BRONDATUM = (5, 12, 0)


@pytest.mark.source(
    "PZW Sprint 83 PZ-13306",
    "The inrichtingscheck shows an error for a zaaktype with afhandelwijze 'Zaakobject' or 'Ander datumkenmerk'.",
)
@pytest.mark.scenario("""
    Given ZAC's own catalogus has a zaaktype with resultaattypen whose brondatum comes from a zaakobject
    And one from another datumkenmerk, and one from the afhandeling of the zaak
    When the beheerder runs ZAC's inrichtingscheck
    Then it names the zaakobject and ander datumkenmerk resultaattypen as an afhandelwijze ZAC does not support
""")
def test_inrichtingscheck_names_resultaattypen_with_an_unsupported_brondatum(  # the catalogus
    podiumd_env: Environment,
    zac: requests.Session,
    urls: dict[str, str],
    openzaak: ApiClient,
    test_zaaktype: JsonObject,
    eigen_catalogus: JsonObject,
    registry: ResourceRegistry,
) -> None:
    """resultaattypesMetNietOndersteundeBrondatum lists the resultaattypen with afleidingswijze zaakobject or
    ander_datumkenmerk."""
    skip_older_than(podiumd_env, "zac", REPORTS_UNSUPPORTED_BRONDATUM, "no check of the brondatum afleidingswijze")
    types = dataclasses.replace(ZAC_TYPES, afleidingswijzen=("zaakobject", "ander_datumkenmerk", "afgehandeld"))
    zaaktype = publish_zac_zaaktype(
        podiumd_env, openzaak, registry, test_zaaktype, types=types, catalogus=eigen_catalogus["url"]
    )
    checks = inrichtingschecks(zac, urls["zac"])
    mine = [c for c in checks if section(c, "zaaktype").get("omschrijving") == zaaktype["omschrijving"]]
    assert [sorted(strings(c.get("resultaattypesMetNietOndersteundeBrondatum"))) for c in mine] == [
        ["ander_datumkenmerk", "zaakobject"]
    ]
    assert [c.get("valide") for c in mine] == [False]


# ZAC leaves zaaktypen bound to BPMN out of its inrichtingscheck from this release on (PZ-11837).
SKIPS_BPMN_ZAAKTYPEN = (5, 11, 0)


@pytest.mark.source(
    "PZW Sprint 82 PZ-11837", "BPMN zaaktypen are no longer shown in or checked by the inrichtingscheck."
)
@pytest.mark.scenario("""
    Given ZAC's own catalogus has a zaaktype whose zaken ZAC handles with a BPMN process
    When the beheerder runs ZAC's inrichtingscheck
    Then from ZAC 5.11 the BPMN zaaktype is not in it, before 5.11 it is
""")
def test_inrichtingscheck_leaves_out_bpmn_zaaktypen(  # the catalogus and the BPMN process
    podiumd_env: Environment,
    zac: requests.Session,
    urls: dict[str, str],
    openzaak: ApiClient,
    test_zaaktype: JsonObject,
    eigen_catalogus: JsonObject,
    registry: ResourceRegistry,
    need_bootstrap: Callable[..., None],
) -> None:
    """ZAC's inrichtingscheck has no entry for a zaaktype bound to BPMN from ZAC 5.11 on."""
    need_bootstrap("zac-bpmn-process")
    zaaktype = publish_zac_zaaktype(podiumd_env, openzaak, registry, test_zaaktype, catalogus=eigen_catalogus["url"])
    ZacBpmnProcess(ADMIN).link_zaaktype(zac, urls["zac"], zaaktype)
    checks = inrichtingschecks(zac, urls["zac"])
    listed = {section(c, "zaaktype").get("uuid") for c in checks}
    assert (uuid_of(zaaktype["url"]) in listed) is is_older_than(podiumd_env, "zac", SKIPS_BPMN_ZAAKTYPEN)
