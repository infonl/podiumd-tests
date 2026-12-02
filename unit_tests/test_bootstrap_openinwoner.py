"""Unit tests for Open Inwoner's bootstrap pages and settings."""

import pytest

from podiumd_tests.bootstrap.openinwoner import ACCEPTANCE_SETTINGS
from podiumd_tests.bootstrap.openinwoner import HAALCENTRAAL_CONFIG
from podiumd_tests.bootstrap.openinwoner import MIJN_VRAGEN
from podiumd_tests.bootstrap.openinwoner import OI_PAGES
from podiumd_tests.bootstrap.openinwoner import OI_VIRUS_SCAN
from podiumd_tests.bootstrap.openinwoner import SITE_CONFIGURATION
from podiumd_tests.bootstrap.runner import Context
from podiumd_tests.credential_store import CredentialStore
from podiumd_tests.kube import Kube


@pytest.mark.parametrize(
    ("clamav", "fields"),
    [
        ("clamav:3310", {"enable_virus_scan": True, "clamav_host": "clamav", "clamav_port": 3310}),
        ("", {}),
    ],
)
def test_virus_scan_sets_clamav_of_the_profile(env_factory, profile_factory, fake_runner, clamav, fields):
    ctx = Context(
        env_factory(profile_factory(settings={"clamav": clamav})), CredentialStore(Kube("c", "n", fake_runner))
    )
    assert OI_VIRUS_SCAN.context_params
    assert OI_VIRUS_SCAN.context_params(ctx) == {"configs": {SITE_CONFIGURATION: fields}}


def test_settings_link_brp_and_the_pages_have_mijn_vragen_but_no_inbox():
    assert ACCEPTANCE_SETTINGS[HAALCENTRAAL_CONFIG] == {"service": {"service": "brp-api"}}
    apphooks = [page.get("apphook") for page in OI_PAGES]
    assert "InboxApphook" not in apphooks
    # The redirect points into the cases apphook, so its page comes first.
    assert OI_PAGES.index(MIJN_VRAGEN) > apphooks.index("CasesApphook")
