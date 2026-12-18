"""Open Zaak's handelingen: a zaak, document or besluit with its links, or a zaak change with its status, in one call."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from podiumd_tests.json_data import entries
from podiumd_tests.json_data import section
from podiumd_tests.seed.openzaak import BESLUITEN
from podiumd_tests.seed.openzaak import ZAKEN
from podiumd_tests.seed.openzaak import make_document
from podiumd_tests.seed.openzaak import make_rol
from podiumd_tests.seed.openzaak import make_zaak
from podiumd_tests.seed.openzaak import registreer_document
from podiumd_tests.seed.openzaak import registreer_zaak
from podiumd_tests.seed.openzaak import run_handelingen
from podiumd_tests.seed.openzaak import today
from podiumd_tests.seed.openzaak import verwerk_besluit
from podiumd_tests.sources import GEGEVENSLAAG

if TYPE_CHECKING:
    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.seed.openzaak import ZaaktypeParts
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [pytest.mark.component, pytest.mark.requires("openzaak")]


@pytest.mark.source(GEGEVENSLAAG, "zaak_registreren writes a zaak with its status, rollen and links in one call.")
@pytest.mark.scenario("""
    Given a document in Open Zaak
    When a zaak is registered in one call with a status, an initiator, a zaakobject and the document
    Then the zaak reads back with that status
    And its rollen, zaakobjecten and documents are the ones of the call
""")
def test_zaak_registreren_creates_the_zaak_with_its_parts(
    openzaak: ApiClient, registry: ResourceRegistry, parts: ZaaktypeParts
) -> None:
    """POST zaak_registreren creates the zaak, its status, rol, zaakobject and zaakinformatieobject."""
    document = make_document(openzaak, registry, parts.informatieobjecttype)
    created = registreer_zaak(openzaak, registry, parts, document)
    zaak = openzaak.get(str(section(created, "zaak")["url"]))
    assert zaak["status"] == section(created, "status")["url"]
    for resource in ("rollen", "zaakobjecten", "zaakinformatieobjecten"):
        stored = [item["url"] for item in openzaak.list(f"{ZAKEN}/{resource}", {"zaak": str(zaak["url"])})]
        assert stored == [item["url"] for item in entries(created[resource])], resource
    assert [item["informatieobject"] for item in entries(created["zaakinformatieobjecten"])] == [document["url"]]


@pytest.mark.source(
    GEGEVENSLAAG,
    "zaak_opschorten, zaak_verlengen, zaak_bijwerken and zaak_afsluiten each change a zaak and set a status.",
)
@pytest.mark.scenario("""
    Given a zaak with an initiator in Open Zaak
    When it is suspended, extended, updated and closed, each in one call with a status
    Then the zaak is suspended with the reason, extended by the duur, has the new toelichting and keeps its initiator
    And it is closed today with the resultaat and the eindstatus
""")
def test_handelingen_change_the_zaak_and_set_a_status(
    openzaak: ApiClient, registry: ResourceRegistry, closable: ZaaktypeParts
) -> None:
    """zaak_opschorten, zaak_verlengen, zaak_bijwerken and zaak_afsluiten store their change and their status."""
    zaak = make_zaak(openzaak, registry, closable.zaaktype)
    rol = make_rol(openzaak, registry, zaak, closable.roltypen["initiator"], inpBsn="999990019")
    answers = run_handelingen(openzaak, registry, zaak, closable)
    stored = openzaak.get(str(zaak["url"]))
    opschorting = section(stored, "opschorting")
    assert (opschorting["indicatie"], opschorting["reden"]) == (True, registry.tagged("opschorting"))
    assert section(stored, "verlenging") == {"duur": "P5D", "reden": registry.tagged("verlenging")}
    assert stored["toelichting"] == registry.tagged("bijgewerkt")
    assert [item["url"] for item in openzaak.list(f"{ZAKEN}/rollen", {"zaak": str(zaak["url"])})] == [rol["url"]]
    statussen = {item["url"] for item in openzaak.list(f"{ZAKEN}/statussen", {"zaak": str(zaak["url"])})}
    assert statussen == {section(answer, "status")["url"] for answer in answers.values()}
    afgesloten = answers["zaak_afsluiten"]
    assert stored["status"] == section(afgesloten, "status")["url"]
    assert stored["resultaat"] == section(afgesloten, "resultaat")["url"]
    assert stored["einddatum"] == today()


@pytest.mark.source(
    GEGEVENSLAAG, "document_registreren and besluit_verwerken write a document or a besluit with its links in one call."
)
@pytest.mark.scenario("""
    Given a zaak in Open Zaak
    When a document is registered on the zaak in one call
    And a besluit on the zaak is processed with that document in one call
    Then the zaak lists the document and the besluit
    And the besluit lists the document
""")
def test_document_registreren_and_besluit_verwerken_link_to_the_zaak(
    openzaak: ApiClient, registry: ResourceRegistry, parts: ZaaktypeParts
) -> None:
    """POST document_registreren and besluit_verwerken create the document, besluit and their links."""
    zaak = make_zaak(openzaak, registry, parts.zaaktype)
    registered = registreer_document(openzaak, registry, zaak, parts.informatieobjecttype)
    document = section(registered, "enkelvoudiginformatieobject")
    besluit = section(verwerk_besluit(openzaak, registry, zaak, parts.besluittype, document), "besluit")
    links = openzaak.list(f"{ZAKEN}/zaakinformatieobjecten", {"zaak": str(zaak["url"])})
    assert [link["url"] for link in links] == [section(registered, "zaakinformatieobject")["url"]]
    assert [link["informatieobject"] for link in links] == [document["url"]]
    assert [item["besluit"] for item in openzaak.list(f"{zaak['url']}/besluiten")] == [besluit["url"]]
    besluit_links = openzaak.list(f"{BESLUITEN}/besluitinformatieobjecten", {"besluit": str(besluit["url"])})
    assert [link["informatieobject"] for link in besluit_links] == [document["url"]]
