"""Is the Berichtenbox (MOBB) chain set up where OMC reads Open VTB? Read-only.

The chain itself (a bericht through Open VTB, Open Notificaties and OMC to Notify) is in the integration tier:
tests/integration/test_omc_bericht.py.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from podiumd_tests.bootstrap.omc import LISTEN_PATH
from podiumd_tests.bootstrap.omc import is_reading_openvtb
from podiumd_tests.responses import url_host
from podiumd_tests.seed.opennotificaties import abonnementen
from podiumd_tests.seed.opennotificaties import is_sent_cloudevents
from podiumd_tests.seed.openvtb import BERICHT_EVENTS
from podiumd_tests.seed.openvtb import BERICHT_PUBLISHED
from podiumd_tests.seed.openvtb import notifications_api_root
from podiumd_tests.workloads import is_chart_older_than

if TYPE_CHECKING:
    from podiumd_tests.environment import Environment

pytestmark = [
    pytest.mark.smoke,
    pytest.mark.requires("omc", "openvtb", "cluster"),
    pytest.mark.source("Jira IN-3501", "Where OMC reads Open VTB, the settings the Berichtenbox chain needs are set."),
]


# The host suffix of a Kubernetes Service, which an in-cluster client may use instead of the public host.
IN_CLUSTER = ".svc.cluster.local"


@pytest.fixture(name="berichtenbox_env")
def fixture_berichtenbox_env(podiumd_env: Environment) -> Environment:
    """The environment, where OMC reads Open VTB; skip elsewhere."""
    if not is_reading_openvtb(podiumd_env):
        pytest.skip("OMC's ZGW_ENDPOINT_OPENVTB is not set: the Berichtenbox scenario is off")
    return podiumd_env


@pytest.mark.scenario("""
    Given OMC reads Open VTB's berichten for the Berichtenbox
    Then OMC knows where to fetch a bericht's bijlagen from
""")
def test_omc_fetches_bijlagen_from_the_documenten_api(berichtenbox_env: Environment) -> None:
    """OMC's ZGW_ENDPOINT_DOCUMENTEN is set; without it every bericht goes out without its PDF."""
    endpoint = berichtenbox_env.variable("omc", "ZGW_ENDPOINT_DOCUMENTEN")
    assert endpoint, (
        "OMC's ZGW_ENDPOINT_DOCUMENTEN is empty: set omc.settings.zgw.endpoint.documenten to Open Zaak's Documenten API"
    )


@pytest.mark.scenario("""
    Given OMC reads Open VTB's berichten for the Berichtenbox
    Then Open VTB publishes its events to this environment's Open Notificaties under its own source
""")
def test_open_vtb_publishes_to_open_notificaties(berichtenbox_env: Environment) -> None:
    """Open VTB's Open Notificaties service is on the environment's Open Notificaties host, and NOTIFICATIONS_SOURCE
    is set; otherwise it sends no event."""
    problems = []
    api_root = notifications_api_root(berichtenbox_env)
    expected = url_host(berichtenbox_env.profile.urls["opennotificaties"])
    if not api_root:
        problems.append("Open VTB has no Open Notificaties service (setup_configuration notifications_config)")
    elif url_host(api_root) != expected and not url_host(api_root).endswith(IN_CLUSTER):
        # Another host may still resolve (wildcard DNS) and reach Open Notificaties, which answers 400 to it.
        problems.append(
            f"Open VTB's Open Notificaties service {api_root} is not on {expected} or an in-cluster Service"
        )
    if not berichtenbox_env.variable("openvtb", "NOTIFICATIONS_SOURCE"):
        problems.append("Open VTB's NOTIFICATIONS_SOURCE is empty (openvtb.extraEnvVars)")
    assert not problems, "; ".join(problems)


@pytest.mark.requires("opennotificaties")
@pytest.mark.source(
    "upstream Dimpact-Samenwerking/helm-charts charts/podiumd/docs/_UPGRADE_PATHS/4.10.3-to-4.11.0-upgrade.md",
    "Step C4: OMC needs an abonnement on Open VTB's bericht CloudEvents, which carries no kanaal.",
)
@pytest.mark.check_env(
    "wiring", "create OMC's abonnement on the bericht CloudEvents (upgrade guide 4.10.3-to-4.11.0, step C4)"
)
@pytest.mark.scenario("""
    Given OMC reads Open VTB's berichten for the Berichtenbox
    When Open Notificaties' abonnementen are read
    Then one sends the CloudEvent of a published bericht to OMC
""")
def test_omc_receives_the_cloudevents_of_berichten(berichtenbox_env: Environment) -> None:
    """An abonnement sends Open VTB's bericht CloudEvents to OMC's callback; without it no bericht reaches OMC."""
    if is_chart_older_than(berichtenbox_env, (4, 11, 0)):
        pytest.skip("podiumd chart older than 4.11.0: the bericht CloudEvents abonnement is an upgrade step of 4.11.0")
    listed = abonnementen(berichtenbox_env)
    assert is_sent_cloudevents(listed, LISTEN_PATH, BERICHT_PUBLISHED), (
        f"no abonnement with sendCloudevents and a filter on {BERICHT_EVENTS} has a callback ending in {LISTEN_PATH}"
    )
