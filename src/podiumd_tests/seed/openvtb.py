"""Open VTB test data; every factory registers its deleter."""

from __future__ import annotations

import tempfile

from pathlib import Path
from typing import TYPE_CHECKING
from typing import cast

import pytest

from podiumd_tests.django_snippets import run_snippet
from podiumd_tests.kube import DJANGO_VALUE_MARKER
from podiumd_tests.kube import django_values
from podiumd_tests.lock import file_lock
from podiumd_tests.seed.openzaak import after_period
from podiumd_tests.seed.openzaak import today
from podiumd_tests.workloads import is_chart_older_than

if TYPE_CHECKING:
    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.registry import ResourceRegistry


# Required details per taak endpoint; the IBAN passes the mod-97 check.
TAAK_DETAILS: dict[str, JsonObject] = {
    "urltaken": {"uitvraagLink": "http://example.invalid/"},
    "betaaltaken": {
        "bedrag": "12.50",
        "transactieomschrijving": "ptest leges",
        "doelrekening": {"naam": "ptest", "iban": "NL91ABNA0417164300"},
    },
    "formuliertaken": {
        "formulierDefinitie": {"components": [{"label": "Bewijsstuk", "key": "bewijsstuk", "type": "textfield"}]}
    },
}

# The werkgroep's status model of an externe taak (PvD refinement externe Taak): the statuses each status may change
# to; afgebroken and verwerkt are final.
TAAK_STATUS_CHANGES: dict[str, tuple[str, ...]] = {
    "open": ("uitgevoerd", "niet_uitgevoerd", "afgebroken"),
    "uitgevoerd": ("verwerkt",),
    "niet_uitgevoerd": ("verwerkt",),
    "afgebroken": (),
    "verwerkt": (),
}


def status_changes(*, allowed: bool) -> list[tuple[str, str]]:
    """Return the (from, to) status changes the status model allows, or those it refuses."""
    return [
        (old, new)
        for old, allowed_new in TAAK_STATUS_CHANGES.items()
        for new in TAAK_STATUS_CHANGES
        if new != old and (new in allowed_new) == allowed
    ]


def statuses_to(status: str) -> list[str]:
    """Return the allowed status changes that bring an open taak to status, in order."""
    for old, allowed_new in TAAK_STATUS_CHANGES.items():
        if status in allowed_new:
            return [*statuses_to(old), status]
    return []


# The fields of an externe taak the Open VTB Taken aansluitprofiel (raadpleegTaak) maps to the Interactie API.
PROFILE_FIELDS = (
    "uuid",
    "titel",
    "toelichting",
    "status",
    "einddatumHandelingsTermijn",
    "isGerelateerdAan",
    "handelingsPerspectief",
    "url",
    "taakSoort",
)
# The berichtenbox type of make_bericht's berichttypen: OMC drops a bericht whose type is empty, even when its
# whitelist is "*" (Open VTB allows 8 characters).
BERICHTENBOX_TYPE = "ptest"


def zaak_urn(zaak: JsonObject) -> str:
    """Return the URN of a zaak by its zaaknummer, unique per bronorganisatie; Open Zaak has no zaak URN."""
    return f"urn:nld:rsin:{zaak['bronorganisatie']}:zaak:zaaknummer:{zaak['identificatie']}"


def taak_body(registry: ResourceRegistry, endpoint: str, **fields: object) -> dict[str, object]:
    """Return a taak for an endpoint (urltaken, ...) with its required fields, titel run-tagged; None drops a field."""
    body: dict[str, object] = {
        "titel": registry.tagged(endpoint),
        "einddatumHandelingsTermijn": after_period(today(), "P14D"),
        "details": TAAK_DETAILS[endpoint],
        **fields,
    }
    return {field: value for field, value in body.items() if value is not None}


def without(body: dict[str, object], field: str) -> dict[str, object]:
    """Return a taak body without a field, at the top or in its details."""
    if field in body:
        return {key: value for key, value in body.items() if key != field}
    details = cast("JsonObject", body["details"])
    return {**body, "details": {key: value for key, value in details.items() if key != field}}


def make_taak(taken: ApiClient, registry: ResourceRegistry, endpoint: str, **fields: object) -> JsonObject:
    """Create a taak as taak_body describes it."""
    taak = taken.post(endpoint, taak_body(registry, endpoint, **fields))
    url = str(taak["url"])
    registry.add(f"openvtb taak {url}", lambda: taken.delete(url))
    return taak


def bericht_body(registry: ResourceRegistry, berichttype: str, ontvanger: str, **fields: object) -> dict[str, object]:
    """Return a bericht of berichttype (url) to ontvanger (a URN), onderwerp run-tagged; fields override defaults."""
    return {
        "onderwerp": registry.tagged("bericht"),
        "berichtTekst": "ptest",
        "ontvanger": ontvanger,
        "berichtType": berichttype,
        **fields,
    }


