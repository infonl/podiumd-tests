"""Unit tests for the findings of check-env."""

from podiumd_tests.check_env import Finding
from podiumd_tests.check_env import findings
from podiumd_tests.check_env import report
from podiumd_tests.doctor import Check
from podiumd_tests.results import Details
from podiumd_tests.results import Entry


def test_findings_are_the_failing_prerequisites_and_the_failed_tests():
    checks = [
        Check("url zac", "fail", "https://zac.x: HTTP 503", "environment down?"),
        Check("secret zgw_client_secret", "ok", "k8s_secret"),
        Check("zac users", "warn", "no ZAC role: ptest-admin"),
        Check("workloads podiumd", "warn", "not ready: zac"),
        Check("cilium", "warn", "agent not ready"),
        Check("lock", "warn", "held by podiumd-minikube"),
    ]
    details = Details(
        failures=[
            Entry(
                "tests.smoke.test_cluster::test_pods_healthy",
                "AssertionError: unhealthy pods: zac",
                group="platform",
                fix="read its logs",
                blocks=True,
            ),
            Entry("tests.smoke.test_tls::test_certificate[zac]", "9 days left", group="certificates", fix="renew"),
            Entry("tests.component.test_x::test_y[a.b]", "ImportError: no module"),
            Entry(
                "tests.component.keycloak.test_realm::test_z",
                "podiumd_tests.auth.keycloak.TokenError: token request for 'admin' failed: HTTP 403",
                group="certificates",
                fix="disable the account console",
            ),
        ]
    )
    assert findings(checks, details, wiring=True) == [
        Finding("prerequisites", "url zac", "https://zac.x: HTTP 503", "environment down?", blocks=True),
        Finding("prerequisites", "zac users", "no ZAC role: ptest-admin", ""),
        Finding("platform", "test_cluster::test_pods_healthy", "unhealthy pods: zac", "read its logs", blocks=True),
        Finding("certificates", "test_tls::test_certificate[zac]", "9 days left", "renew"),
        Finding("prerequisites", "test_x::test_y[a.b]", "ImportError: no module", "", blocks=True),
        Finding(
            "prerequisites",
            "test_realm::test_z",
            "podiumd_tests.auth.keycloak.TokenError: token request for 'admin' failed: HTTP 403",
            "",
        ),
    ]


def test_bootstrap_is_a_finding_only_where_the_profile_allows_wiring():
    checks = [
        Check("bootstrap infra-mock-server", "fail", "missing", "run bootstrap"),
        Check("zac users", "warn", "no ZAC role: ptest-admin"),
    ]
    users = Finding("prerequisites", "zac users", "no ZAC role: ptest-admin", "")
    mock_server = Finding("prerequisites", "bootstrap infra-mock-server", "missing", "run bootstrap", blocks=True)
    assert findings(checks, Details(), wiring=True) == [mock_server, users]
    assert findings(checks, Details(), wiring=False) == [users]


def test_report_lists_the_findings_per_owner_then_known_defects_and_skip_reasons():
    found = [
        Finding("wiring", "test_oidc::test_keycloak_discovery", "issuer differs", "fix the client"),
        Finding("certificates", "test_web_security::test_certificate_is_valid_long_enough[zac]", "9 days left", ""),
        Finding("platform", "test_cluster::test_jobs_succeeded", "failed jobs: x", "rerun", blocks=True),
    ]
    skip = "requires: cluster (kubectl failed)"
    details = Details(
        xfailed=[Entry("t1", "[open-zaak-20] leftover Service")],
        skipped=[Entry("t2", skip), Entry("t3", skip)],
    )
    assert report("test-dimp", found, details) == "\n".join(
        [
            "# check-env test-dimp",
            "",
            "Findings: 3.",
            "",
            "## hosting/platform",
            "",
            "- Certificates and outbound links, `test_web_security::test_certificate_is_valid_long_enough[zac]`: 9 days left",
            "- Platform, `test_cluster::test_jobs_succeeded`: failed jobs: x; fix: rerun; blocks the next tiers",
            "",
            "## functioneel beheer / platform",
            "",
            "- Wiring, `test_oidc::test_keycloak_discovery`: issuer differs; fix: fix the client",
            "",
            "## functioneel beheer",
            "",
            "No findings.",
            "",
            "## podiumd-tests setup",
            "",
            "No findings.",
            "",
            "## Known defects (no finding)",
            "",
            "- [open-zaak-20] leftover Service (1)",
            "",
            "## Skipped",
            "",
            f"- {skip} (2)",
            "",
        ]
    )
