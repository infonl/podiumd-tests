"""ZAC: what a document added to a zaak keeps (metadata, vertrouwelijkheid, size), its conversion, its historie and the
zip download.

The zaak is of the zaaktype ZAC handles productaanvragen for; the test admin is ZAC beheerder of every domain.
The test of a closed zaak uses the BPMN test zaaktype, on which bootstrap's test users have one ZAC role each.
"""

from __future__ import annotations

import io
import zipfile

from datetime import UTC
from datetime import date
from datetime import datetime
from datetime import timedelta
from http import HTTPStatus
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from playwright.sync_api import expect

from podiumd_tests.defects import DefectSymptomError
from podiumd_tests.defects import symptom
from podiumd_tests.json_data import section
from podiumd_tests.json_data import strings
from podiumd_tests.responses import REFUSED
from podiumd_tests.responses import describe
from podiumd_tests.responses import expect_status
from podiumd_tests.seed.openzaak import CATALOGI
from podiumd_tests.sources import regressietestscript
from podiumd_tests.zac import ACCESS_CONTROL
from podiumd_tests.zac import LOGGED_IN_USER
from podiumd_tests.zac import MANUAL
from podiumd_tests.zac import ZAAK_RECHTEN
from podiumd_tests.zac import afsluiten
from podiumd_tests.zac_documents import DOCUMENTTYPEN
from podiumd_tests.zac_documents import FILES
from podiumd_tests.zac_documents import UPLOAD
from podiumd_tests.zac_documents import convert_to_pdf
from podiumd_tests.zac_documents import document_historie
from podiumd_tests.zac_documents import document_url
from podiumd_tests.zac_documents import documenttypen
from podiumd_tests.zac_documents import form_date
from podiumd_tests.zac_documents import max_file_size_mb
from podiumd_tests.zac_documents import nieuwe_versie
from podiumd_tests.zac_documents import taal
from podiumd_tests.zac_documents import upload
from podiumd_tests.zac_documents import upload_of_size
from podiumd_tests.zac_documents import uploaded_document
from podiumd_tests.zac_documents import zaak_documents
from podiumd_tests.zac_screens import admin_login

if TYPE_CHECKING:
    from collections.abc import Callable

    import requests

    from playwright.sync_api import Page

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [
    pytest.mark.component,
    pytest.mark.requires("zac", "openzaak"),
    pytest.mark.source(
        "podiumd-tests",
        "ZAC team's regression scenarios before PodiumD 4.10 (docs/research/zac-scenario-gaps.md, documenten-mail).",
    ),
]

# The vertrouwelijkheidaanduidingen of the ZGW APIs, as ZAC's document form sends them.
VERTROUWELIJKHEIDAANDUIDINGEN = (
    "OPENBAAR",
    "BEPERKT_OPENBAAR",
    "INTERN",
    "ZAAKVERTROUWELIJK",
    "VERTROUWELIJK",
    "CONFIDENTIEEL",
    "GEHEIM",
    "ZEER_GEHEIM",
)


@pytest.mark.source(
    "PZW Sprint 82 PZ-11746",
    "The zaak's documents list shows each document's identificatie, to tell same-named ones apart.",
)
@pytest.mark.scenario("""
    Given a zaak in ZAC
    When the behandelaar adds a document with diacritics and an emoji in its titel, beschrijving and auteur, in English
    Then the zaak's document has that titel, beschrijving, auteur and taal
    When the behandelaar adds a second document with the same titel
    Then the zaak's documents list shows each with its own identificatie
""")
def test_uploaded_document_keeps_its_metadata(
    zac: requests.Session, urls: dict[str, str], zac_zaak: Callable[..., JsonObject], registry: ResourceRegistry
) -> None:
    """Titel, beschrijving, auteur and taal are stored as sent, in UTF-8; same-named documents differ in identificatie."""
    zaak = zac_zaak()
    fields = {
        "titel": registry.tagged("Één café € ü ß ø 😀"),
        "beschrijving": "naïef résumé",
        "auteur": "Zoë Ångström",
        "taal": "eng",
    }
    document = uploaded_document(zac, urls["zac"], zaak, registry, taak=None, **fields)
    listed = next(item for item in zaak_documents(zac, urls["zac"], zaak) if item.get("uuid") == document["uuid"])
    stored = {name: listed.get(name) for name in fields}
    assert stored == {**fields, "taal": taal(zac, urls["zac"], "eng")["naam"]}
    uploaded_document(zac, urls["zac"], zaak, registry, taak=None, **fields)
    identificaties = [item.get("identificatie") for item in zaak_documents(zac, urls["zac"], zaak)]
    assert len(set(identificaties)) == len(identificaties) == 2, identificaties
    assert all(identificaties), identificaties


