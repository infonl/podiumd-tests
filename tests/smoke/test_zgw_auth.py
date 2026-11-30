"""Does Open Zaak accept a ZGW JWT? Ported from TA/EX smoke 01-zgw-auth.

Read-only. The data checks of 01 need a test zaaktype: phase 3 factories.
The client is settings.zgw_client_id with secret zgw_client_secret.
"""

from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from podiumd_tests.auth.zgw_jwt import zgw_headers
from podiumd_tests.auth.zgw_jwt import zgw_jwt
from podiumd_tests.responses import REFUSED
from podiumd_tests.responses import expect_status

if TYPE_CHECKING:
    import requests

    from podiumd_tests.credentials import SecretResolver
    from podiumd_tests.environment import Environment

pytestmark = [
    pytest.mark.smoke,
    pytest.mark.requires("openzaak"),
    pytest.mark.check_env("wiring", "make Open Zaak's Autorisaties API know the profile's ZGW client and secret"),
]


@pytest.fixture(name="client_id")
def fixture_client_id(podiumd_env: Environment, credentials: SecretResolver) -> str:
    """ZGW client id of the profile; skip when the environment has no ZGW client."""
    client_id = podiumd_env.profile.settings.get("zgw_client_id")
    if not client_id or not credentials.is_configured("zgw_client_secret"):
        pytest.skip("no settings.zgw_client_id or no secret zgw_client_secret: add both to the profile")
    return client_id


def _get(http: requests.Session, url: str, token: str) -> requests.Response:
    return http.get(url, headers=zgw_headers(token))


@pytest.mark.source(
    "TA smoke/01-zgw-auth.spec.ts",
    "ZGW authentication: the Open Zaak Catalogi API is reachable with a ZGW JWT (HS256, user_id, user_representation).",
)
@pytest.mark.source(
    "EX tests/smoke/01-zgw-auth.spec.ts",
    "ZGW authentication: the Open Zaak Catalogi API is reachable with a ZGW JWT (HS256, user_id, user_representation).",
)
@pytest.mark.parametrize("path", ["/catalogi/api/v1/catalogussen", "/catalogi/api/v1/zaaktypen"])
@pytest.mark.scenario("""
    Given a ZGW token signed with the client's secret
    When it is used to list catalogussen or zaaktypen in Open Zaak
    Then Open Zaak answers 200 OK with a paginated list
""")
def test_jwt_is_accepted(
    http: requests.Session, urls: dict[str, str], credentials: SecretResolver, client_id: str, path: str
) -> None:
    """A token signed with the client's secret reads a paginated list."""
    response = _get(http, urls["openzaak"] + path, zgw_jwt(client_id, credentials.get("zgw_client_secret")))
    expect_status(response, HTTPStatus.OK)
    body = response.json()
    assert isinstance(body["results"], list)
    assert isinstance(body["count"], int)


@pytest.mark.source(
    "TA regression/22-negative-auth.spec.ts",
    "Negative auth on Open Zaak's ZGW endpoints: a JWT with a manipulated signature is refused (22b).",
)
@pytest.mark.source(
    "TA regression/121-continuiteit-graceful-degradation.spec.ts",
    "Continuity graceful degradation: Open Zaak answers an invalid token with 401/403, not a crash.",
)
@pytest.mark.parametrize("wrong", ["secret", "not-a-jwt"])
@pytest.mark.scenario("""
    Given a ZGW token with a wrong signature, or one that is no JWT
    When it is used to list catalogussen in Open Zaak
    Then Open Zaak answers 401 or 403
""")
def test_bad_token_is_refused(http: requests.Session, urls: dict[str, str], client_id: str, wrong: str) -> None:
    """A token with a wrong signature, or one that is no JWT, is refused (TA reg-121, 22b)."""
    token = zgw_jwt(client_id, "ptest-wrong-secret") if wrong == "secret" else "ptest-bogus"
    response = _get(http, f"{urls['openzaak']}/catalogi/api/v1/catalogussen", token)
    expect_status(response, *REFUSED)
