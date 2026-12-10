"""ZGW Office add-in: the manifests, zaak lookup and document upload, and the backend's token check.

The backend reads the user from the token without checking its signature, so a test token stands in for Entra's.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from functools import partial
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from podiumd_tests.auth.zgw_jwt import unsigned_jwt
from podiumd_tests.defects import DefectSymptomError
from podiumd_tests.defects import symptom
from podiumd_tests.json_data import entries
from podiumd_tests.json_data import section
from podiumd_tests.json_data import strings
from podiumd_tests.office_addin import BACKEND
from podiumd_tests.office_addin import CREATIEDATUM
from podiumd_tests.office_addin import MANIFESTS
from podiumd_tests.office_addin import NO_STATUS
from podiumd_tests.office_addin import NOT_SUPPORTED
from podiumd_tests.office_addin import UNREPLACED_URL
from podiumd_tests.office_addin import UPLOAD_TOELICHTING
from podiumd_tests.office_addin import documents_url
from podiumd_tests.office_addin import offered_vertrouwelijkheid
from podiumd_tests.office_addin import upload_body
from podiumd_tests.office_addin import user_headers
from podiumd_tests.responses import REFUSED
from podiumd_tests.responses import describe
from podiumd_tests.responses import expect_status
from podiumd_tests.seed.openzaak import DOCUMENTEN
from podiumd_tests.seed.openzaak import VERTROUWELIJKHEIDAANDUIDINGEN
from podiumd_tests.seed.openzaak import ZAKEN
from podiumd_tests.seed.openzaak import audittrail
from podiumd_tests.seed.openzaak import clean_up_new_documents
from podiumd_tests.seed.openzaak import close_zaak
from podiumd_tests.seed.openzaak import download
from podiumd_tests.seed.openzaak import make_status
from podiumd_tests.seed.openzaak import make_zaak
from podiumd_tests.sources import regressietestscript
from podiumd_tests.zac_documents import document_content
from podiumd_tests.zac_documents import zaak_documents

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
LARGE_DOCUMENT = 5 * 1024 * 1024
# The user the test token names: its preferred_username and name.
USERNAME = "ptest-office-user"
USER_NAME = "ptest Office-gebruiker"
OFFICE_ADDIN = regressietestscript("Office Add-in")
PZ_8370 = (
    "PZW Acc testen Groningen PZ-8370",
    "Documents from Word, Excel and Outlook are stored on a zaak through the ZGW Office add-in.",
)
UPSTREAM = "upstream infonl/zgw-office-addin"
ZGW_OFFICE_ADDIN_3 = (
    "[zgw-office-addin-3] zgw-office-addin 0.12.0 answers 413 to every request body over 1 MiB to /proxy/"
    " (nginx client_max_body_size, Fastify bodyLimit); not yet reported upstream"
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
@pytest.mark.source(
    f"{UPSTREAM} office-backend/src/service/TokenService.test.ts",
    "A request without token, with a token that cannot be decoded or without preferred_username is unauthorized.",
)
@pytest.mark.source(
    f"{UPSTREAM} office-backend/src/controller/ZaakController.test.ts",
    "The controller answers 401 when the token service refuses the token.",
)
@pytest.mark.xfail(strict=True, raises=DefectSymptomError, reason="[zgw-office-addin-1] reported privately")
@pytest.mark.scenario("""
    When a client looks up a zaak in the ZGW Office add-in backend without a token, with a token that is no JWT
    And with a token that names no user
    Then the backend answers each that it is unauthorized
    When the client looks up a zaak with a token without a signature
    Then the backend refuses the request