@pytest.mark.scenario("""
    Given a zaak in ZAC
    Then ZAC offers the documenttypen of the zaak's zaaktype in Open Zaak, each with its vertrouwelijkheidaanduiding
    When the behandelaar adds a document with each of the eight vertrouwelijkheidaanduidingen
    Then each document keeps the one it was given
""")
def test_document_has_one_of_the_eight_vertrouwelijkheidaanduidingen(
    zac: requests.Session,
    urls: dict[str, str],
    zac_zaak: Callable[..., JsonObject],
    openzaak: ApiClient,
    registry: ResourceRegistry,
) -> None:
    """The documenttypen match Open Zaak's informatieobjecttypen of the zaaktype; each ZGW value is stored."""
    zaak = zac_zaak()
    offered = {
        str(item.get("omschrijving")): item.get("vertrouwelijkheidaanduiding")
        for item in documenttypen(zac, urls["zac"], zaak)
    }
    zaaktype_uuid = section(zaak, "zaaktype")["uuid"]
    zaaktype = openzaak.get(f"{urls['openzaak']}/{CATALOGI}/zaaktypen/{zaaktype_uuid}")
    in_openzaak = [openzaak.get(url) for url in strings(zaaktype.get("informatieobjecttypen"))]
    assert offered == {str(iot["omschrijving"]): str(iot["vertrouwelijkheidaanduiding"]).upper() for iot in in_openzaak}

    stored = [
        uploaded_document(zac, urls["zac"], zaak, registry, vertrouwelijkheidaanduiding=value).get(
            "vertrouwelijkheidaanduiding"
        )
        for value in VERTROUWELIJKHEIDAANDUIDINGEN
    ]
    assert tuple(stored) == VERTROUWELIJKHEIDAANDUIDINGEN


@pytest.mark.xfail(
    strict=True,
    reason="[zac-28] ZAC 5.9.1 answers 500 to an upload whose vertrouwelijkheidaanduiding is none of its enum "
    "constants; not yet reported upstream",
)
@pytest.mark.parametrize("value", ["openbaar", "SUPERGEHEIM"])
@pytest.mark.scenario("""
    Given a zaak in ZAC
    When the behandelaar adds a document whose vertrouwelijkheidaanduiding is in lower case or unknown
    Then ZAC refuses it as a bad request
    And the zaak has no document
""")
def test_document_with_another_vertrouwelijkheidaanduiding_is_refused(
    zac: requests.Session,
    urls: dict[str, str],
    zac_zaak: Callable[..., JsonObject],
    registry: ResourceRegistry,
    value: str,
) -> None:
    """An upload with a vertrouwelijkheidaanduiding outside the eight upper-case values answers 400."""
    zaak = zac_zaak()
    response = upload(
        zac, urls["zac"], zaak, registry, extension="txt", file=FILES["txt"], vertrouwelijkheidaanduiding=value
    )
    expect_status(response, HTTPStatus.BAD_REQUEST)
    assert zaak_documents(zac, urls["zac"], zaak) == []


@pytest.mark.parametrize("status", ["in_bewerking", "ter_vaststelling"])
@pytest.mark.scenario("""
    Given a Word document on a zaak in ZAC that is not yet definitief
    When the behandelaar converts it to PDF
    Then ZAC refuses it
""")
def test_document_that_is_not_definitief_is_not_converted(
    zac: requests.Session,
    urls: dict[str, str],
    zac_zaak: Callable[..., JsonObject],
    registry: ResourceRegistry,
    status: str,
) -> None:
    """Converting a document in bewerking or ter vaststelling is refused (policy converteren)."""
    zaak = zac_zaak()
    document = uploaded_document(zac, urls["zac"], zaak, registry, suffix="word", status=status)
    converted = zac.post(f"{document_url(urls['zac'], document)}/convert", params={"zaak": str(zaak["uuid"])})
    expect_status(converted, *REFUSED)


