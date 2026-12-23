"""Unit tests for the gateways' trust in their register upstreams."""

import json
import subprocess

import pytest

from podiumd_tests.kube import Kube
from podiumd_tests.upstream_trust import API_PROXY
from podiumd_tests.upstream_trust import OUTWAY
from podiumd_tests.upstream_trust import NoHandshakeError
from podiumd_tests.upstream_trust import Upstream
from podiumd_tests.upstream_trust import api_proxy_upstreams
from podiumd_tests.upstream_trust import bundle_source
from podiumd_tests.upstream_trust import chain_problem
from podiumd_tests.upstream_trust import gateway_upstreams
from podiumd_tests.upstream_trust import untrusted
from podiumd_tests.wait import Clock

API_PROXY_CONF = """
http {
  proxy_ssl_verify on;
  server {
    location /api/v2/zoeken {
      proxy_ssl_certificate /etc/nginx/certs/client.crt;
      proxy_ssl_certificate_key /etc/nginx/certs/client.key;
      proxy_ssl_trusted_certificate /etc/nginx/certs/ca.crt;
      proxy_pass https://api.kvk.nl/test/api/v2/zoeken;
    }
    location /api/v1/basisprofielen {
      proxy_ssl_certificate /etc/nginx/certs/client.crt;
      proxy_ssl_certificate_key /etc/nginx/certs/client.key;
      proxy_ssl_trusted_certificate /etc/nginx/certs/ca.crt;
      proxy_pass https://api.kvk.nl/test/api/v1/basisprofielen;
    }
    location /lvbag/ {
      proxy_pass https://bag.example.test:8443/lvbag/;
      proxy_ssl_verify off;
    }
    location /haalcentraal/api/brp/ {
      proxy_pass http://brp-personen-mock:5010/haalcentraal/api/brp/;
    }
  }
}
"""
CHAIN = """
Certificate chain
 0 s:C=NL, O=Kamer van Koophandel, CN=api.kvk.nl
   i:C=IE, O=DigiCert Ireland Limited, CN=DigiCert G2 TLS EU RSA4096 SHA384 2022 CA1
 1 s:C=IE, O=DigiCert Ireland Limited, CN=DigiCert G2 TLS EU RSA4096 SHA384 2022 CA1
   i:C=US, O=DigiCert Inc, OU=www.digicert.com, CN=DigiCert Global Root G2
---
"""
DEPLOYMENT = {
    "spec": {
        "template": {
            "spec": {
                "containers": [{"volumeMounts": [{"name": "certs", "mountPath": "/etc/nginx/certs"}]}],
                "volumes": [{"name": "certs", "secret": {"secretName": "api-proxy-certs"}}],
            }
        }
    }
}
KVK = Upstream(API_PROXY, "api.kvk.nl", 443, ("/api/v2/zoeken",), verify=True, bundle="/etc/nginx/certs/ca.crt")


def test_api_proxy_upstreams_merge_locations_and_inherit_the_servers_directives():
    found = api_proxy_upstreams(API_PROXY_CONF)
    assert len(found) == 2
    kvk, bag = found[0], found[1]
    assert kvk == Upstream(
        API_PROXY,
        "api.kvk.nl",
        443,
        ("/api/v2/zoeken", "/api/v1/basisprofielen"),
        verify=True,
        bundle="/etc/nginx/certs/ca.crt",
        client=("-cert", "/etc/nginx/certs/client.crt", "-key", "/etc/nginx/certs/client.key"),
    )
    assert (bag.host, bag.port, bag.verify, bag.bundle) == ("bag.example.test", 8443, False, "")


ROUTE = {"upstream": {"scheme": "https", "nodes": {"10.0.0.1:443": 1}, "pass_host": "rewrite"}}
ROUTES = {
    "kvk": {**ROUTE, "upstream": {**ROUTE["upstream"], "upstream_host": "api.kvk.nl"}},
    "bag": {"upstream": {"scheme": "https", "nodes": [{"host": "bag.test", "port": 8443}]}},
    "brp": {"upstream": {"scheme": "http", "nodes": {"brp:5010": 1}}},
}
SEED = {"seed.sh": "#!/bin/sh", **{f"route-{key}.json": json.dumps(route) for key, route in ROUTES.items()}}
APISIX = {"routes": [{"id": key, **route} for key, route in ROUTES.items()], "global_rules": []}


