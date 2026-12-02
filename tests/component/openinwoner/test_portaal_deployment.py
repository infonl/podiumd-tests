"""Open Inwoner's deployment: setup_configuration, the web server, celery-beat and upgrade-check, read from the cluster."""

from __future__ import annotations

import re
import shlex

from typing import TYPE_CHECKING
from typing import cast

import pytest

from podiumd_tests.django_snippets import run_snippet
from podiumd_tests.json_data import entries
from podiumd_tests.json_data import section
from podiumd_tests.json_data import strings
from podiumd_tests.kube import metadata_name
from podiumd_tests.openinwoner import OI_TESTSCRIPT
from podiumd_tests.workloads import component_versions
from podiumd_tests.workloads import parse_version
from podiumd_tests.workloads import pod_containers
from podiumd_tests.workloads import workload_pods

if TYPE_CHECKING:
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject

pytestmark = [pytest.mark.component, pytest.mark.requires("openinwoner", "cluster")]

# A YAML that enables one step; the environment variables are the switches of setup_configuration before 2.5.0.
YAML = "sites_config_enable: true\nsites_config:\n  items: []\n"
OLD_SWITCHES = "SITE_CONFIG_ENABLE=True ZGW_CONFIG_ENABLE=True"
# Beat publishes the sentinel every minute and touches its liveness file on each publish.
SENTINEL_MAX_AGE = 90
# uWSGI's report of a worker that crashed on a segmentation fault, and the exit code of a container that did.
SEGFAULT = re.compile(r"killed by signal 11\b|Segmentation fault|SIGSEGV")
SEGFAULT_EXIT_CODE = 139
# Each process's command line in the container, one a line.
COMMAND_LINES = r'for p in /proc/[0-9]*; do tr "\0" " " <"$p/cmdline"; echo; done'
# Logs of the running containers since their start; a pod lives at most this long between nightly rebuilds.
LOG_WINDOW = "168h"


@pytest.mark.source(
    OI_TESTSCRIPT, "D3 Draai `setup_configuration` met een YAML-bestand. Zet daarnaast een oude omgevingsvariabel"
)
@pytest.mark.scenario("""
    Given a configuration YAML that enables the sites step
    And the environment switches of the older configuration set for the site and ZGW steps
    When setup_configuration validates the YAML in Open Inwoner
    Then the sites step is enabled and valid
    And the site and ZGW steps stay disabled
""")
def test_setup_configuration_takes_the_yaml_and_ignores_old_variables(podiumd_env: Environment) -> None:
    """setup_configuration follows the YAML and ignores SITE_CONFIG_ENABLE and ZGW_CONFIG_ENABLE."""
    script = (
        f'f=$(mktemp --suffix=.yaml); printf %s {shlex.quote(YAML)} >"$f"; {OLD_SWITCHES}'
        ' python src/manage.py setup_configuration --validate-only --yaml-file "$f"; rm "$f"'
    )
    output = podiumd_env.kube.exec(podiumd_env.deployment_for("openinwoner"), "sh", "-c", script, timeout=120)
    # The list of configured steps; the list of skipped steps after it gives the reason instead.
    steps = dict(
        re.findall(r"^\s+(.+?) from <class '[^']+'> \[(enabled|\*\*\*disabled\*\*\*)\]$", output, re.MULTILINE)
    )
    assert steps.get("Sites configuration") == "enabled", output
    assert steps.get("Site configuration") == "***disabled***", output
    assert steps.get("Openzaak configuration") == "***disabled***", output
    assert "Valid configuration settings found for all steps." in output