@pytest.mark.scenario("""
    Given a Word document in bewerking on a zaak in ZAC
    When the behandelaar adds a definitief version, converts it to PDF and ondertekent it
    Then the document's historie shows each step with its time, its user and its reason
""")
def test_document_historie_shows_versie_conversion_and_ondertekening(
    zac: requests.Session, urls: dict[str, str], zac_zaak: Callable[..., JsonObject], registry: ResourceRegistry
) -> None:
    """Open Zaak's audittrail of the document, as ZAC shows it: toelichting, door and datumTijd."""
    start = datetime.now(tz=UTC).replace(microsecond=0)
    zaak = zac_zaak()
    document = uploaded_document(zac, urls["zac"], zaak, registry, suffix="word", status="in_bewerking")
    url = document_url(urls["zac"], document)
    of_zaak = {"zaak": str(zaak["uuid"])}
    versie = {"status": "definitief", "toelichting": "podiumd-tests definitief"}
    expect_status(nieuwe_versie(zac, urls["zac"], zaak, document, versie), HTTPStatus.OK)
    expect_status(convert_to_pdf(zac, urls["zac"], zaak, document), HTTPStatus.NO_CONTENT, HTTPStatus.OK)
    expect_status(zac.post(f"{url}/onderteken", params=of_zaak), HTTPStatus.OK, HTTPStatus.NO_CONTENT)
    historie = document_historie(zac, urls["zac"], document)

    reasons = {str(line.get("toelichting")) for line in historie}
    assert {"podiumd-tests definitief", "Geconverteerd naar PDF", "Door ondertekenen"} <= reasons, reasons
    end = datetime.now(tz=UTC)
    for line in historie:
        assert start <= datetime.fromisoformat(str(line["datumTijd"])) <= end, line
        assert line.get("door"), line


# Sends MAX_FILE_SIZE_MB through the edge: a proxy that holds the body in memory can run out of it.
@pytest.mark.destructive
@pytest.mark.slow
@pytest.mark.scenario("""
    Given a zaak in ZAC
    When the behandelaar adds a document one byte larger than ZAC's maximum file size
    Then ZAC refuses it as too large
    And the zaak has no document
""")
def test_document_above_the_maximum_file_size_is_refused(
    zac: requests.Session, urls: dict[str, str], zac_zaak: Callable[..., JsonObject], registry: ResourceRegistry
) -> None:
    """An upload of MAX_FILE_SIZE_MB plus one byte answers 413 msg.error.file.size-exceeded; the zaak has no document."""
    zaak = zac_zaak()
    size = max_file_size_mb(zac, urls["zac"]) * 1024 * 1024 + 1
    refused = upload_of_size(zac, urls["zac"], zaak, registry, size)
    assert "msg.error.file.size-exceeded" in expect_status(refused, HTTPStatus.REQUEST_ENTITY_TOO_LARGE).text
    assert zaak_documents(zac, urls["zac"], zaak) == []


# Sends MAX_FILE_SIZE_MB through the edge: a proxy that holds the body in memory can run out of it.
@pytest.mark.destructive
@pytest.mark.slow
@pytest.mark.scenario("""
    Given a zaak in ZAC
    When the behandelaar adds a document of exactly ZAC's maximum file size
    Then the zaak has the document with that size
""")
def test_document_of_the_maximum_file_size_is_added(
    zac: requests.Session, urls: dict[str, str], zac_zaak: Callable[..., JsonObject], registry: ResourceRegistry
) -> None:
    """An upload of MAX_FILE_SIZE_MB answers 200 and Open Zaak keeps its bestandsomvang."""
    zaak = zac_zaak()
    size = max_file_size_mb(zac, urls["zac"]) * 1024 * 1024
    added = expect_status(upload_of_size(zac, urls["zac"], zaak, registry, size), HTTPStatus.OK).json()
    assert added["bestandsomvang"] == size
    assert [document["uuid"] for document in zaak_documents(zac, urls["zac"], zaak)] == [added["uuid"]]