""")
def test_backend_refuses_an_unsigned_token(http: requests.Session, urls: dict[str, str]) -> None:
    """Without a usable token the lookup is 401; a token without signature gets 401 or 403, not 404 or 5xx."""
    lookup = f"{urls['zgw-office-addin']}{BACKEND}/zaken/ptest-unknown"
    unusable = (
        {},
        {"Authorization": "Bearer ptest-no-jwt"},
        {"Authorization": f"Bearer {unsigned_jwt({'name': 'p'})}"},
    )
    for headers in unusable:
        expect_status(http.get(lookup, headers=headers), HTTPStatus.UNAUTHORIZED)
    response = http.get(lookup, headers=user_headers("ptest-forged", "ptest"))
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
        documents_url(urls["zgw-office-addin"], identificatie),
        json=upload_body(identificatie, "ptest.txt", b"ptest", parts.informatieobjecttype, "ptest"),
        headers=user_headers("ptest-forged", "ptest"),
    )
    with symptom():
        assert response.status_code in REFUSED, describe(response)


@pytest.mark.source(*PZ_8370)
@pytest.mark.xfail(strict=True, raises=DefectSymptomError, reason=ZGW_OFFICE_ADDIN_3)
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
    url = documents_url(urls["zgw-office-addin"], "ptest-unknown")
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
@pytest.mark.source(
    f"{UPSTREAM} office-backend/src/service/ZaakService.test.ts", "getZaak handles a zaak without status."
)
@pytest.mark.requires("openzaak")
@pytest.mark.scenario("""
    Given a zaak with a status in Open Zaak
    When a user looks up its zaaknummer in the ZGW Office add-in
    Then the add-in shows the zaak's omschrijving, zaaktype and status
    And offers the zaaktype's informatieobjecttypen with their vertrouwelijkheid
    When the user looks up a zaak without status
    Then the add-in shows "-" as its status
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
    """GET /zaken/{identificatie} returns the zaak with its zaaktype, status and informatieobjecttypen; unknown: 404.

    A zaak without status gets a status with statustoelichting "-".
    """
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
    without_status = make_zaak(openzaak, registry, str(test_zaaktype["url"]))
    found = expect_status(http.get(f"{lookup}/{without_status['identificatie']}", headers=headers), HTTPStatus.OK)
    assert section(found.json(), "status").get("statustoelichting") == NO_STATUS
    expect_status(http.get(f"{lookup}/{registry.tagged('onbekend')}", headers=headers), HTTPStatus.NOT_FOUND)


