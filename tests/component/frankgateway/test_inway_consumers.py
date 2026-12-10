"""Frank!Gateway's inway lets in only the consumers OpenBao lists and the route allows, by their client certificate.

The cases run in this order on one worker (xdist group): worst first, because the inway caches consumers for 300 s.
"""

from __future__ import annotations

import json
import secrets

from datetime import UTC
from datetime import datetime
from http import HTTPStatus
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import pytest

from podiumd_tests.defects import DefectSymptomError
from podiumd_tests.defects import symptom
from podiumd_tests.grafana import connected_grafana
from podiumd_tests.grafana import logged_lines
from podiumd_tests.inway import ALLOWED
from podiumd_tests.inway import CASES
from podiumd_tests.inway import CONSUMERS_COMMAND
from podiumd_tests.inway import ECHO_PATH
from podiumd_tests.inway import answer
from podiumd_tests.inway import answers
from podiumd_tests.inway import consumers_command
from podiumd_tests.inway import forged_headers
from podiumd_tests.inway import identity_files
from podiumd_tests.inway import is_expected
from podiumd_tests.inway import make_identity
from podiumd_tests.inway import missing_identities
from podiumd_tests.inway import register
from podiumd_tests.inway import secret_name
from podiumd_tests.inway import unregister
from podiumd_tests.process import run_process
from podiumd_tests.wait import wait_until

if TYPE_CHECKING:
    from pathlib import Path

    import requests

    from podiumd_tests.credentials import SecretResolver
    from podiumd_tests.environment import Environment
    from podiumd_tests.inway import Case

pytestmark = [
    pytest.mark.component,
    pytest.mark.requires("inway"),
    pytest.mark.xdist_group("inway"),
    pytest.mark.source(
        "external podiumd-infra src/podiumd_infra/waf_check.py (waf-mtls-check)",
        "The aag rig's client-certificate test: the inway admits a consumer by the certificate the edge verified.",
    ),
]

# The ports an FSC inway must answer on (FSC test suite, Inway-Port-1).
FSC_PORTS = (443, 8443)
# A registered consumer the route does not allow, and an identity nobody registered.
NOT_ALLOWED = "partner-b"
UNREGISTERED = "partner-c"
LOKI_TIMEOUT = 120
# The inway's consumer cache lives 300 s.
CACHE_TIMEOUT = 330
AAG_ROUND = "upstream Dimpact-Samenwerking/helm-charts charts/podiumd/docs/apps/frankgateway/frankgateway-aag-test-round-ontw-dim1.md"


@pytest.fixture(name="identities")
def fixture_identities(credentials: SecretResolver) -> None:
    """Skips unless the profile or bootstrap has the inway's test identities."""
    missing = missing_identities(credentials)
    if missing:
        pytest.skip(f"inway test identities missing: {', '.join(missing)}")


@pytest.mark.usefixtures("identities")
@pytest.mark.parametrize("case", [pytest.param(case, id=case.name) for case in CASES])
@pytest.mark.source(
    "external commonground/standards/fsc test-suite/inway.md Inway-Incoming-Request-4",
    "The inway denies a request whose certificate its trust anchor did not sign.",
)
@pytest.mark.scenario("""
    Given consumers partner-a and partner-b in OpenBao, and an inway route that allows partner-a only
    When a caller calls the route without a certificate, with its own, a self-signed one, or hand-written headers
    Then partner-a gets the upstream's answer
    And partner-b is refused as not allowed, an unknown or self-signed certificate as unknown
    And a request without a client certificate is refused
    And hand-written certificate headers never count as a verified certificate
""")
def test_inway_admits_only_the_allowed_consumer(
    http: requests.Session,
    urls: dict[str, str],
    credentials: SecretResolver,
    tmp_path: Path,
    case: Case,
) -> None:
    """The inway's answer to one consumer case of podiumd-infra's waf-mtls-check."""
    url = urls["inway"] + ECHO_PATH
    if case.plain_http:
        url = url.replace("https://", "http://", 1)
    headers = forged_headers(credentials.get(secret_name(ALLOWED))) if case.forged else {}
    certificate = None
    if case.identity:
        pem = make_identity(run_process, None, tmp_path, case.identity) if case.self_signed else None
        certificate = identity_files(pem or credentials.get(secret_name(case.identity)), case.identity, tmp_path)
    status, body = answer(http, url, certificate, headers)
    accepted = " or ".join(f"{expected} {part}".strip() for expected, part in case.answers)
    assert is_expected(case, status, body), f"{case.what}: {status} {body[:200]}, expected {accepted}"


@pytest.mark.source(
    "external commonground/standards/fsc test-suite/inway.md Inway-Port-1",
    "An inway accepts requests on port 443 or 8443.",
)
@pytest.mark.scenario("""
    Given the inway URL partners call
    Then it is https on port 443 or 8443
""")
def test_inway_url_uses_an_fsc_port(urls: dict[str, str]) -> None:
    """The inway's URL is https on port 443 or 8443."""
    parts = urlsplit(urls["inway"])
    assert parts.scheme == "https", f"inway URL {urls['inway']} is not https"
    assert (parts.port or FSC_PORTS[0]) in FSC_PORTS, f"inway URL {urls['inway']} is not on port 443 or 8443"