@pytest.mark.scenario("""
    Given a zaak in ZAC
    When the behandelaar adds a received document, with an ontvangstdatum, in bewerking or ter vaststelling
    Then ZAC refuses it
    When the behandelaar adds it as definitief
    Then the zaak has the document with its ontvangstdatum
""")
def test_received_document_is_definitief(
    zac: requests.Session, urls: dict[str, str], zac_zaak: Callable[..., JsonObject], registry: ResourceRegistry
) -> None:
    """Open Zaak refuses status in_bewerking and ter_vaststelling with an ontvangstdatum (400); definitief is stored."""
    zaak = zac_zaak()
    received = date.today() - timedelta(days=1)  # noqa: DTZ011  # ZAC's local date
    for status in ("in_bewerking", "ter_vaststelling"):
        refused = upload(
            zac,
            urls["zac"],
            zaak,
            registry,
            extension="txt",
            file=FILES["txt"],
            ontvangstdatum=form_date(received),
            status=status,
        )
        expect_status(refused, HTTPStatus.BAD_REQUEST)
    document = uploaded_document(zac, urls["zac"], zaak, registry, ontvangstdatum=form_date(received))
    assert (document["status"], document["ontvangstdatum"]) == ("definitief", received.isoformat())


@pytest.mark.source(MANUAL, "Documenten: selected documents are downloaded as one zip file.")
@pytest.mark.scenario("""
    Given a zaak in ZAC with a received document and an internal document
    When the behandelaar downloads both as a zip file
    Then the zip has each file under the zaak's identificatie, in folder inkomend or intern
    And a samenvatting of the files
""")
def test_selected_documents_download_as_one_zip(
    zac: requests.Session, urls: dict[str, str], zac_zaak: Callable[..., JsonObject], registry: ResourceRegistry
) -> None:
    """POST informatieobjecten/download/zip gives a zip of the documents in <zaak>/<richting>/<naam>-<identificatie>."""
    zac_url, zaak = urls["zac"], zac_zaak()
    ontvangen = form_date(datetime.now(tz=UTC).date())
    documents = {
        "inkomend": uploaded_document(zac, zac_url, zaak, registry, ontvangstdatum=ontvangen),
        "intern": uploaded_document(zac, zac_url, zaak, registry),
    }
    uuids = [document["uuid"] for document in documents.values()]
    response = zac.post(f"{zac_url}/rest/informatieobjecten/download/zip", json=uuids)
    paths = {
        richting: f"{zaak['identificatie']}/{richting}/{Path(str(document['bestandsnaam'])).stem}"
        f"-{document['identificatie']}.txt"
        for richting, document in documents.items()
    }
    with zipfile.ZipFile(io.BytesIO(expect_status(response, HTTPStatus.OK).content)) as archive:
        assert set(archive.namelist()) == {*paths.values(), "samenvatting.txt"}
        assert {archive.read(path) for path in paths.values()} == {FILES["txt"][1]}


@pytest.mark.requires("pabc")
@pytest.mark.source(
    ACCESS_CONTROL, "toevoegen_document: a behandelaar or coordinator on an open zaak, a recordmanager always."
)
@pytest.mark.source(ZAAK_RECHTEN, "toevoegen_document has no open check for a recordmanager or beheerder.")
@pytest.mark.scenario("""
    Given an afgehandelde zaak of the BPMN test zaaktype
    When a behandelaar or a coordinator adds a definitief document to it
    Then ZAC refuses it
    When a recordmanager adds a definitief document to it
    Then ZAC lists the document with the zaak, definitief
    And the behandelaar may not change the document
""")
def test_only_a_recordmanager_adds_a_document_to_a_closed_zaak(
    zac: requests.Session,
    zac_as: Callable[[str], requests.Session],
    urls: dict[str, str],
    registry: ResourceRegistry,
    bpmn_zaak: JsonObject,
) -> None:
    """The upload answers 403 to the behandelaar and coordinator; the recordmanager's document is on the zaak."""
    zaak, zac_url = bpmn_zaak, urls["zac"]
    expect_status(afsluiten(zac, zac_url, zaak), HTTPStatus.OK)
    for role in ("behandelaar", "coordinator"):
        refused = upload(zac_as(role), zac_url, zaak, registry, extension="txt", file=FILES["txt"])
        assert refused.status_code == HTTPStatus.FORBIDDEN, f"{role}: {describe(refused)}"
    document = uploaded_document(zac_as("recordmanager"), zac_url, zaak, registry)
    listed = {item.get("uuid"): item.get("status") for item in zaak_documents(zac, zac_url, zaak)}
    assert listed == {document["uuid"]: "definitief"}
    shown = zac_as("behandelaar").get(document_url(zac_url, document), params={"zaak": str(zaak["uuid"])})
    assert section(expect_status(shown, HTTPStatus.OK).json(), "rechten").get("wijzigen") is False


