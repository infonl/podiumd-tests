"""ZGW Office add-in: the manifests, zaak lookup and document upload, and the backend's token check.

The backend reads the user from the token without checking its signature, so a test token stands in for Entra's.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from podiumd_tests.defects import DefectSymptomError
from podiumd_tests.defects import symptom
from podiumd_tests.json_data import entries
from podiumd_tests.json_data import section
from podiumd_tests.json_data import strings
from podiumd_tests.office_addin import BACKEND
from podiumd_tests.office_addin import CREATIEDATUM
from podiumd_tests.office_addin import MANIFESTS
from podiumd_tests.office_addin import UNREPLACED_URL
from podiumd_tests.office_addin import offered_vertrouwelijkheid
from podiumd_tests.office_addin import upload_body
from podiumd_tests.office_addin import user_headers
from podiumd_tests.responses import REFUSED
from podiumd_tests.responses import describe
from podiumd_tests.responses import expect_status
from podiumd_tests.seed.openzaak import VERTROUWELIJKHEIDAANDUIDINGEN
from podiumd_tests.seed.openzaak import ZAKEN
from podiumd_tests.seed.openzaak import audittrail
from podiumd_tests.seed.openzaak import clean_up_new_documents
from podiumd_tests.seed.openzaak import download
from podiumd_tests.seed.openzaak import make_status
from podiumd_tests.seed.openzaak import make_zaak
from podiumd_tests.sources import regressietestscript

if TYPE_CHECKING:
    import requests

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.openzaak import ZaaktypeParts
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [pytest.mark.component, pytest.mark.requires("zgw-office-addin")]

# Above the 1 MiB request body limit of nginx and Fastify; a document of about 1.5 MB as base64 in JSON.
LARGE_BODY = 2 * 1024 * 1024
# The user the test token names: its preferred_username and name.
USERNAME = "ptest-office-user"
USER_NAME = "ptest Office-gebruiker"
OFFICE_ADDIN = regressietestscript("Office Add-in")
PZ_8370 = (
    "PZW Acc testen Groningen PZ-8370",
    "Documents from Word, Excel and Outlook are stored on a zaak through the ZGW Office add-in.",
)


@pytest.mark.source(
    "podiumd-tests", "PodiumD 4.10 adds the ZGW Office add-in: its manifests must point to the public https host."
)
@pytest.mark.parametrize("manifest", MANIFESTS)
@pytest.mark.scenario("""
    When a client fetches a manifest of the ZGW Office add-in
    Then the manifest has no placeholder URL and no localhost
    And the manifest has an https URL
""")
def test_manifest_points_to_an_https_host(http: requests.Session, urls: dict[str, str], manifest: str) -> None:
    """The frontend's start script replaced localhost:3000 with common.frontendUrl, an https host.

    The manifest carries frontendUrl whatever host fetched it, so a port-forwarded fetch cannot check which host;
    it checks that no placeholder is left and the add-in loads over https.
    """
    text = expect_status(http.get(urls["zgw-office-addin"] + manifest), HTTPStatus.OK).text
    assert UNREPLACED_URL not in text
    assert "localhost" not in text
    assert "https://" in text


@pytest.mark.source("podiumd-tests", "Checks that the Office add-in backend refuses a token without a signature.")
@pytest.mark.xfail(strict=True, raises=DefectSymptomError, reason="[zgw-office-addin-1] reported privately")
@pytest.mark.scenario("""
    Given a token without a signature
    When a client looks up a zaak in the ZGW Office add-in backend with it
    Then the backend refuses the request
""")
def test_backend_refuses_an_unsigned_token(http: requests.Session, urls: dict[str, str]) -> None:
    """A token without signature gets no zaak lookup: 401 or 403, not 404 (looked up) or 5xx."""
    response = http.get(
        f"{urls['zgw-office-addin']}{BACKEND}/zaken/ptest-unknown", headers=user_headers("ptest-forged", "ptest")
    )
    with symptom():
        assert response.status_code in REFUSED, describe(response)


@pytest.mark.source(
    "podiumd-tests", "Checks that the Office add-in backend refuses a document upload with a token without a signature."
)
@pytest.mark.requires("openzaak")
@pytest.mark.xfail(strict=True, raises=DefectSymptomError, reason="[zgw-office-addin-1] reported privately")
@pytest.mark.scenario("""
    Given a zaak in Open Zaak
    And a token without a signature
    When a client uploads a document to the zaak through the ZGW Office add-in backend with it
    Then the backend refuses the upload
