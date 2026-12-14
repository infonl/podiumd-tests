"""ZGW Office add-in: the manifests Office loads and the backend behind the frontend."""

from __future__ import annotations

import base64
import json
import re

from datetime import date
from http import HTTPStatus
from typing import TYPE_CHECKING

from podiumd_tests.auth.zgw_jwt import unsigned_jwt
from podiumd_tests.responses import expect_status

if TYPE_CHECKING:
    import requests

# Served by the frontend; Office loads the add-in from them.
MANIFESTS = ("/manifest-office.xml", "/manifest-outlook.xml")
# The URL in the manifests until the frontend's start script replaces it with common.frontendUrl.
UNREPLACED_URL = "localhost:3000"
# Where the frontend passes requests on to the backend.
BACKEND = "/proxy"
CREATIEDATUM = date(2026, 1, 10)
# The backend's X-Audit-Toelichting on a document upload; Open Zaak writes it into its audittrail.
UPLOAD_TOELICHTING = "Document toevoegen vanuit ZGW Office Add-in"
# The statustoelichting the backend shows for a zaak without status.
NO_STATUS = "-"
# The backend's answer to a file name whose extension it has no formaat for.
NOT_SUPPORTED = "Bestand wordt niet ondersteund"
# The page Office opens for the add-in; its scripts hold the form.
TASKPANE = "/taskpane.html"
_SCRIPT = re.compile(r'<script[^>]* src="([^"]+)"')
# A list of strings in the scripts that holds the highest vertrouwelijkheidaanduiding: the form's choices.
_VERTROUWELIJKHEID_CHOICES = re.compile(r'\[(?:"[a-z_]+",)*"zeer_geheim"(?:,"[a-z_]+")*\]')


def user_headers(username: str, name: str) -> dict[str, str]:
    """Return an Authorization header with a test token of this user.

    The backend reads the user from the token without checking its signature, so a test token stands in for Entra's.
    """
    return {"Authorization": f"Bearer {unsigned_jwt({'preferred_username': username, 'name': name})}"}


def documents_url(addin_url: str, zaak: str) -> str:
    """Return the backend URL the add-in posts a document to for the zaak with this identificatie."""
    return f"{addin_url}{BACKEND}/zaken/{zaak}/documenten"


def upload_body(  # noqa: PLR0913, PLR0917  # the fields of the add-in's form
    zaak: str,
    titel: str,
    content: bytes,
    informatieobjecttype: str,
    auteur: str,
    vertrouwelijkheidaanduiding: str = "zaakvertrouwelijk",
) -> dict[str, object]:
    """Return the body the add-in posts to store a document on the zaak with this identificatie."""
    return {
        "zaakidentificatie": zaak,
        "titel": titel,
        "inhoud": base64.b64encode(content).decode(),
        "informatieobjecttype": informatieobjecttype,
        "vertrouwelijkheidaanduiding": vertrouwelijkheidaanduiding,
        "status": "ter_vaststelling",
        # The add-in sends the picked date as a JavaScript Date: midnight UTC.
        "creatiedatum": f"{CREATIEDATUM.isoformat()}T00:00:00.000Z",
        "auteur": auteur,
    }


def offered_vertrouwelijkheid(http: requests.Session, addin_url: str) -> list[str]:
    """Return the vertrouwelijkheidaanduidingen the add-in's form offers, as its scripts list them."""
    page = expect_status(http.get(addin_url + TASKPANE), HTTPStatus.OK).text
    scripts = (src for src in _SCRIPT.findall(page) if "://" not in src)
    for src in scripts:
        found = _VERTROUWELIJKHEID_CHOICES.search(expect_status(http.get(f"{addin_url}/{src}"), HTTPStatus.OK).text)
        if found:
            return json.loads(found[0])
    return []
