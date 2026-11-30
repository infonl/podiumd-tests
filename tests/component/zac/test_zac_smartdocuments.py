"""ZAC's SmartDocuments koppeling of a zaaktype: Document maken for a zaak and its taak.

Only the koppeling off: no environment has a SmartDocuments server.
"""

from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from podiumd_tests.defects import DefectSymptomError
from podiumd_tests.defects import symptom
from podiumd_tests.json_data import section
from podiumd_tests.responses import describe
from podiumd_tests.zac import change_zaakafhandelparameters
from podiumd_tests.zac import read_zaak
from podiumd_tests.zac import read_zaakafhandelparameters
from podiumd_tests.zac_documents import document_maken

if TYPE_CHECKING:
    import requests

    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.registry import ResourceRegistry

# ZAC 5.12 mails when the taak Aanvullende informatie starts (zac_taken.MAIL_TASKS).
pytestmark = [
    pytest.mark.component,
    # Fixture zac_taken_zaaktype: a throwaway zaaktype made known to PABC, one per run.
    pytest.mark.requires("zac", "openzaak", "keycloak", "pabc", "cluster", "mailpit"),
    pytest.mark.xdist_group("zac-taken-zaaktype"),
]

# ZAC's message when the zaaktype's SmartDocuments koppeling is off.
SMARTDOCUMENTS_UIT = "msg.error.smartdocuments.disabled"


@pytest.mark.source(
    "PZW Sprint 71 PZ-10532",
    "With the SmartDocuments koppeling off in the zaakafhandelparameters, ZAC offers no document maken for the zaak"
    " and the taak.",
)
@pytest.mark.scenario("""
    Given a zaaktype configured in ZAC with the SmartDocuments koppeling off, and a zaak of it with an open taak
    When the behandelaar opens the zaak or the taak, ZAC tells the screen that the koppeling is off
    And the behandelaar still asks ZAC to make a document for the zaak, and for the taak
    Then ZAC refuses both as a client error because SmartDocuments is off
""")
@pytest.mark.xfail(
    strict=True,
    raises=DefectSymptomError,
    reason="[zac-53] ZAC 5.9.1 and 5.12.0 answer 500 msg.error.smartdocuments.disabled to document maken with the"
    " SmartDocuments koppeling off; not yet reported upstream",
)
def test_smartdocuments_koppeling_off_makes_no_document(
    zac: requests.Session, urls: dict[str, str], taak: JsonObject, registry: ResourceRegistry
) -> None:
    """smartDocuments.enabledForZaaktype false: the zaak shows it, which hides Document maken; ZAC refuses to make one."""
    zac_url = urls["zac"]
    zaak = read_zaak(zac, zac_url, str(taak["zaakUuid"]))
    uuid = str(section(zaak, "zaaktype")["uuid"])
    koppeling = section(read_zaakafhandelparameters(zac, zac_url, uuid), "smartDocuments")
    change_zaakafhandelparameters(
        zac, zac_url, uuid, registry, smartDocuments={**koppeling, "enabledForZaaktype": False}
    )
    shown = section(section(read_zaak(zac, zac_url, str(zaak["uuid"])), "zaaktype"), "zaakafhandelparameters")
    assert section(shown, "smartDocuments").get("enabledForZaaktype") is False
    answers = {
        soort: document_maken(zac, zac_url, zaak, taak_id)
        for soort, taak_id in (("zaak", None), ("taak", str(taak["id"])))
    }
    described = {soort: describe(answer) for soort, answer in answers.items()}
    assert all(SMARTDOCUMENTS_UIT in answer.text for answer in answers.values()), described
    with symptom():
        assert all(_is_client_error(answer) for answer in answers.values()), described


def _is_client_error(response: requests.Response) -> bool:
    return HTTPStatus.BAD_REQUEST <= response.status_code < HTTPStatus.INTERNAL_SERVER_ERROR