@pytest.mark.usefixtures("identities")
@pytest.mark.requires("grafana")
# Not strict: an estate that sets frankgateway.accessLog.jsonFormat true has the consumer field.
@pytest.mark.xfail(
    strict=False,
    raises=DefectSymptomError,
    reason="[podiumd-chart-67] podiumd 4.11.0: Frank!Gateway's default access log names no consumer"
    " (frankgateway.accessLog.jsonFormat false); fix requested from helm-charts",
)
@pytest.mark.source(
    "external commonground/standards/fsc test-suite/inway.md Inway-TransactionLog-1",
    "The inway records each request in its transaction log, with the consumer that made it.",
)
@pytest.mark.source(
    "upstream wearefrank/frank-gateway tests/bruno/stdout-logger/01-get-request-200.bru",
    "The gateway logs a request it passes on.",
)
@pytest.mark.source(
    AAG_ROUND, "B19: the access log names the consumer on a 200; the error log the reason on 401 and 403."
)
@pytest.mark.scenario("""
    Given consumers partner-a and partner-b in OpenBao, and an inway route that allows partner-a only
    When partner-b and then partner-a call the route
    Then Loki has the inway's log of the refusal of partner-b, naming partner-b
    And the inway's access log of the admitted call names partner-a
""")
def test_inway_logs_each_consumer_decision(
    http: requests.Session,
    urls: dict[str, str],
    podiumd_env: Environment,
    credentials: SecretResolver,
    tmp_path: Path,
) -> None:
    """The inway's lines in Loki of a 403 name the refused consumer; its access log the admitted one."""
    grafana = connected_grafana(http, urls["grafana"], credentials)
    if grafana is None or not grafana.uid("loki"):
        pytest.skip("no Loki datasource in Grafana, or Grafana needs a login the profile does not provide")
    start = datetime.now(tz=UTC)
    namespace, inway = podiumd_env.profile.kube.namespace, podiumd_env.deployment_for("inway")
    markers = {}
    for name, expected in ((NOT_ALLOWED, HTTPStatus.FORBIDDEN), (ALLOWED, HTTPStatus.OK)):
        # The request line in the inway's log carries the query string.
        markers[name] = f"ptest-{secrets.token_hex(8)}"
        certificate = identity_files(credentials.get(secret_name(name)), name, tmp_path)
        status, body = answer(http, f"{urls['inway']}{ECHO_PATH}?{markers[name]}", certificate, {})
        assert status == expected, f"{name}: {status} {body[:200]}"

    def lines(name: str) -> list[str]:
        return wait_until(
            lambda: logged_lines(grafana, namespace, inway, markers[name], start),
            timeout=LOKI_TIMEOUT,
            description=f"the inway's log lines of the call of {name} in Loki",
        )

    refused = lines(NOT_ALLOWED)
    assert any(NOT_ALLOWED in line for line in refused), refused
    admitted = lines(ALLOWED)
    with symptom():
        logged = [json.loads(line) for line in admitted if line.startswith("{")]
        assert [entry.get("consumer") for entry in logged] == [ALLOWED], admitted


@pytest.mark.destructive
@pytest.mark.usefixtures("identities")
@pytest.mark.source(AAG_ROUND, "B11 and B15: a consumer removed from OpenBao is refused once the 300 s cache expires.")
@pytest.mark.scenario("""
    Given an inway route that allows partner-a only
    When partner-c is registered as a consumer in OpenBao
    Then the inway knows partner-c and refuses it as not allowed
    When partner-c is removed from OpenBao again
    Then the inway refuses partner-c as unknown within the 300 seconds it caches consumers
""")
def test_inway_forgets_a_removed_consumer(
    http: requests.Session,
    urls: dict[str, str],
    podiumd_env: Environment,
    credentials: SecretResolver,
    tmp_path: Path,
) -> None:
    """partner-c answers 403 consumer_not_allowed while registered and 401 unknown_client_certificate after removal.

    Each nginx worker refreshes its cached consumer list on its own, so every probe must show the change.
    """
    command = consumers_command(podiumd_env.profile)
    if command is None:
        pytest.skip(f"profile {podiumd_env.profile.name} has no {CONSUMERS_COMMAND}: the consumers are the owner's")
    runner = podiumd_env.kube.runner
    pem = credentials.get(secret_name(UNREGISTERED))
    certificate = identity_files(pem, UNREGISTERED, tmp_path)
    url = urls["inway"] + ECHO_PATH

    def is_every_answer(status: int, part: str) -> bool:
        return all(got == status and part in body for got, body in answers(http, url, certificate))

    register(runner, command, {UNREGISTERED: pem})
    try:
        wait_until(
            lambda: is_every_answer(HTTPStatus.FORBIDDEN, "consumer_not_allowed"),
            timeout=CACHE_TIMEOUT,
            description=f"the inway knows the registered {UNREGISTERED}",
        )
    finally:
        unregister(runner, command, [UNREGISTERED])
    wait_until(
        lambda: is_every_answer(HTTPStatus.UNAUTHORIZED, "unknown_client_certificate"),
        timeout=CACHE_TIMEOUT,
        description=f"the inway refuses the removed {UNREGISTERED} as unknown",
    )
