"""ZGW Office add-in: the manifests Office loads and the backend behind the frontend."""

from __future__ import annotations

import base64

from datetime import date

from podiumd_tests.auth.zgw_jwt import unsigned_jwt

# Served by the frontend; Office loads the add-in from them.
MANIFESTS = ("/manifest-office.xml", "/manifest-outlook.xml")
# The URL in the manifests until the frontend's start script replaces it with common.frontendUrl.
UNREPLACED_URL = "localhost:3000"
# Where the frontend passes requests on to the backend.
BACKEND = "/proxy"
CREATIEDATUM = date(2026, 1, 10)


def user_headers(username: str, name: str) -> dict[str, str]:
    """Return an Authorization header with a test token of this user.

    The backend reads the user from the token without checking its signature, so a test token stands in for Entra's.
    """
    return {"Authorization": f"Bearer {unsigned_jwt({'preferred_username': username, 'name': name})}"}


def upload_body(zaak: str, titel: str, content: bytes, informatieobjecttype: str, auteur: str) -> dict[str, object]:
    """Return the body the add-in posts to store a document on the zaak with this identificatie."""
    return {
        "zaakidentificatie": zaak,
        "titel": titel,
        "inhoud": base64.b64encode(content).decode(),
        "informatieobjecttype": informatieobjecttype,
        "vertrouwelijkheidaanduiding": "zaakvertrouwelijk",
        "status": "ter_vaststelling",
        # The add-in sends the picked date as a JavaScript Date: midnight UTC.
        "creatiedatum": f"{CREATIEDATUM.isoformat()}T00:00:00.000Z",
        "auteur": auteur,
    }
