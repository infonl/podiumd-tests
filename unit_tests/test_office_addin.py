"""Unit tests for the ZGW Office add-in's request helpers."""

import base64
import json

import requests

from podiumd_tests.office_addin import offered_vertrouwelijkheid
from podiumd_tests.office_addin import upload_body
from podiumd_tests.office_addin import user_headers


def test_user_headers_carry_the_claims_the_backend_reads():
    token = user_headers("ptest-user", "ptest")["Authorization"].removeprefix("Bearer ")
    payload = token.split(".")[1]
    claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    assert claims == {"preferred_username": "ptest-user", "name": "ptest"}


def test_upload_body_sends_creatiedatum_as_midnight_utc_and_content_as_base64():
    body = upload_body("ZAAK-1", "ptest.pdf", b"ptest", "https://iot", "ptest")
    assert body["creatiedatum"] == "2026-01-10T00:00:00.000Z"
    assert base64.b64decode(str(body["inhoud"])) == b"ptest"
    assert body["zaakidentificatie"] == "ZAAK-1"
    assert body["vertrouwelijkheidaanduiding"] == "zaakvertrouwelijk"


def test_offered_vertrouwelijkheid_reads_the_form_choices_from_the_scripts(fake_http):
    page = b'<script src="https://office.test/office.js"></script><script defer="defer" src="react.js"></script>'
    script = b'Ae=["in_bewerking","definitief"],Te=["openbaar","geheim","zeer_geheim"],xe=1'
    fake_http({"/taskpane.html": (200, page), "/react.js": (200, script)})
    assert offered_vertrouwelijkheid(requests.Session(), "https://addin.test") == ["openbaar", "geheim", "zeer_geheim"]
    fake_http({"/taskpane.html": (200, b"<html></html>")})
    assert offered_vertrouwelijkheid(requests.Session(), "https://addin.test") == []