def make_bericht(  # the berichttype's flag is not a field of the bericht
    env: Environment,
    berichten: ApiClient,
    registry: ResourceRegistry,
    ontvanger: str,
    *,
    berichtenbox: bool = False,
    **fields: object,
) -> JsonObject:
    """Create a bericht as bericht_body describes it, of a new berichttype.

    berichtenbox: the berichttype is for MijnOverheid's Berichtenbox.
    """
    berichttype = berichten.post(
        "berichttypen",
        {
            "verantwoordelijkeOrganisatie": "urn:ptest:org",
            "mijnOverheidBerichtenbox": berichtenbox,
            "mijnOverheidBerichtenboxType": BERICHTENBOX_TYPE,
            "bijlageTypen": [],
        },
    )
    berichttype_url = str(berichttype["url"])
    registry.add(f"openvtb berichttype {berichttype_url}", lambda: berichten.delete(berichttype_url))
    bericht = berichten.post("berichten", bericht_body(registry, berichttype_url, ontvanger, **fields))
    bericht_uuid = str(bericht["uuid"])
    registry.add(f"openvtb bericht {bericht_uuid}", lambda: _delete_bericht(env, bericht_uuid))
    return bericht


# A verzoektype version's aanvraagGegevens schema: one required integer.
AANVRAAG_SCHEMA: JsonObject = {
    "type": "object",
    "properties": {"diameter": {"type": "integer"}},
    "required": ["diameter"],
}


def make_verzoektype(verzoeken: ApiClient, registry: ResourceRegistry, schema: JsonObject | None = None) -> JsonObject:
    """Create a verzoektype, naam run-tagged, with a published version of schema when given."""
    verzoektype = verzoeken.post("verzoektypen", {"naam": registry.tagged("verzoektype")})
    url = str(verzoektype["url"])
    registry.add(f"openvtb verzoektype {url}", lambda: verzoeken.delete(url))
    if schema is not None:
        verzoeken.post(f"{url}/versies", {"aanvraagGegevensSchema": schema, "status": "published"})
    return verzoektype


def make_verzoek(
    verzoeken: ApiClient, registry: ResourceRegistry, verzoektype: str, aanvraag: JsonObject
) -> JsonObject:
    """Create a verzoek of verzoektype (url) with aanvraagGegevens."""
    verzoek = verzoeken.post("verzoeken", {"verzoekType": verzoektype, "aanvraagGegevens": aanvraag})
    url = str(verzoek["url"])
    registry.add(f"openvtb verzoek {url}", lambda: verzoeken.delete(url))
    return verzoek


# Open VTB's Celery worker, which sends its CloudEvents to Open Notificaties, and its beat, which publishes due
# berichten (podiumd chart from helm-charts #746).
OPENVTB_WORKER = "openvtb-worker"
OPENVTB_BEAT = "openvtb-beat"
# The type prefix of Open VTB's bericht CloudEvents and the beat task that publishes due berichten.
BERICHT_EVENTS = "nl.overheid.berichten."
BERICHT_PUBLISHED = f"{BERICHT_EVENTS}bericht-gepubliceerd"
PUBLISH_TASK = "openvtb.components.berichten.tasks.send_berichten_events"
# The type prefix of Open VTB's taak CloudEvents and the beat task that sends herinnerd and verlopen of open taken.
TAAK_EVENTS = "nl.overheid.taken."
TAAK_EVENTS_TASK = "openvtb.components.taken.tasks.send_taak_events"
# Open VTB's own pages: the admin of every API's models, each API's index page and the Berichten API's schema.
ADMIN_MODELS = (
    "berichten/bericht",
    "berichten/berichttype",
    "taken/externetaak",
    "verzoeken/verzoek",
    "verzoeken/verzoektype",
    "verzoeken/bijlagetype",
)
PAGES = (
    "/admin/",
    *(f"/admin/{model}/{page}" for model in ADMIN_MODELS for page in ("", "add/")),
    "/berichten/",
    "/verzoeken/",
    "/taken/",
    "/berichten/api/v1/openapi.yaml",
)


# The first podiumd chart that runs Open VTB's worker and beat (helm-charts #746).
CELERY_CHART = (4, 11, 0)


def expect_celery(env: Environment) -> None:
    """Skip below CELERY_CHART; fail where a chart from it runs Open VTB without its worker or beat."""
    if is_chart_older_than(env, CELERY_CHART):
        pytest.skip("podiumd chart before 4.11.0: Open VTB has no worker or beat (helm-charts #746)")
    failure = missing_celery(env)
    if failure:
        pytest.fail(failure)


def missing_celery(env: Environment) -> str | None:
    """Return the failure message when Open VTB runs without its worker or beat, else None."""
    missing = [name for name in (OPENVTB_WORKER, OPENVTB_BEAT) if name not in env.workload_names]
    if not missing:
        return None
    return f"no {' and '.join(missing)}: Open VTB sends no CloudEvents (podiumd chart without helm-charts #746)"