""")
def test_backend_refuses_a_document_upload_with_an_unsigned_token(
    http: requests.Session,
    urls: dict[str, str],
    openzaak: ApiClient,
    test_zaaktype: JsonObject,
    parts: ZaaktypeParts,
    registry: ResourceRegistry,
) -> None:
    """A document upload with an unsigned token should be refused; the add-in accepts it (write path of the finding)."""
    zaak = make_zaak(openzaak, registry, str(test_zaaktype["url"]))
    clean_up_new_documents(openzaak, registry, zaak)
    identificatie = str(zaak["identificatie"])
    response = http.post(
        f"{urls['zgw-office-addin']}{BACKEND}/zaken/{identificatie}/documenten",
        json=upload_body(identificatie, "ptest.txt", b"ptest", parts.informatieobjecttype, "ptest"),
        headers=user_headers("ptest-forged", "ptest"),
    )
    with symptom():
        assert response.status_code in REFUSED, describe(response)


@pytest.mark.source(*PZ_8370)
@pytest.mark.xfail(
    strict=True,
    raises=DefectSymptomError,
    reason="[zgw-office-addin-3] zgw-office-addin 0.12.0 answers 413 to every request body over 1 MiB to /proxy/"
    " (nginx client_max_body_size, Fastify bodyLimit); not yet reported upstream",
)
@pytest.mark.scenario("""
    Given no token
    When a client uploads a small document and a document of 2 MiB to a zaak through the ZGW Office add-in
    Then the add-in refuses both for the missing token
    And not the large one for its size
""")
def test_backend_refuses_a_large_upload_without_a_token_as_a_small_one(
    http: requests.Session, urls: dict[str, str]
) -> None:
    """A 2 MiB body reaches the backend's token check, as a small one does: 401, not 413."""
    url = f"{urls['zgw-office-addin']}{BACKEND}/zaken/ptest-unknown/documenten"
    small, large = (http.post(url, json={"titel": "ptest.txt", "inhoud": "A" * size}) for size in (8, LARGE_BODY))
    expect_status(small, *REFUSED)
    with symptom():
        assert large.status_code == small.status_code, describe(large)


def _offered(informatieobjecttypen: list[JsonObject]) -> dict[str, tuple[object, object]]:
    """Return omschrijving and vertrouwelijkheidaanduiding by URL of each informatieobjecttype."""
    return {
        str(iot["url"]): (iot.get("omschrijving"), iot.get("vertrouwelijkheidaanduiding"))
        for iot in informatieobjecttypen
    }


@pytest.mark.source(*PZ_8370)
@pytest.mark.requires("openzaak")
@pytest.mark.scenario("""
    Given a zaak with a status in Open Zaak
    When a user looks up its zaaknummer in the ZGW Office add-in
    Then the add-in shows the zaak's omschrijving, zaaktype and status
    And offers the zaaktype's informatieobjecttypen with their vertrouwelijkheid
    When the user looks up a zaaknummer no zaak has
    Then the add-in answers that it found no zaak
""")
def test_user_looks_up_a_zaak(
    http: requests.Session,
    urls: dict[str, str],
    openzaak: ApiClient,
    test_zaaktype: JsonObject,
    parts: ZaaktypeParts,
    registry: ResourceRegistry,
) -> None:
    """GET /zaken/{identificatie} returns the zaak with its zaaktype, status and informatieobjecttypen; unknown: 404."""
    zaak = make_zaak(openzaak, registry, str(test_zaaktype["url"]))
    toelichting = registry.tagged("status")
    make_status(openzaak, zaak, str(parts.statustypen[0]["url"]), toelichting)
    lookup = f"{urls['zgw-office-addin']}{BACKEND}/zaken"
    headers = user_headers(USERNAME, USER_NAME)
    found = expect_status(http.get(f"{lookup}/{zaak['identificatie']}", headers=headers), HTTPStatus.OK).json()
    shown = (
        found.get("identificatie"),
        found.get("omschrijving"),
        section(found, "zaaktype").get("omschrijving"),
        section(found, "status").get("statustoelichting"),
    )
    assert shown == (zaak["identificatie"], zaak["omschrijving"], test_zaaktype["omschrijving"], toelichting)
    configured = [openzaak.get(url) for url in strings(test_zaaktype.get("informatieobjecttypen"))]
    assert _offered(entries(found.get("zaakinformatieobjecten"))) == _offered(configured)
    expect_status(http.get(f"{lookup}/{registry.tagged('onbekend')}", headers=headers), HTTPStatus.NOT_FOUND)


