"""Environment tests: they need a live environment; run them with `podiumd-tests run`."""

from __future__ import annotations

from typing import TYPE_CHECKING
from typing import cast

import pytest

from podiumd_tests.bootstrap.oi_notifications import oi_notifications_missing
from podiumd_tests.bootstrap.omc import notify_mock_missing
from podiumd_tests.browser import context_args
from podiumd_tests.browser import guard_navigation
from podiumd_tests.browser import launch_args
from podiumd_tests.mailpit import forget_mails
from podiumd_tests.mailpit import own_address
from podiumd_tests.mailpit import quoted
from podiumd_tests.omc import InwonerZaak
from podiumd_tests.omc import make_inwoner_zaak
from podiumd_tests.omc import portal_outcome
from podiumd_tests.openinwoner import configure_zaaktype
from podiumd_tests.openinwoner import make_account
from podiumd_tests.pdf import verapdf_unavailable
from podiumd_tests.seed.catalogi import ZaaktypeTypes
from podiumd_tests.seed.catalogi import make_published_zaaktype
from podiumd_tests.seed.openzaak import make_status
from podiumd_tests.seed.openzaak import zaaktype_parts
from podiumd_tests.zac import afzenders

if TYPE_CHECKING:
    from collections.abc import Callable

    import requests

    from playwright.sync_api import Page

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.openzaak import ZaaktypeParts
    from podiumd_tests.seed.registry import ResourceRegistry

pytest_plugins = ["podiumd_tests.pytest_plugin", "podiumd_tests.ita", "podiumd_tests.provoked"]


# pytest-playwright's own fixtures, extended here: a conftest overrides a plugin's fixture.
@pytest.fixture(scope="session")
def browser_type_launch_args(
    browser_type_launch_args: dict[str, object], podiumd_env: Environment
) -> dict[str, object]:
    """Chromium reaches the profile hosts as the HTTP sessions do."""
    args = [*cast("list[str]", browser_type_launch_args.get("args") or []), *launch_args(podiumd_env)]
    return {**browser_type_launch_args, "args": args}


@pytest.fixture(scope="session")
def browser_context_args(browser_context_args: dict[str, object], podiumd_env: Environment) -> dict[str, object]:
    """Every page starts with the profile's TLS settings, in Dutch."""
    return {**browser_context_args, **context_args(podiumd_env), "locale": "nl-NL"}


@pytest.fixture
def page(page: Page) -> Page:
    """pytest-playwright's page; a host network change does not abort its goto or reload."""
    return guard_navigation(page)


@pytest.fixture(name="zac_mail")
def fixture_zac_mail(
    zac: requests.Session, urls: dict[str, str], registry: ResourceRegistry
) -> Callable[..., JsonObject]:
    """Return a mail from the zaak to a run-tagged address, from ZAC's first afzender; fields override."""

    def build(zaak: JsonObject, **fields: object) -> JsonObject:
        return {
            "verzender": afzenders(zac, urls["zac"], zaak)[0]["mail"],
            "ontvanger": own_address(registry),
            "onderwerp": "Zaak {ZAAK_NUMMER}",
            "body": "<p>Over zaak {ZAAK_NUMMER}: {ZAAK_OMSCHRIJVING}</p>",
            "createDocumentFromMail": False,
            "vertrouwelijkheidaanduiding": "OPENBAAR",
            **fields,
        }

    return build


@pytest.fixture(scope="session", name="verapdf")
def fixture_verapdf() -> None:
    """Skips unless veraPDF runs here: its CLI on PATH or Docker."""
    reason = verapdf_unavailable()
    if reason:
        pytest.skip(reason)


# A status between the first and the eindstatus; informeren on each.
TYPES = ("Ontvangen", "In behandeling", "Afgehandeld")


@pytest.fixture(name="inwoner_zaak")
def fixture_inwoner_zaak(  # fixtures
    podiumd_env: Environment,
    need_bootstrap: Callable[..., None],
    openzaak: ApiClient,
    openklant: ApiClient,
    registry: ResourceRegistry,
    selectielijst_zaaktype: JsonObject,
    parts: ZaaktypeParts,
) -> Callable[..., InwonerZaak]:
    """make(portal, ...): a zaak of a new zaaktype for which the portal's notifications are on or off.

    informeren: the statustypen inform the initiator; action_required: each status asks the initiator to act;
    voorkeur: the initiator's account wants zaak notifications.
    """
    need_bootstrap("openinwoner-zgw-group", "omc-abonnement", "infra-mock-server")
    reason = oi_notifications_missing(podiumd_env) or notify_mock_missing(podiumd_env)
    if reason:
        pytest.skip(reason)

    def make(
        *, portal: bool, informeren: bool = True, action_required: bool = False, voorkeur: bool = True
    ) -> InwonerZaak:
        types = ZaaktypeTypes(
            statustypen=TYPES, informeren=informeren, informatieobjecttypen=(parts.informatieobjecttype,)
        )
        zaaktype = make_published_zaaktype(podiumd_env, openzaak, registry, selectielijst_zaaktype, types)
        statustype = {"action_required": action_required}
        configure_zaaktype(podiumd_env, registry, str(zaaktype["identificatie"]), notify=portal, statustype=statustype)
        own = zaaktype_parts(openzaak, zaaktype)
        adres = own_address(registry)
        forget_mails(podiumd_env, registry, f"to:{quoted(adres)}")
        zaak, bsn = make_inwoner_zaak(openzaak, openklant, registry, own, adres)
        make_account(podiumd_env, registry, bsn, adres, notifications=voorkeur)
        first = make_status(openzaak, zaak, str(own.statustypen[0]["url"]))
        # Open Inwoner skips the initial status only while it is the zaak's sole status; handled later, it would
        # report the next status, and the next status's own notification becomes a duplicate.
        portal_outcome(podiumd_env, str(first["url"]))
        return InwonerZaak(own, zaak, adres)

    return make
