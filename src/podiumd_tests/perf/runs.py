"""The Locust runs of the perf tier: their command, endpoints and gateway scenarios.

This module must not import locust: it monkey-patches the standard library on import, which only
the Locust process may have.
"""

from __future__ import annotations

import json
import sys

from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from podiumd_tests.bootstrap.steps import ADMIN
from podiumd_tests.bootstrap.steps import DIGID_IDENTITIES
from podiumd_tests.bootstrap.steps import KCC
from podiumd_tests.bootstrap.steps import ZAC_ROLE_USERS
from podiumd_tests.config import default_envs_dir
from podiumd_tests.config import load_profile
from podiumd_tests.environment import Environment
from podiumd_tests.openinwoner import MIJN_ZAKEN_WIRING
from podiumd_tests.perf.stats import labelled

if TYPE_CHECKING:
    from argparse import ArgumentParser
    from collections.abc import Callable
    from collections.abc import Mapping
    from collections.abc import Sequence
    from pathlib import Path


def locust_command(  # noqa: PLR0913  # the run's settings
    locustfile: Path, users: str, run_time: str, csv_prefix: Path, env: str, *, urls: Mapping[str, str]
) -> list[str]:
    """Return a headless Locust run of the locustfile against the environment at urls, its CSVs at csv_prefix.

    urls: the component URLs as this console reaches them (the `urls` fixture: in-cluster ones port-forwarded).
    """
    command = [sys.executable, "-m", "locust", "-f", str(locustfile), "--headless", "--only-summary"]
    command += ["--users", users, "--spawn-rate", users, "--run-time", run_time, "--exit-code-on-error", "0"]
    command += ["--csv", str(csv_prefix), "--csv-full-history"]
    return [*command, "--podiumd-env", env, "--podiumd-urls", json.dumps(dict(urls), sort_keys=True)]


def add_environment_arguments(parser: ArgumentParser) -> None:
    """Add a locustfile's --podiumd-env and --podiumd-urls, which locust_command sets."""
    parser.add_argument("--podiumd-env", required=True, help="environment profile name")
    parser.add_argument("--podiumd-urls", required=True, help="JSON of the component URLs this console reaches")


def locust_environment(env: str, urls: str) -> Environment:
    """Return the environment of the profile with the component URLs of --podiumd-urls (JSON) in place of its own."""
    profile = load_profile(env, default_envs_dir())
    return Environment(replace(profile, urls={**profile.urls, **json.loads(urls)}))


# A word the volume corpus, KISS's kennisbank and the portal's products all use.
SEARCH_TERM = "aanvraag"

# Each Locust user that makes these gets a zaak and a DigiD login of its own (perf.portal_calls).
PORTAL_CALLS = ("oi_mijn_zaken", "oi_zaak_status")
# Endpoint name -> the component it needs. Reads are TA's k6 api-perf.js; writes create and delete
# their own objects; searches are what users type in ZAC, KISS and the portal.
ENDPOINTS = {
    "oz_zaken": "openzaak",
    "oz_zaaktypen": "openzaak",
    "ok2_partijen": "openklant",
    "brp_persoon": "api-proxy",
    "kc_discovery": "keycloak",
    "oz_zaak_create": "openzaak",
    "ok2_klantcontact_create": "openklant",
    "oz_zaken_by_bsn": "openzaak",
    "ok2_partij_by_bsn": "openklant",
    "obj_vac_create": "objecten",
    "obj_vac_search": "objecten",
    "zac_search": "zac",
    "kiss_search": "kiss",
    "oi_search": "openinwoner",
    # Open Zaak's performance_test (open-zaak/open-zaak): documents at a deep page with ordering, and zaken for a
    # client with rights on one zaaktype (bootstrap step openzaak-client-productaanvraag, which needs ZAC).
    "oz_documenten_ordered": "openzaak",
    "oz_zaken_one_zaaktype": "zac",
    # Baseflow's DMF PoC document mix (cg-dmf-poc k6/perf.js) and Open Notificaties' notificatie.
    "oz_document_get": "openzaak",
    "oz_document_create": "openzaak",
    "oz_document_patch": "openzaak",
    "oz_oio_list": "openzaak",
    "oz_zio_create": "openzaak",
    "onrc_notificatie": "opennotificaties",
    # Keycloak's password login and client-credentials grant, with ZAC's test users and its zac-admin-client.
    "kc_login": "zac",
    "kc_client_credentials": "zac",
    # ZAC's create-load.py: a zaak started in ZAC, and a document uploaded to it.
    "zac_zaak_create": "zac",
    "zac_document_upload": "zac",
    # Lists with related objects inlined (expand): memory growth in Open Klant #636 and Open Zaak #1837.
    "oz_zaken_expand": "openzaak",
    "ok2_klantcontacten_expand": "openklant",
    # Objecten's performance_test (maykinmedia/open-object): a page of 500 objects ordered on a data attribute.
    "obj_vac_ordered": "objecten",
    # ZaakBrug #714: genereerZaakIdentificatie answered Fo03 faults under concurrent load.
    "zaakbrug_genereer": "zaakbrug",
    # Open Inwoner's performance-tests: a DigiD inwoner's Mijn zaken and a zaak's status.
    **dict.fromkeys(PORTAL_CALLS, "openinwoner"),
}

# Keycloak's sizing guide: what one vCPU serves per second (keycloak.org high-availability, CPU and memory sizing).
KEYCLOAK_PER_VCPU = {"kc_login": 15, "kc_client_credentials": 120}
# The accounts of kc_login. Not the test admin: every Locust user logs in as the admin when it starts.
LOGIN_USERS = tuple(ZAC_ROLE_USERS.values())


