"""Unit tests for the ZGW Office add-in's request helpers."""

import base64
import json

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
