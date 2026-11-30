"""ZGW Office add-in: the manifests point to the public host, and the backend refuses a forged token."""

from __future__ import annotations

import base64

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from podiumd_tests.auth.zgw_jwt import unsigned_jwt
from podiumd_tests.defects import DefectSymptomError
from podiumd_tests.defects import symptom
from podiumd_tests.office_addin import BACKEND
from podiumd_tests.office_addin import MANIFESTS
from podiumd_tests.office_addin import UNREPLACED_URL
from podiumd_tests.responses import REFUSED
from podiumd_tests.responses import describe
from podiumd_tests.responses import expect_status
from podiumd_tests.seed.openzaak import delete_documents_of
from podiumd_tests.seed.openzaak import make_zaak
from podiumd_tests.seed.openzaak import zaaktype_parts

if TYPE_CHECKING:
    import requests

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [pytest.mark.component, pytest.mark.requires("zgw-office-addin")]

# Above the 1 MiB request body limit of nginx and Fastify; a document of about 1.5 MB as base64 in JSON.
LARGE_BODY = 2 * 1024 * 1024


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
        f"{urls['zgw-office-addin']}{BACKEND}/zaken/ptest-unknown",
        headers={"Authorization": f"Bearer {unsigned_jwt({'preferred_username': 'ptest-forged', 'name': 'ptest'})}"},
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
    registry: ResourceRegistry,
) -> None:
    """A document upload with an unsigned token should be refused; the add-in accepts it (write path of the finding)."""
    zaak = make_zaak(openzaak, registry, str(test_zaaktype["url"]))
    iot = zaaktype_parts(openzaak, test_zaaktype).informatieobjecttype
    body = {
        "titel": "ptest.txt",
        "inhoud": base64.b64encode(b"ptest").decode(),
        "informatieobjecttype": iot,
        "vertrouwelijkheidaanduiding": "openbaar",
        "status": "definitief",
        "creatiedatum": "2026-01-10",
        "auteur": "ptest",
    }
    token = unsigned_jwt({"preferred_username": "ptest-forged", "name": "ptest"})
    response = http.post(
        f"{urls['zgw-office-addin']}{BACKEND}/zaken/{zaak['identificatie']}/documenten",
        json=body,
        headers={"Authorization": f"Bearer {token}"},
    )
    registry.add(f"documents of {zaak['identificatie']}", lambda: delete_documents_of(openzaak, str(zaak["url"])))
    with symptom():
        assert response.status_code in REFUSED, describe(response)


@pytest.mark.source(
    "PZW Acc testen Groningen PZ-8370",
    "Documents from Word, Excel and Outlook are stored on a zaak through the ZGW Office add-in.",
)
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