@pytest.mark.tc("OFA-004", "OFA-007", "OFA-012")
@pytest.mark.source(*PZ_8370)
@pytest.mark.source(
    f"{UPSTREAM} office-backend/src/service/ZaakService.test.ts",
    "addDocumentToZaak stores the document with the formaat of its extension (.doc: application/msword).",
)
@pytest.mark.source(
    f"{UPSTREAM} e2e/tests/document-upload.spec.ts", "A document over 1 MiB is stored on the zaak with a token."
)
@pytest.mark.source(
    "POO C. Office Add-in (Confluence 234520646)",
    "A stored document gets a taal; Nederlands is the default (0.12.0 offers no choice).",
)
@pytest.mark.requires("openzaak", "zac", "cluster")
@pytest.mark.parametrize(
    ("titel", "formaat", "size"),
    [
        pytest.param(
            "{}.docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            0,
            id="word",
            marks=pytest.mark.xfail(
                strict=True,
                raises=DefectSymptomError,
                reason="[zgw-office-addin-4] zgw-office-addin 0.12.0 stores a .docx with formaat application/msword,"
                " the type of .doc; not yet reported upstream",
            ),
        ),
        pytest.param("{}.doc", "application/msword", 0, id="word-97"),
        pytest.param("{}.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", 0, id="excel"),
        # Outlook stores the mail itself under this name, and each attachment under its own.
        pytest.param("E-mail: {}.eml", "message/rfc822", 0, id="outlook-mail"),
        pytest.param("{}.pdf", "application/pdf", 0, id="outlook-attachment"),
        pytest.param(
            "{}.pdf",
            "application/pdf",
            LARGE_DOCUMENT,
            id="large-pdf",
            marks=pytest.mark.xfail(strict=True, raises=DefectSymptomError, reason=ZGW_OFFICE_ADDIN_3),
        ),
    ],
)
@pytest.mark.scenario("""
    Given a zaak in Open Zaak
    When a user stores a document from Word, Excel or Outlook on the zaak through the ZGW Office add-in
    Then Open Zaak links the document with its full content to the zaak
    And keeps the titel, informatieobjecttype, vertrouwelijkheid, status, creatiedatum and auteur the user gave
    And the file's format and gebruiksrechten, and Dutch as its taal
    And records the user and the add-in as the source of the document and of its link to the zaak
    And ZAC shows the document with its titel and auteur among the zaak's documents, and opens its content
""")
def test_user_stores_a_document_on_a_zaak(
    http: requests.Session,
    urls: dict[str, str],
    podiumd_env: Environment,
    openzaak: ApiClient,
    zac: requests.Session,
    bpmn_zaaktype: JsonObject,
    registry: ResourceRegistry,
    titel: str,
    formaat: str,
    size: int,
) -> None:
    """POST /zaken/{identificatie}/documenten stores the document in Open Zaak on that zaak, as the token's user.

    The zaak has the BPMN test zaaktype: ZAC shows the zaken of a zaaktype it handles only.
    """
    zaak = make_zaak(openzaak, registry, str(bpmn_zaaktype["url"]))
    clean_up_new_documents(openzaak, registry, zaak)
    identificatie = str(zaak["identificatie"])
    name = titel.format(registry.tagged("office"))
    content = name.encode().ljust(size, b"%")
    informatieobjecttype = strings(bpmn_zaaktype.get("informatieobjecttypen"))[0]
    body = upload_body(identificatie, name, content, informatieobjecttype, USER_NAME)
    upload = http.post(
        documents_url(urls["zgw-office-addin"], identificatie), json=body, headers=user_headers(USERNAME, USER_NAME)
    )
    with symptom():
        assert upload.status_code != HTTPStatus.REQUEST_ENTITY_TOO_LARGE, describe(upload)
    stored_url = expect_status(upload, HTTPStatus.OK).json()["url"]
    links = openzaak.list(f"{ZAKEN}/zaakinformatieobjecten", {"zaak": str(zaak["url"])})
    assert [link["informatieobject"] for link in links] == [stored_url]
    document = openzaak.get(str(stored_url))
    kept = ("titel", "informatieobjecttype", "vertrouwelijkheidaanduiding", "status", "auteur")
    assert {field: document.get(field) for field in kept} == {field: body[field] for field in kept}
    derived = {field: document.get(field) for field in ("bestandsnaam", "creatiedatum", "taal")}
    # The add-in has no taal field and stores every document as Dutch.
    assert derived == {"bestandsnaam": name, "creatiedatum": CREATIEDATUM.isoformat(), "taal": "dut"}
    assert document.get("indicatieGebruiksrecht") is True
    assert expect_status(download(openzaak, document), HTTPStatus.OK).content == content
    by_user = (USERNAME, USER_NAME, UPLOAD_TOELICHTING)
    assert audittrail(podiumd_env, str(stored_url)) == [
        ("enkelvoudiginformatieobject", "create", *by_user),
        ("gebruiksrechten", "create", *by_user),
    ]
    assert audittrail(podiumd_env, str(zaak["url"]))[-1] == ("zaakinformatieobject", "create", *by_user)
    shown = zaak_documents(zac, urls["zac"], zaak)
    assert [(item.get("titel"), item.get("auteur")) for item in shown] == [(name, USER_NAME)]
    assert document_content(zac, urls["zac"], shown[0]) == content
    with symptom():
        assert document.get("formaat") == formaat


