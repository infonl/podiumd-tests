"""Unit tests for the zgw_consumers Service checks."""

import ssl
import time

from pathlib import Path

import pytest
import requests

from podiumd_tests import zgw_services
from podiumd_tests.zgw_services import SERVICE_REFERENCES
from podiumd_tests.zgw_services import ServiceReference
from podiumd_tests.zgw_services import certificate_problems
from podiumd_tests.zgw_services import list_path
from podiumd_tests.zgw_services import probe_path
from podiumd_tests.zgw_services import reference_problems
from podiumd_tests.zgw_services import service_problem
from podiumd_tests.zgw_services import service_problems
from podiumd_tests.zgw_services import view_config_problems


@pytest.mark.parametrize(
    ("api_root", "path"),
    [
        ("https://openzaak.local/zaken/api/v1/", "statussen"),
        ("https://openklant.kees00.example.nl/klantinteracties/api/v1/", "partijen"),
        ("https://objecten.local/api/v2/", "objects"),
        ("https://test-objecttypen.example.nl/api/v2/", "objecttypes"),
        ("https://notificaties.kees00.example.nl/api/v1/", "kanaal"),
        ("https://referentielijsten.local/api/v1/", "tabellen"),
        ("https://selectielijst.openzaak.nl/api/v1/", None),
        ("http://frankgateway-outway:9080/haalcentraal/api/brp/", None),
    ],
)
def test_list_path_by_api_path_else_host(api_root, path):
    assert list_path(api_root) == path


@pytest.mark.parametrize(
    ("api_root", "path"),
    [
        ("https://objecten.local/api/v2/", "objects"),
        ("http://api-proxy.podiumd.svc.cluster.local/api/", "v2/zoeken"),
        ("http://api-proxy/haalcentraal/api/brp/", ""),
        ("https://selectielijst.openzaak.nl/api/", ""),
    ],
)
def test_probe_path_uses_a_gateways_routed_path(api_root, path):
    assert probe_path(api_root) == path


def service(api_root, status, auth_type="zgw", uuid="u1", *, referenced=True):
    return {
        "uuid": uuid,
        "name": "s1",
        "api_root": api_root,
        "auth_type": auth_type,
        "referenced": referenced,
        "status": status,
    }


@pytest.mark.parametrize(
    ("api_root", "path", "status", "problem"),
    [
        ("https://objecten.local/api/v2/", "objects", 200, None),
        ("https://objecten.local/api/v2/", "objects", 401, "s1 https://objecten.local/api/v2/objects (zgw): 401, "),
        ("https://objecten.local/api/v2/", "objects", "ConnectionError", "ConnectionError, expected 2xx"),
        ("https://openzaak.local/new/api/v1/", None, 200, "no list endpoint for this API in LIST_PATHS"),
        ("https://selectielijst.openzaak.nl/api/v1/", None, 404, None),
        ("https://selectielijst.openzaak.nl/api/v1/", None, 502, "502, expected an answer below 500"),
        ("https://selectielijst.openzaak.nl/api/v1/", None, "Timeout", "Timeout, expected an answer below 500"),
        # The BRP API behind api-proxy only takes POST.
        ("http://api-proxy/haalcentraal/api/brp/", None, 405, None),
        ("http://api-proxy/haalcentraal/api/brp/", None, 503, "503, expected an answer below 500"),
        # The KvK API behind api-proxy is probed on a routed path; KvK answers a search without parameters with 400.
        ("http://api-proxy/api/", None, 400, None),
        ("http://api-proxy/api/", None, 502, "s1 http://api-proxy/api/v2/zoeken (zgw): 502"),
    ],
)
def test_service_problem(api_root, path, status, problem):
    found = service_problem(service(api_root, status), path)
    if problem is None:
        assert found is None
    else:
        assert problem in str(found)


def test_service_problems_probe_each_referenced_service_on_its_list_path(page_env):
    env = page_env(zgw_services)
    unused = service("https://openzaak.local/autorisaties/api/v1/", 403, uuid="u2", referenced=False)
    env.snippet_result = [service("https://openzaak.local/zaken/api/v1/", 403), unused]
    assert service_problems(env, "openformulieren") == [
        "s1 https://openzaak.local/zaken/api/v1/statussen (zgw): 403, expected 2xx with its credentials"
    ]
    assert env.snippets == [
        ("openformulieren", "zgw_services", {"probes": {}, "used": []}),
        ("openformulieren", "zgw_services", {"probes": {"u1": "statussen"}, "used": []}),
    ]


def test_services_used_by_type_count_as_referenced(page_env):
    env = page_env(zgw_services)
    env.snippet_result = []
    service_problems(env, "openbeheer")
    assert env.snippets[0][2]["used"] == [{"api_type": "ztc"}]