@pytest.mark.requires("pabc")
@pytest.mark.source(
    MANUAL,
    "Ook bij het toevoegen van een document aan een beëindigde zaak wordt de status automatisch op Definitief gezet.",
)
@pytest.mark.source(
    "Jira PZ-1327", "Recordmanager moet na het afhandelen van een zaak nog definitieve documenten toevoegen."
)
@pytest.mark.xfail(
    strict=True,
    raises=DefectSymptomError,
    reason="[zac-67] ZAC 5.13.0 keeps the status a recordmanager gives a document added to a beëindigde zaak"
    " instead of setting it to Definitief (the step went with ZAC PR #4397); not yet reported upstream",
)
@pytest.mark.scenario("""
    Given an afgehandelde zaak of the BPMN test zaaktype
    When a recordmanager adds a document in bewerking to it
    Then ZAC lists the document with the zaak as definitief
""")
def test_document_added_to_a_closed_zaak_is_definitief(
    zac: requests.Session,
    zac_as: Callable[[str], requests.Session],
    urls: dict[str, str],
    registry: ResourceRegistry,
    bpmn_zaak: JsonObject,
) -> None:
    """A document the recordmanager adds as in_bewerking to a closed zaak is listed as definitief."""
    zaak, zac_url = bpmn_zaak, urls["zac"]
    expect_status(afsluiten(zac, zac_url, zaak), HTTPStatus.OK)
    document = uploaded_document(zac_as("recordmanager"), zac_url, zaak, registry, status="in_bewerking")
    listed = {item.get("uuid"): item.get("status") for item in zaak_documents(zac, zac_url, zaak)}
    with symptom():
        assert listed == {document["uuid"]: "definitief"}


@pytest.mark.requires("pabc")
@pytest.mark.source(ACCESS_CONTROL, "toevoegen_document: a recordmanager may add a document to any zaak.")
@pytest.mark.source(
    "Jira PZ-1327", "Recordmanager moet na het afhandelen van een zaak nog definitieve documenten toevoegen."
)
@pytest.mark.xfail(
    strict=True,
    raises=DefectSymptomError,
    reason="[zac-68] ZAC 5.13.0 offers no Document toevoegen on a closed zaak: its screen needs rechten.creerenDocument,"
    " which a closed zaak never has, and the zaak's rechten have no toevoegenDocument; not yet reported upstream",
)
@pytest.mark.scenario("""
    Given an afgehandelde zaak of the BPMN test zaaktype
    When a recordmanager opens it in ZAC
    Then the zaak's rechten let the screen offer to add a document
""")
def test_recordmanager_is_offered_to_add_a_document_to_a_closed_zaak(
    zac: requests.Session,
    zac_as: Callable[[str], requests.Session],
    urls: dict[str, str],
    bpmn_zaak: JsonObject,
) -> None:
    """The closed zaak's rechten for the recordmanager hold creerenDocument or toevoegenDocument as true."""
    zaak, zac_url = bpmn_zaak, urls["zac"]
    expect_status(afsluiten(zac, zac_url, zaak), HTTPStatus.OK)
    shown = zac_as("recordmanager").get(f"{zac_url}/rest/zaken/zaak/{zaak['uuid']}")
    rechten = section(expect_status(shown, HTTPStatus.OK).json(), "rechten")
    with symptom():
        assert True in {rechten.get("creerenDocument"), rechten.get("toevoegenDocument")}, rechten