@pytest.mark.source(*PZ_8370)
@pytest.mark.source(
    f"{UPSTREAM} e2e/tests/document-upload.spec.ts", "An unsupported file type shows the FileNotSupported error."
)
@pytest.mark.source(
    f"{UPSTREAM} office-backend/src/service/ZaakService.test.ts",
    "addDocumentToZaak throws FileNotSupported for an unknown extension, a file without extension and an empty body.",
)
@pytest.mark.source(
    "PZW Voorstel ontwikkelen Office Add-in (Confluence 178814977)",
    "A document is stored with its informatieobjecttype and auteur, which the user must give.",
)
@pytest.mark.requires("openzaak")
@pytest.mark.parametrize(
    ("titel", "missing"),
    [
        pytest.param("{}.xyz", "", id="unsupported-type"),
        pytest.param("{}", "", id="no-extension"),
        pytest.param("", "", id="empty-body"),
        pytest.param(
            "{}.pdf",
            "informatieobjecttype",
            id="no-informatieobjecttype",
            marks=pytest.mark.xfail(
                strict=True,
                raises=DefectSymptomError,
                reason="[zgw-office-addin-6] zgw-office-addin 0.12.0 answers 500 to a document without a required"
                " field (Open Zaak's 400 passed on as an error); not yet reported upstream",
            ),
        ),
        pytest.param(
            "{}.pdf",
            "auteur",
            id="no-auteur",
            marks=pytest.mark.xfail(
                strict=True,
                raises=DefectSymptomError,
                reason="[zgw-office-addin-6] zgw-office-addin 0.12.0 answers 500 to a document without a required"
                " field (Open Zaak's 400 passed on as an error); not yet reported upstream",
            ),
        ),
    ],
)
@pytest.mark.scenario("""
    Given a zaak in Open Zaak
    When a user stores a document on the zaak through the ZGW Office add-in
    And the file type is unsupported, the file has no name or extension, or the document lacks informatieobjecttype or auteur
    Then the add-in refuses the document
    And Open Zaak keeps no document of it, on the zaak or without a zaak
""")
def test_user_cannot_store_a_refused_document(
    http: requests.Session,
    urls: dict[str, str],
    openzaak: ApiClient,
    test_zaaktype: JsonObject,
    parts: ZaaktypeParts,
    registry: ResourceRegistry,
    titel: str,
    missing: str,
) -> None:
    """The upload answers 400, and neither the zaak nor Open Zaak's documenten have the document."""
    zaak = make_zaak(openzaak, registry, str(test_zaaktype["url"]))
    clean_up_new_documents(openzaak, registry, zaak)
    identificatie = str(zaak["identificatie"])
    name = titel.format(registry.tagged("geweigerd"))
    body = upload_body(identificatie, name, name.encode(), parts.informatieobjecttype, USER_NAME) if name else {}
    body.pop(missing, None)
    upload = http.post(
        documents_url(urls["zgw-office-addin"], identificatie), json=body, headers=user_headers(USERNAME, USER_NAME)
    )
    if missing:
        with symptom():
            assert upload.status_code == HTTPStatus.BAD_REQUEST, describe(upload)
        assert missing in upload.text, upload.text
    else:
        assert NOT_SUPPORTED in expect_status(upload, HTTPStatus.BAD_REQUEST).text
    assert openzaak.list(f"{ZAKEN}/zaakinformatieobjecten", {"zaak": str(zaak["url"])}) == []
    stray = [
        str(document["url"])
        for document in openzaak.list(f"{DOCUMENTEN}/enkelvoudiginformatieobjecten", {"titel": name})
        if name and document.get("titel") == name
    ]
    for url in stray:
        registry.add(f"document {url}", partial(openzaak.delete, url))
    assert stray == [], f"Open Zaak keeps the refused document without a zaak: {stray}"


