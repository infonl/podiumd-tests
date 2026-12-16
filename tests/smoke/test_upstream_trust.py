"""The gateways to the registers trust the certificates of KvK, BRP and BAG.

A CA bundle without the upstream's root makes the gateway answer 502 to every call to that upstream.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from podiumd_tests.defects import expect_environment_issue
from podiumd_tests.defects import symptom
from podiumd_tests.upstream_trust import API_PROXY
from podiumd_tests.upstream_trust import OUTWAY
from podiumd_tests.upstream_trust import NoHandshakeError
from podiumd_tests.upstream_trust import gateway_upstreams
from podiumd_tests.upstream_trust import untrusted

if TYPE_CHECKING:
    from podiumd_tests.environment import Environment
    from podiumd_tests.kube import Kube

pytestmark = [
    pytest.mark.smoke,
    pytest.mark.cluster,
    pytest.mark.requires("cluster"),
    pytest.mark.source(
        "podiumd-tests",
        "test-dimp's api-proxy answered 502 to KvK: its CA bundle lacked the root of KvK's certificate.",
    ),
    pytest.mark.check_env("certificates", "add the register's root CA to the gateway's CA bundle"),
]


@pytest.mark.parametrize("gateway", [API_PROXY, OUTWAY])
@pytest.mark.scenario("""
    Given a gateway to the registers (the api-proxy or the Frank!Gateway outway)
    When it connects to each https register it forwards to, with its own CA bundle
    Then it trusts the register's certificate chain
    And a register that answers no connection in two minutes is reported apart from a trust problem
""")
def test_gateway_trusts_its_register_upstreams(
    request: pytest.FixtureRequest, podiumd_env: Environment, kube: Kube, gateway: str
) -> None:
    """Each https upstream the gateway verifies has a certificate chain its CA bundle trusts."""
    deployment = kube.get_optional("deployment", gateway)
    if deployment is None:
        pytest.skip(f"no deployment {gateway}")
    verified = [upstream for upstream in gateway_upstreams(kube, gateway) if upstream.verify]
    if not verified:
        pytest.skip(f"{gateway} verifies no https upstream")
    problems: list[str] = []
    silent: list[str] = []
    for upstream in verified:
        try:
            problems.append(untrusted(kube, upstream, deployment))
        except NoHandshakeError as exc:
            silent.append(str(exc))
    if gateway == API_PROXY:
        expect_environment_issue(
            request, podiumd_env, "externalspodiumd-8", "the api-proxy CA bundle lacks DigiCert Global Root G2"
        )
    with symptom():
        assert not any(problems), "; ".join(filter(None, problems))
    if silent:
        pytest.xfail(f"certificate chain not checked, the register did not answer: {'; '.join(silent)}")