@pytest.mark.tc("OFA-004", "OFA-007", "OFA-012")
@pytest.mark.source(*PZ_8370)
@pytest.mark.requires("openzaak", "cluster")
@pytest.mark.parametrize(
    ("titel", "formaat"),
    [
        pytest.param(
            "{}.docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            id="word",
            marks=pytest.mark.xfail(
                strict=True,
                raises=DefectSymptomError,
                reason="[zgw-office-addin-4] zgw-office-addin 0.12.0 stores a .docx with formaat application/msword,"
                " the type of .doc; not yet reported upstream",
            ),
        ),
        pytest.param("{}.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", id="excel"),
        # Outlook stores the mail itself under this name, and each attachment under its own.
        pytest.param("E-mail: {}.eml", "message/rfc822", id="outlook-mail"),
        pytest.param("{}.pdf", "application/pdf", id="outlook-attachment"),
    ],
)
@pytest.mark.scenario("""
    Given a zaak in Open Zaak
    When a user stores a document from Word, Excel or Outlook on the zaak through the ZGW Office add-in
    Then Open Zaak links the document with its content to the zaak
    And keeps the titel, informatieobjecttype, vertrouwelijkheid, status, creatiedatum and auteur the user gave
    And the file's format and gebruiksrechten
    And records the user as the one who created the document
""")
def test_user_stores_a_document_on_a_zaak(
    http: requests.Session,
    urls: dict[str, str],
    podiumd_env: Environment,
    openzaak: ApiClient,
    test_zaaktype: JsonObject,
    parts: ZaaktypeParts,
    registry: ResourceRegistry,
    titel: str,
    formaat: str,
) -> None:
    """POST /zaken/{identificatie}/documenten stores the document in Open Zaak on that zaak, as the token's user."""
    zaak = make_zaak(openzaak, registry, str(test_zaaktype["url"]))
    clean_up_new_documents(openzaak, registry, zaak)
    identificatie = str(zaak["identificatie"])
    name = titel.format(registry.tagged("office"))
    body = upload_body(identificatie, name, name.encode(), parts.informatieobjecttype, USER_NAME)
    upload = http.post(
        f"{urls['zgw-office-addin']}{BACKEND}/zaken/{identificatie}/documenten",
        json=body,
        headers=user_headers(USERNAME, USER_NAME),
    )
    stored_url = expect_status(upload, HTTPStatus.OK).json()["url"]
    links = openzaak.list(f"{ZAKEN}/zaakinformatieobjecten", {"zaak": str(zaak["url"])})
    assert [link["informatieobject"] for link in links] == [stored_url]
    document = openzaak.get(str(stored_url))
    kept = ("titel", "informatieobjecttype", "vertrouwelijkheidaanduiding", "status", "auteur")
    assert {field: document.get(field) for field in kept} == {field: body[field] for field in kept}
    derived = {field: document.get(field) for field in ("bestandsnaam", "creatiedatum")}
    assert derived == {"bestandsnaam": name, "creatiedatum": CREATIEDATUM.isoformat()}
    assert document.get("indicatieGebruiksrecht") is True
    assert expect_status(download(openzaak, document), HTTPStatus.OK).content == name.encode()
    assert audittrail(podiumd_env, str(stored_url)) == [
        ("enkelvoudiginformatieobject", "create", USERNAME, USER_NAME),
        ("gebruiksrechten", "create", USERNAME, USER_NAME),
    ]
    with symptom():
        assert document.get("formaat") == formaat


@pytest.mark.tc("OFA-002")
@pytest.mark.source(*PZ_8370)
@pytest.mark.source(OFFICE_ADDIN, "Het vertrouwelijkheidsniveau kan gekozen worden")
@pytest.mark.source(OFFICE_ADDIN, "Er kunnen meerdere bestanden tegelijkertijd worden geupload.")
@pytest.mark.requires("openzaak")
@pytest.mark.scenario("""
    Given a zaak in Open Zaak
    And the ZGW Office add-in offers the vertrouwelijkheidaanduidingen of ZAC
    When a user stores eight documents on the zaak at once through the add-in, one of each vertrouwelijkheid
    Then Open Zaak links all eight to the zaak, each with its vertrouwelijkheid
""")
def test_user_stores_several_documents_at_once(
    http: requests.Session,
    urls: dict[str, str],
    openzaak: ApiClient,
    test_zaaktype: JsonObject,
    parts: ZaaktypeParts,
    registry: ResourceRegistry,
) -> None:
    """The form offers ZAC's eight vertrouwelijkheidaanduidingen; concurrent uploads with each are all stored."""
    assert offered_vertrouwelijkheid(http, urls["zgw-office-addin"]) == list(VERTROUWELIJKHEIDAANDUIDINGEN)
    zaak = make_zaak(openzaak, registry, str(test_zaaktype["url"]))
    clean_up_new_documents(openzaak, registry, zaak)
    identificatie = str(zaak["identificatie"])
    url = f"{urls['zgw-office-addin']}{BACKEND}/zaken/{identificatie}/documenten"

    def store(vertrouwelijkheid: str) -> str:
        name = f"{registry.tagged(vertrouwelijkheid)}.pdf"
        body = upload_body(identificatie, name, name.encode(), parts.informatieobjecttype, USER_NAME, vertrouwelijkheid)
        upload = http.post(url, json=body, headers=user_headers(USERNAME, USER_NAME))
        return str(expect_status(upload, HTTPStatus.OK).json()["url"])

    with ThreadPoolExecutor(max_workers=len(VERTROUWELIJKHEIDAANDUIDINGEN)) as pool:
        stored = list(pool.map(store, VERTROUWELIJKHEIDAANDUIDINGEN))
    links = openzaak.list(f"{ZAKEN}/zaakinformatieobjecten", {"zaak": str(zaak["url"])})
    assert sorted(str(link["informatieobject"]) for link in links) == sorted(stored)
    kept = [openzaak.get(document).get("vertrouwelijkheidaanduiding") for document in stored]
    assert kept == list(VERTROUWELIJKHEIDAANDUIDINGEN)