@pytest.mark.source(
    "external VNG-Realisatie/gemma-zaken Zaken API 1.8 specification, zrc-007",
    "A closed zaak's data, including its zaakinformatieobjecten, changes only with scope zaken.geforceerd-bijwerken.",
)
@pytest.mark.source(
    "upstream infonl/dimpact-zaakafhandelcomponent src/main/resources/policies/zaak-rechten.rego",
    "A behandelaar may add a document only to an open zaak.",
)
@pytest.mark.requires("openzaak")
@pytest.mark.xfail(
    strict=True,
    raises=DefectSymptomError,
    reason="[zgw-office-addin-5] zgw-office-addin 0.12.0 stores and links a document on an afgesloten zaak;"
    " not yet reported upstream",
)
@pytest.mark.scenario("""
    Given an afgesloten zaak in Open Zaak
    When a user stores a document on the zaak through the ZGW Office add-in
    Then the add-in refuses the document
    And the zaak gets no document
""")
def test_user_cannot_store_a_document_on_an_afgesloten_zaak(
    http: requests.Session,
    urls: dict[str, str],
    openzaak: ApiClient,
    test_zaaktype: JsonObject,
    closable: ZaaktypeParts,
    registry: ResourceRegistry,
) -> None:
    """The upload to a zaak with an einddatum answers 4xx, and the zaak has no zaakinformatieobject."""
    zaak = make_zaak(openzaak, registry, str(test_zaaktype["url"]))
    clean_up_new_documents(openzaak, registry, zaak)
    assert close_zaak(openzaak, zaak, closable).get("einddatum")
    identificatie = str(zaak["identificatie"])
    name = f"{registry.tagged('afgesloten')}.pdf"
    body = upload_body(identificatie, name, name.encode(), closable.informatieobjecttype, USER_NAME)
    upload = http.post(
        documents_url(urls["zgw-office-addin"], identificatie), json=body, headers=user_headers(USERNAME, USER_NAME)
    )
    with symptom():
        assert HTTPStatus.BAD_REQUEST <= upload.status_code < HTTPStatus.INTERNAL_SERVER_ERROR, describe(upload)
        assert openzaak.list(f"{ZAKEN}/zaakinformatieobjecten", {"zaak": str(zaak["url"])}) == []


@pytest.mark.tc("OFA-002")
@pytest.mark.source(*PZ_8370)
@pytest.mark.source(OFFICE_ADDIN, "Het vertrouwelijkheidsniveau kan gekozen worden")
@pytest.mark.source(OFFICE_ADDIN, "Er kunnen meerdere bestanden tegelijkertijd worden geupload.")
@pytest.mark.requires("openzaak")
@pytest.mark.scenario("""
    Given a zaak in Open Zaak
    And the ZGW Office add-in offers the vertrouwelijkheidaanduidingen of ZAC
    When a user stores eight documents with the same file name on the zaak at once, one of each vertrouwelijkheid
    Then Open Zaak links all eight to the zaak, each with its vertrouwelijkheid and its own content
""")
def test_user_stores_several_documents_at_once(
    http: requests.Session,
    urls: dict[str, str],
    openzaak: ApiClient,
    test_zaaktype: JsonObject,
    parts: ZaaktypeParts,
    registry: ResourceRegistry,
) -> None:
    """The form offers ZAC's eight vertrouwelijkheidaanduidingen; concurrent same-named uploads are all stored."""
    assert offered_vertrouwelijkheid(http, urls["zgw-office-addin"]) == list(VERTROUWELIJKHEIDAANDUIDINGEN)
    zaak = make_zaak(openzaak, registry, str(test_zaaktype["url"]))
    clean_up_new_documents(openzaak, registry, zaak)
    identificatie = str(zaak["identificatie"])
    url = documents_url(urls["zgw-office-addin"], identificatie)
    name = f"{registry.tagged('office')}.pdf"

    def store(vertrouwelijkheid: str) -> str:
        content = vertrouwelijkheid.encode()
        body = upload_body(identificatie, name, content, parts.informatieobjecttype, USER_NAME, vertrouwelijkheid)
        upload = http.post(url, json=body, headers=user_headers(USERNAME, USER_NAME))
        return str(expect_status(upload, HTTPStatus.OK).json()["url"])

    with ThreadPoolExecutor(max_workers=len(VERTROUWELIJKHEIDAANDUIDINGEN)) as pool:
        stored = list(pool.map(store, VERTROUWELIJKHEIDAANDUIDINGEN))
    links = openzaak.list(f"{ZAKEN}/zaakinformatieobjecten", {"zaak": str(zaak["url"])})
    assert sorted(str(link["informatieobject"]) for link in links) == sorted(stored)
    documents = [openzaak.get(document) for document in stored]
    kept = [
        (
            document.get("vertrouwelijkheidaanduiding"),
            expect_status(download(openzaak, document), HTTPStatus.OK).content,
        )
        for document in documents
    ]
    assert kept == [
        (vertrouwelijkheid, vertrouwelijkheid.encode()) for vertrouwelijkheid in VERTROUWELIJKHEIDAANDUIDINGEN
    ]