def test_reference_problems_name_missing_rows_and_unset_fields(page_env, monkeypatch):
    references = (
        ServiceReference("config.APIConfig", "objecttypen_api_service"),
        ServiceReference("objects_api.ObjectsAPIGroupConfig", "objects_service"),
        ServiceReference("zgw_consumers.Service", where=(("api_type", "ztc"),)),
    )
    monkeypatch.setitem(SERVICE_REFERENCES, "openbeheer", references)
    env = page_env(zgw_services)
    env.snippet_result = [["objecttypen"], [None, "objecten"], []]
    assert reference_problems(env, "openbeheer") == [
        "objects_api.ObjectsAPIGroupConfig.objects_service: unset in 1 of 2 rows",
        "zgw_consumers.Service api_type=ztc: no rows",
    ]
    references = env.snippets[0][2]["references"]
    assert references[2] == {
        "model": "zgw_consumers.Service",
        "field": "",
        "where": {"api_type": "ztc"},
    }


VIEW_CONFIG = """<table><tbody>
<tr><td><strong>Site domain</strong></td><td>openzaak.local</td><td><i class="fas fa-check"></i></td></tr>
<tr><td><strong>NRC</strong></td>
<td><a href="https://on.local/api/v1/">https://on.local/api/v1/</a></td><td><i class="fas fa-check"></i></td></tr>
<tr><td><strong>Type of component</strong></td><td>Notificaties API</td><td><i class="fas fa-minus"></i></td></tr>
<tr><td><strong>Listens to AC notifications?</strong></td><td>Nee</td>
<td><i class="fas fa-times"></i></td></tr>
</tbody></table>"""


@pytest.mark.parametrize(
    ("page", "problems"),
    [
        (VIEW_CONFIG, ["Listens to AC notifications?: Nee"]),
        (VIEW_CONFIG.replace("fa-times", "fa-check"), []),
        (
            VIEW_CONFIG.replace('</a></td><td><i class="fas fa-check">', '</a></td><td><i class="fas fa-times">'),
            ["NRC: https://on.local/api/v1/", "Listens to AC notifications?: Nee"],
        ),
        ("<table></table>", ["https://openzaak.local/view-config/: no configuration checks on the page"]),
    ],
)
def test_view_config_problems_are_the_failed_checks(monkeypatch, response_factory, page, problems):
    url = "https://openzaak.local/view-config/"
    asked = []
    session = requests.Session()
    monkeypatch.setattr(
        session, "get", lambda get_url: asked.append(get_url) or response_factory(body=page.encode(), url=url)
    )
    assert view_config_problems(session, "https://openzaak.local") == problems
    assert asked == [url]


def certificate(days, key_pair, label="c1"):
    expires = time.strftime("%b %d %H:%M:%S %Y GMT", time.gmtime(time.time() + days * 86400 + 3600))
    return {"label": label, "notAfter": expires, "key_pair": key_pair, "pem": f"PEM {label}"}


def with_certificates(client, server, api_root="https://zaken.example.test/api/v1/", *, referenced=True):
    found = service(api_root, None, referenced=referenced)
    return {**found, "client_certificate": client, "server_certificate": server}


def test_certificate_problems_pass_a_matching_pair_and_a_server_chain_that_verifies(page_env, monkeypatch):
    chains = []
    monkeypatch.setattr(
        zgw_services,
        "peer_certificate",
        lambda url, ca_file: chains.append((url, Path(ca_file).read_text(encoding="utf-8"))),
    )
    env = page_env(zgw_services)
    unreferenced = with_certificates(None, certificate(1, key_pair=True), referenced=False)
    env.snippet_result = [with_certificates(certificate(90, key_pair=True), certificate(90, None, "s")), unreferenced]
    assert certificate_problems(env, "openzaak") == []
    assert chains == [("https://zaken.example.test/api/v1/", "PEM s")]


def test_certificate_problems_name_keys_expiry_and_unverified_hosts(page_env, monkeypatch):
    def refuse(_url, ca_file):
        raise ssl.SSLCertVerificationError(1, f"certificate verify failed ({Path(ca_file).suffix})")

    monkeypatch.setattr(zgw_services, "peer_certificate", refuse)
    env = page_env(zgw_services)
    env.snippet_result = [
        with_certificates(certificate(90, None), certificate(5, key_pair=True, label="s")),
        with_certificates(certificate(90, key_pair=False), certificate(90, None, "s"), "http://zaken.local/api/v1/"),
        with_certificates(None, None),
    ]
    assert certificate_problems(env, "openzaak") == [
        "s1 https://zaken.example.test/api/v1/: client certificate c1 has no private key",
        "s1 https://zaken.example.test/api/v1/: server certificate s has a private key",
        "s1 https://zaken.example.test/api/v1/: server certificate s expires in 5 days",
        (
            "s1 https://zaken.example.test/api/v1/: server certificate s does not verify the host: "
            "SSLCertVerificationError certificate verify failed (.pem)"
        ),
        "s1 http://zaken.local/api/v1/: client certificate c1 has a private key that does not match it",
        "s1 http://zaken.local/api/v1/: server certificate s is set on a non-https api_root",
    ]