# The bootstrap steps of the locustfile's ApiUser calls.
API_USER_STEPS = ("openzaak-client", "openklant-token", "objecten-token", "openzaak-zaaktype", ADMIN.name, KCC.name)
# Steps that a profile may not allow (wiring): without them, the component's calls are left out of the load.
COMPONENT_STEPS = {
    "zac": ("openzaak-client-productaanvraag", *(user.name for user in LOGIN_USERS)),
    "openinwoner": (*(user.name for user in DIGID_IDENTITIES), *MIJN_ZAKEN_WIRING),
    # The perf kanaal.
    "opennotificaties": ("opennotificaties-kanalen",),
}
# Profile settings a component's calls need: ZAC creates its zaken of this zaaktype.
COMPONENT_SETTINGS = {"zac": "productaanvraag_zaaktype"}


# The urls the load calls, and the components left out with the reason.
type Loadable = tuple[dict[str, str], dict[str, str]]


type Need = Callable[..., None]


def load_scope(urls: Mapping[str, str], need: Need, settings: Mapping[str, str]) -> Loadable:
    """Return the urls whose ApiUser calls have their bootstrap (need) and settings, and the components left out."""
    need(*API_USER_STEPS)
    left_out: dict[str, str] = {}
    for component, names in COMPONENT_STEPS.items():
        if component in urls:
            try:
                need(*names)
            except pytest.skip.Exception as skipped:
                left_out[component] = str(skipped.msg)
    for component, setting in COMPONENT_SETTINGS.items():
        missing = not settings.get(setting)
        if missing and component in urls:
            left_out.setdefault(component, f"no profile setting {setting}")
    loaded = {component: url for component, url in urls.items() if component not in left_out}
    return loaded, left_out


# The ramp's calls (tests/perf/test_ramp_perf.py): a working day's mix of logins, ZAC work, searches and reads.
RAMP_MIX = (
    "kc_login",
    "zac_zaak_create",
    "zac_document_upload",
    "zac_search",
    "kiss_search",
    "oi_search",
    "oz_zaken",
    "ok2_partij_by_bsn",
)

# The soak's calls (tests/perf/test_soak_perf.py): lists with expand, writes, searches and logins.
SOAK_MIX = (
    "oz_zaken_expand",
    "ok2_klantcontacten_expand",
    "oz_zaak_create",
    "oz_document_create",
    "ok2_klantcontact_create",
    "obj_vac_create",
    "onrc_notificatie",
    "brp_persoon",
    "kc_login",
    "zac_zaak_create",
    "zac_search",
    "kiss_search",
    "oi_search",
)


def api_calls(urls: Mapping[str, str], components: Sequence[str]) -> list[str]:
    """Return the endpoints of the loaded components, only those of components when given (--component)."""
    chosen = set(components or urls).intersection(urls)
    return sorted(endpoint for endpoint, component in ENDPOINTS.items() if component in chosen)


def mix_arguments(mix: Sequence[str], urls: Mapping[str, str], run_tag: str) -> list[str]:
    """Return the locustfile's arguments for ApiUser to make the calls of the mix whose component is at urls.

    Users finish their round when the run ends, so every write is deleted.
    """
    calls = ",".join(call for call in mix if ENDPOINTS[call] in urls)
    return ["--stop-timeout", "60", "--podiumd-run-tag", run_tag, "--podiumd-calls", calls]


def ramp_steps(text: str) -> tuple[int, ...]:
    """Return the user counts of --perf-ramp ("2,4,8,16"); ValueError unless they are positive and ascending."""
    steps = tuple(int(step) for step in text.split(","))
    if steps[0] < 1 or list(steps) != sorted(set(steps)):
        msg = f"--perf-ramp {text!r}: expected ascending user counts such as 2,4,8,16"
        raise ValueError(msg)
    return steps


def ramp_users(steps: Sequence[int], step_s: float, run_time_s: float) -> int | None:
    """Return the users of the ramp's step at run_time_s seconds, each step_s long; None once the last has ended."""
    index = int(run_time_s // step_s)
    return steps[index] if index < len(steps) else None


# Open Zaak #2577: every user links documents to one zaak (tests/perf/test_hot_zaak_perf.py), whose stats are split
# per HOT_ZAAK_BUCKET links (stats.labelled) to compare the first links with the last.
HOT_ZAAK = "oz_hot_zio_create"
HOT_ZAAK_LINKS = 400
HOT_ZAAK_BUCKET = 100


def hot_zaak_label(started: int) -> str:
    """Return the stats name of a link with `started` links before it: HOT_ZAAK labelled with its bucket."""
    return labelled(HOT_ZAAK, started - started % HOT_ZAAK_BUCKET)


# Anonymous requests through the public gateway, one Locust run each (tests/perf/test_gateway_perf.py), to compare
# gateway settings such as upstream keep-alive. Name -> (component, path, expected status); kiss_page also loads
# the scripts and stylesheets of the page.
GATEWAY_SCENARIOS = {
    "kiss_healthz": ("kiss", "/healthz", 200),
    "kiss_healthcheck": ("kiss", "/api/healthcheck", 200),
    "kiss_page": ("kiss", "/", 200),
    # KISS answers an anonymous API call with a challenge, without calling a backend.
    "kiss_challenge": ("kiss", "/api/search/sources", 302),
    # Control: a route that keeps upstream keep-alive.
    "openzaak_root": ("openzaak", "/zaken/api/v1/", 200),
}