@pytest.mark.parametrize(
    "configmaps",
    [
        {"config": {"apisix.json": json.dumps(APISIX), "config.yaml": "apisix: {}"}},
        {"seed-script": SEED},
        {"seed": SEED},
    ],
    ids=["config", "seed-script", "seed"],
)
def test_outway_upstreams_come_from_its_routes(fake_runner, configmaps):
    """Without etcd (helm-charts #884) the routes are in <gateway>-config, before in the seed Job's ConfigMap."""
    fake_runner.answers["exec deploy/frankgateway-outway -- cat"] = (
        0,
        "proxy_ssl_trusted_certificate /ca.crt;\nproxy_ssl_verify on;",
    )
    for suffix in ("config", "seed-script", "seed"):
        data = configmaps.get(suffix)
        answer = "" if data is None else json.dumps({"data": data})
        fake_runner.answers[f"configmap frankgateway-outway-{suffix} --ignore-not-found"] = (0, answer)
    found = gateway_upstreams(Kube("ctx", "podiumd", fake_runner), OUTWAY)
    assert [(u.host, u.port, u.routes, u.verify, u.bundle) for u in found] == [
        ("bag.test", 8443, ("bag",), True, "/ca.crt"),
        ("api.kvk.nl", 443, ("kvk",), True, "/ca.crt"),
    ]


def test_chain_problem_names_the_root_the_bundle_lacks():
    assert chain_problem(f"{CHAIN}Verify return code: 0 (ok)\n") == ""
    missing = f"{CHAIN}Verify return code: 20 (unable to get local issuer certificate)\n"
    assert chain_problem(missing) == "unable to get local issuer certificate; the bundle lacks DigiCert Global Root G2"
    assert chain_problem(f"{CHAIN}Verify return code: 10 (certificate has expired)\n") == "certificate has expired"
    assert chain_problem("CONNECTED(00000003)\n") == "openssl s_client printed no verify result"


def test_bundle_source_follows_the_mount_to_its_secret():
    assert bundle_source(DEPLOYMENT, "/etc/nginx/certs/ca.crt") == "Secret api-proxy-certs key ca.crt"
    assert bundle_source(DEPLOYMENT, "/etc/ssl/certs/ca-certificates.crt") == (
        "/etc/ssl/certs/ca-certificates.crt of the image"
    )


def test_untrusted_runs_openssl_in_the_gateways_pod(fake_runner):
    kube = Kube("ctx", "podiumd", fake_runner)
    fake_runner.answers["s_client"] = (0, f"{CHAIN}Verify return code: 20 (unable to get local issuer certificate)\n")
    assert untrusted(kube, KVK, DEPLOYMENT) == (
        "api.kvk.nl:443 (api-proxy /api/v2/zoeken): unable to get local issuer certificate; the bundle lacks "
        "DigiCert Global Root G2 (CA bundle: Secret api-proxy-certs key ca.crt)"
    )
    assert "exec deploy/api-proxy -- timeout 10 openssl s_client -connect api.kvk.nl:443" in " ".join(
        fake_runner.calls[0]
    )
    fake_runner.answers["s_client"] = (0, f"{CHAIN}Verify return code: 0 (ok)\n")
    assert untrusted(kube, KVK, DEPLOYMENT) == ""
    fake_runner.calls.clear()
    fake_runner.answers["s_client"] = (1, "connect:errno=2")
    pauses: list[float] = []
    clock = Clock(now=lambda: sum(pauses), sleep=pauses.append)
    with pytest.raises(NoHandshakeError, match=r"a TLS handshake of api.kvk.nl:443 .*connect:errno=2"):
        untrusted(kube, KVK, DEPLOYMENT, clock)
    assert (len(fake_runner.calls), pauses) == (3, [50, 50])


def test_untrusted_passes_when_a_later_handshake_attempt_connects():
    answers = iter([(124, ""), (0, f"{CHAIN}Verify return code: 0 (ok)\n")])

    def runner(args, _timeout, _stdin=None):
        code, out = next(answers)
        return subprocess.CompletedProcess(list(args), code, out, "")

    assert untrusted(Kube("ctx", "podiumd", runner), KVK, DEPLOYMENT, Clock(sleep=lambda _pause: None)) == ""
    assert next(answers, None) is None


def test_outway_without_a_routes_configmap_is_a_lookup_error(fake_runner):
    fake_runner.answers.update(
        {
            "exec deploy/frankgateway-outway -- cat": (0, "proxy_ssl_verify on;"),
            "configmap frankgateway-outway-": (0, ""),
        }
    )
    with pytest.raises(LookupError, match="frankgateway-outway-config"):
        gateway_upstreams(Kube("ctx", "podiumd", fake_runner), OUTWAY)