@pytest.mark.ui
@pytest.mark.requires("keycloak")
@pytest.mark.source(regressietestscript("ZAC"), "Er kan een document aan de zaak toegevoegd worden - default vulling")
@pytest.mark.source(
    regressietestscript("ZAC"), "Er kan nog een document worden toegevoegd met de optie 'nog een document toevoegen'"
)
@pytest.mark.scenario("""
    Given a zaak in ZAC and the test admin in a browser
    When the admin opens Document toevoegen and chooses a file
    Then the screen fills in the file's name as titel, today as creatiedatum, the admin as auteur and Nederlands as taal
    When the admin adds it with Nog een document toevoegen ticked
    Then the screen stays open without titel and file, and keeps the other fields
    And after a second file the zaak has both documents
""")
def test_document_toevoegen_screen_fills_in_defaults_and_adds_another(  # fixtures
    page: Page,
    podiumd_env: Environment,
    zac: requests.Session,
    urls: dict[str, str],
    zac_zaak: Callable[..., JsonObject],
    registry: ResourceRegistry,
    tmp_path: Path,
) -> None:
    """InformatieObjectAddComponent prefills titel, creatiedatum, auteur and taal and keeps all but titel and file."""
    zac_url, zaak = urls["zac"], zac_zaak()
    titels = [registry.tagged("eerste"), registry.tagged("tweede")]
    auteur = str(expect_status(zac.get(zac_url + LOGGED_IN_USER), HTTPStatus.OK).json()["naam"])
    admin_login(page, podiumd_env)
    _open_with_file(page, f"{zac_url}/zaken/{zaak['identificatie']}", tmp_path, titels[0])
    _expect_defaults(page, titels[0], auteur)
    _fill_in_and_add(page, another=True)
    _expect_kept(page, auteur)
    _choose_file(page, tmp_path, titels[1])
    _fill_in_and_add(page, another=False)
    assert sorted(str(document["titel"]) for document in zaak_documents(zac, zac_url, zaak)) == sorted(titels)


def _expect_defaults(page: Page, titel: str, auteur: str) -> None:
    """The browser's own date is the creatiedatum, as the runner's local date."""
    today = datetime.now(tz=UTC).astimezone().date().isoformat()
    for field, value in {"Titel": titel, "Creatiedatum": today, "Auteur": auteur}.items():
        expect(page.get_by_role("textbox", name=field)).to_have_value(value)
    expect(page.get_by_role("combobox", name="Taal")).to_contain_text("Nederlands")


def _open_with_file(page: Page, zaak_url: str, directory: Path, titel: str) -> None:
    page.goto(zaak_url)
    # Under load the documenttypen arrive late; an empty Documenttype select does not open.
    with page.expect_response(lambda response: DOCUMENTTYPEN in response.url):
        page.get_by_role("button", name="Document toevoegen").click()
    _choose_file(page, directory, titel)


def _fill_in_and_add(page: Page, *, another: bool) -> None:
    """Choose the first Documenttype, Vertrouwelijkheidaanduiding and Status where empty, and add the document."""
    for combobox in ("Documenttype", "Vertrouwelijkheidaanduiding", "Status"):
        field = page.get_by_role("combobox", name=combobox)
        if field.get_by_text("Kies een").count():
            field.click()
            page.get_by_role("listbox", name=combobox).get_by_role("option").first.click()
    if another:
        page.get_by_role("checkbox", name="Nog een document toevoegen").check()
    # The form clears after the upload; under load that takes longer than expect's 5 s.
    with page.expect_response(lambda response: response.request.method == "POST" and UPLOAD in response.url):
        page.get_by_role("button", name="Toevoegen", exact=True).click()
    expect(page.get_by_role("textbox", name="Titel")).to_have_value("")


def _expect_kept(page: Page, auteur: str) -> None:
    """After Nog een document toevoegen, the form keeps all but the titel and the file."""
    expect(page.get_by_role("textbox", name="Auteur")).to_have_value(auteur)
    expect(page.get_by_role("combobox", name="Documenttype")).not_to_contain_text("Kies een documenttype")


def _choose_file(page: Page, directory: Path, titel: str) -> None:
    path = directory / f"{titel}.txt"
    path.write_text("podiumd-tests", encoding="utf-8")
    page.locator("input[type=file]").set_input_files(path)