@pytest.mark.source(
    OI_TESTSCRIPT,
    "F15 Controleer of de Celery-taak 'Beat health sentinel' elke minuut draait. Controleer de heal",
)
@pytest.mark.scenario("""
    Given Open Inwoner's celery-beat runs
    Then the periodic task Beat health sentinel is enabled for every minute
    And beat published a task in the last one and a half minutes
""")
def test_beat_publishes_the_sentinel_every_minute(podiumd_env: Environment) -> None:
    """The Beat health sentinel is scheduled every minute and beat's liveness file is fresh."""
    beat = f"{podiumd_env.deployment_for('openinwoner')}-beat"
    found = cast("JsonObject", run_snippet(podiumd_env.kube, beat, "oi_beat_sentinel", {}))
    assert (found["crontab"], found["enabled"]) == ("* * * * *", True)
    age = found["liveness_age"]
    assert isinstance(age, float), "beat has no liveness file"
    assert age < SENTINEL_MAX_AGE


@pytest.mark.source(OI_TESTSCRIPT, "F17 Controleer of django-upgrade-check actief is op de omgeving.")
@pytest.mark.scenario("""
    Given Open Inwoner runs
    Then upgrade-check recorded the running version, as the image tag names it
    And it recorded it for each running web pod
""")
def test_upgrade_check_records_the_running_version(podiumd_env: Environment) -> None:
    """The newest upgrade-check record is the running release; each web pod recorded it at its start."""
    web = podiumd_env.deployment_for("openinwoner")
    found = cast("JsonObject", run_snippet(podiumd_env.kube, web, "oi_upgrade_check", {}))
    release = str(found["release"])
    assert parse_version(release.removeprefix("v")) == component_versions(podiumd_env, ["openinwoner"])["openinwoner"]
    records = entries(found["records"])
    assert (records[0]["version"], records[0]["git_sha"]) == (release, found["git_sha"])
    recorded = {str(record["machine_name"]) for record in records if record["version"] == release}
    assert {metadata_name(pod) for pod in workload_pods(podiumd_env, web)} <= recorded


@pytest.mark.source(
    OI_TESTSCRIPT, "B1 Start de webserver en controleer het opstartcommando en de logs tijdens normaal gebruik."
)
@pytest.mark.scenario("""
    Given Open Inwoner's web server runs
    Then its log has no worker that crashed on a segmentation fault
    And no web container ended on one
""")
def test_web_server_has_no_segfaults(podiumd_env: Environment) -> None:
    """No uWSGI worker crashed on a segmentation fault, and no web container exited with code 139."""
    web = podiumd_env.deployment_for("openinwoner")
    log = podiumd_env.kube.logs(web, since=LOG_WINDOW, container=web, timeout=120)
    assert not SEGFAULT.findall(log)
    ended = [
        f"{metadata_name(pod)}/{status['name']}"
        for pod in workload_pods(podiumd_env, web)
        for status in entries(section(pod, "status").get("containerStatuses"))
        if section(section(status, "lastState"), "terminated").get("exitCode") == SEGFAULT_EXIT_CODE
    ]
    assert not ended


@pytest.mark.source(
    OI_TESTSCRIPT, "B1 Start de webserver en controleer het opstartcommando en de logs tijdens normaal gebruik."
)
@pytest.mark.scenario("""
    Given Open Inwoner's image starts uWSGI with lazy-apps
    When the web server runs
    Then the running uWSGI has lazy-apps
""")
def test_web_server_runs_with_lazy_apps(podiumd_env: Environment) -> None:
    """The image's start script and the running uWSGI both use --lazy-apps."""
    web = podiumd_env.deployment_for("openinwoner")
    assert "--lazy-apps" in podiumd_env.kube.exec(web, "cat", "/start.sh")
    workload = podiumd_env.kube.get_json("deployment", web)
    container = next(c for c in pod_containers(workload, with_init=False) if c.get("name") == web)
    command = strings(container.get("command"))
    if command:
        pytest.skip(f"{web}'s deployment replaces the image's start command: {' '.join(command)}")
    uwsgi = [
        line for line in podiumd_env.kube.exec(web, "sh", "-c", COMMAND_LINES).splitlines() if line.startswith("uwsgi ")
    ]
    assert uwsgi, "no uwsgi process"
    assert all("--lazy-apps" in line for line in uwsgi), uwsgi