# Held by every Django shell in Open VTB, across test workers: each shell takes about as much memory as a uWSGI
# worker (180 MB), and parallel ones OOM-kill Open VTB's pod at its 768Mi limit (minikube and kees00, 2026-11-19).
SHELL_LOCK = Path(tempfile.gettempdir()) / "podiumd-tests-openvtb-shell.lock"


def _shell(env: Environment, code: str) -> str:
    """Run code in a Django shell of Open VTB, one at a time across test workers; its stdout."""
    with file_lock(SHELL_LOCK):
        return env.kube.exec_django_shell(env.deployment_for("openvtb"), code)


def _snippet(env: Environment, name: str, params: dict[str, object]) -> object:
    """Run snippets/<name>.py in Open VTB, one shell at a time across test workers; its result."""
    with file_lock(SHELL_LOCK):
        return run_snippet(env.kube, env.deployment_for("openvtb"), name, params)


def notifications_api_root(env: Environment) -> str:
    """Return the API root of the Open Notificaties service Open VTB publishes its events to; empty when none."""
    code = (
        "from notifications_api_common.models import NotificationsConfig\n"
        "service = NotificationsConfig.get_solo().notifications_api_service\n"
        f"print({DJANGO_VALUE_MARKER!r} + (service.api_root if service else ''))"
    )
    return django_values(_shell(env, code))[0]


def page_statuses(env: Environment) -> dict[str, int]:
    """Return the HTTP status of each of Open VTB's PAGES for a temporary superuser."""
    statuses = _snippet(env, "openvtb_pages", {"paths": list(PAGES)})
    return cast("dict[str, int]", statuses)


def enabled_schedules(env: Environment, task: str) -> list[str]:
    """Return the crontabs of Open VTB's enabled periodic tasks that run task (PUBLISH_TASK)."""
    code = (
        "from django_celery_beat.models import PeriodicTask\n"
        f"for task in PeriodicTask.objects.filter(task={task!r}, enabled=True):\n"
        f"    print({DJANGO_VALUE_MARKER!r} + str(task.crontab))\n"
        f"print({DJANGO_VALUE_MARKER!r} + 'end')"
    )
    values = django_values(_shell(env, code))
    return values[:-1]


def publish_bericht(env: Environment, bericht: str) -> None:
    """Publish a bericht (uuid) now: its CloudEvent bericht-gepubliceerd as Open VTB's beat task sends it.

    Only this bericht, unlike the task send_berichten_events, which publishes every due bericht of the environment.
    """
    code = (
        "from openvtb.components.berichten.models import Bericht\n"
        "from openvtb.components.berichten.tasks import mark_as_published, send_bericht\n"
        f"pk = Bericht.objects.get(uuid={bericht!r}).pk\n"
        "send_bericht.delay(pk)\n"
        "mark_as_published.delay([pk])"
    )
    _shell(env, code)


def due_berichten(env: Environment, berichten: list[str]) -> list[str]:
    """Return those of berichten (uuids) that PUBLISH_TASK would publish now, without publishing any."""
    code = (
        "from unittest import mock\n"
        "from openvtb.components.berichten import tasks\n"
        "from openvtb.components.berichten.models import Bericht\n"
        "with mock.patch.object(tasks, 'chord') as chord:\n"
        "    tasks.send_berichten_events()\n"
        "ids = [signature.args[0] for signature in chord.call_args.args[0]] if chord.called else []\n"
        f"for uuid in Bericht.objects.filter(id__in=ids, uuid__in={berichten!r}).values_list('uuid', flat=True):\n"
        f"    print({DJANGO_VALUE_MARKER!r} + str(uuid))\n"
        f"print({DJANGO_VALUE_MARKER!r} + 'end')"
    )
    return django_values(_shell(env, code))[:-1]


def expire_taak(env: Environment, taak: str) -> None:
    """Expire an open taak (uuid) past its handelingstermijn now, as Open VTB's beat task send_taak_events does.

    Only this taak; the shell fails when the taak is not open, not due or already expired.
    """
    code = (
        "from datetime import date\n"
        "from celery import chord\n"
        "from openvtb.components.taken.constants import StatusTaak\n"
        "from openvtb.components.taken.models import ExterneTaak\n"
        "from openvtb.components.taken.tasks import mark_expired_sent, send_taak_expired\n"
        f"pk = ExterneTaak.objects.get(uuid={taak!r}, status=StatusTaak.OPEN,"
        " einddatum_handelings_termijn__lte=date.today(), is_handelings_termijn_verzonden=False).pk\n"
        "chord([send_taak_expired.s(pk)])(mark_expired_sent.s())"
    )
    _shell(env, code)


def _delete_bericht(env: Environment, bericht: str) -> None:
    """Delete a bericht (uuid), which frees its berichttype, in Open VTB's Django shell: the API answers 405."""
    code = f"from openvtb.components.berichten.models import Bericht\nBericht.objects.filter(uuid={bericht!r}).delete()"
    _shell(env, code)
