"""Open Inwoner's admin for functional management: its menu, CMS versions, configuration checks and zaaktype search.

The Keycloak test admin opens the admin pages, made superuser for the test.
"""

from __future__ import annotations

import re
import secrets

from html import unescape
from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import cast

import pytest

from podiumd_tests.auth.django_admin import submit_form
from podiumd_tests.auth.keycloak_admin import user_email
from podiumd_tests.bootstrap.steps import ADMIN
from podiumd_tests.bootstrap.steps import BEDRIJF
from podiumd_tests.bootstrap.steps import INWONER
from podiumd_tests.django_snippets import run_snippet
from podiumd_tests.json_data import section
from podiumd_tests.openinwoner import ADMIN_GROUP
from podiumd_tests.openinwoner import MIJN_ZAKEN_WIRING
from podiumd_tests.openinwoner import OI_TESTSCRIPT
from podiumd_tests.openinwoner import add_page
from podiumd_tests.openinwoner import configure_zaaktype
from podiumd_tests.openinwoner import count_accounts
from podiumd_tests.openinwoner import kvk_api_root
from podiumd_tests.openinwoner import make_account
from podiumd_tests.openinwoner import portal_zaak
from podiumd_tests.openinwoner import superuser_session
from podiumd_tests.responses import expect_status
from podiumd_tests.seed.catalogi import ZaaktypeTypes
from podiumd_tests.seed.catalogi import make_published_zaaktype

if TYPE_CHECKING:
    from collections.abc import Callable

    from playwright.sync_api import Page

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.openzaak import ZaaktypeParts
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [pytest.mark.component, pytest.mark.requires("openinwoner")]
SUPERUSER = pytest.mark.xdist_group(ADMIN_GROUP)

# The admin menu's top-level groups, in order (Open Inwoner 2.5.0, gh-2894).
MENU_GROUPS = ["Gebruikers & Authenticatie", "Modules", "Koppelingen", "Beheer", "Logging", "Overige"]
# A top-level group of the admin menu (django-admin-index); its subgroups follow up to the next group.
MENU_GROUP = re.compile(r'<div class="djai-dropdown-menu__item[^"]*" tabindex="0">\s*<span>([^<]+)</span>')
SUBGROUP = "djai-dropdown-menu__drop-item--has-submenu"
CONFIG_CHECKS = {"fetch_brp", "fetch_cases", "fetch_company", "fetch_userfeed"}


def menu_groups(html: str) -> dict[str, bool]:
    """The admin menu's top-level groups in order, each with whether it has subgroups."""
    found = list(MENU_GROUP.finditer(html))
    ends = [match.start() for match in found[1:]] + [len(html)]
    return {
        unescape(match[1]).strip(): SUBGROUP in html[match.end() : end] for match, end in zip(found, ends, strict=True)
    }


def page_versions(env: Environment, slug: str, action: str) -> JsonObject:
    """Run snippet oi_cms_versions for the CMS page with the slug."""
    params: dict[str, object] = {"slug": slug, "action": action}
    return cast("JsonObject", run_snippet(env.kube, env.deployment_for("openinwoner"), "oi_cms_versions", params))


@pytest.mark.ui
@SUPERUSER
@pytest.mark.source(OI_TESTSCRIPT, "D1 Open de beheeromgeving en loop de menustructuur door.")
@pytest.mark.scenario("""
    Given the test admin logs in to the Open Inwoner admin as superuser
    When the admin opens the admin's menu
    Then its groups are Gebruikers & Authenticatie, Modules, Koppelingen, Beheer, Logging and Overige
    And Gebruikers & Authenticatie, Modules and Beheer have subgroups
""")
def test_admin_menu_has_the_groups(
    page: Page, podiumd_env: Environment, registry: ResourceRegistry, need_bootstrap: Callable[..., None]
) -> None:
    """The admin menu has the six groups of Open Inwoner 2.5.0, three of them with subgroups."""
    need_bootstrap(ADMIN.name)
    http = superuser_session(page, podiumd_env, registry)
    index = expect_status(http.get(f"{podiumd_env.profile.urls['openinwoner']}/admin/"), HTTPStatus.OK)
    groups = menu_groups(index.text)
    assert list(groups) == MENU_GROUPS
    with_subgroups = {name for name, has_subgroups in groups.items() if has_subgroups}
    assert with_subgroups >= {"Gebruikers & Authenticatie", "Modules", "Beheer"}


@pytest.mark.ui
@SUPERUSER
@pytest.mark.source(OI_TESTSCRIPT, "F8 Verwijder een niet-gepubliceerde versie van een CMS-pagina.")
@pytest.mark.scenario("""
    Given a published CMS page with an unpublished draft
    When the admin discards the draft in the Open Inwoner admin
    Then the draft is gone
    And the published version stays
""")
def test_unpublished_page_version_can_be_discarded(
    page: Page, podiumd_env: Environment, registry: ResourceRegistry, need_bootstrap: Callable[..., None]
) -> None:
    """Discarding the draft of a published page removes the draft and keeps the published version."""
    need_bootstrap(ADMIN.name, "openinwoner-cms-pages")
    http = superuser_session(page, podiumd_env, registry)
    slug = registry.tagged("versie")
    add_page(podiumd_env, registry, {"slug": slug, "title": slug, "template": "cms/fullwidth.html"})
    made = page_versions(podiumd_env, slug, "draft")
    draft = str(made["draft"])
    assert section(made, "versions").get(draft) == "draft"
    portal = podiumd_env.profile.urls["openinwoner"]
    discard = f"{portal}/admin/djangocms_versioning/pagecontentversion/{draft}/discard/"
    confirm = expect_status(http.get(discard), HTTPStatus.OK)
    expect_status(submit_form(http, portal, confirm, {"discard": "1"}), HTTPStatus.OK)
    assert list(section(page_versions(podiumd_env, slug, "read"), "versions").values()) == ["published"]


@pytest.mark.requires("openzaak")
@pytest.mark.source(
    OI_TESTSCRIPT,
    "F11 Draai de configuratiechecks voor BRP, de userfeed en het ophalen van een bedrijf op KvK-nu",
)
@pytest.mark.source(OI_TESTSCRIPT, "B10 Start de omgeving en open de configuratiechecks.")
@pytest.mark.scenario("""
    Given an inwoner with a zaak and an account in Open Inwoner, and a company in the KvK
    When the configuration checks for BRP, the userfeed, the KvK and the zaken run for them
    Then each check is there, including the one for zaken
    And each passes
""")
def test_configuration_checks_pass(
    podiumd_env: Environment,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    parts: ZaaktypeParts,
    need_bootstrap: Callable[..., None],
) -> None:
    """Open Inwoner's configuration checks fetch_brp, fetch_cases, fetch_company and fetch_userfeed pass.

    They run as the admin runs them: the admin shows them only with ENABLE_INTERACTIVE_CHECKS, off in podiumd.
    """
    need_bootstrap(*MIJN_ZAKEN_WIRING, "openinwoner-zaaktype-config")
    if not kvk_api_root(podiumd_env):
        pytest.skip("Open Inwoner has no KvK API (KvKConfig.api_root): set openinwoner.kvk.apiRoot (podiumd 4.10.0+)")
    bsn = INWONER.attributes["bsn"][0]
    if not count_accounts(podiumd_env, bsn=bsn):
        make_account(podiumd_env, registry, bsn, user_email(INWONER.username))
    portal_zaak(openzaak, registry, parts)
    params: dict[str, object] = {"bsn": bsn, "kvk_number": BEDRIJF.attributes["kvk"][0]}
    found = cast(
        "JsonObject",
        run_snippet(podiumd_env.kube, podiumd_env.deployment_for("openinwoner"), "oi_config_checks", params),
    )
    assert set(found) >= CONFIG_CHECKS
    failed = {
        check: section(found, check)["message"] for check in CONFIG_CHECKS if not section(found, check)["success"]
    }
    assert not failed


@pytest.mark.ui
@SUPERUSER
@pytest.mark.requires("openzaak")
@pytest.mark.source(OI_TESTSCRIPT, "F13 Zoek in de lijst met zaaktypeconfiguraties op de naam van een statustype.")
@pytest.mark.scenario("""
    Given a zaaktype with a statustype of a unique name, configured in Open Inwoner with its statustypen
    When the admin searches the zaaktype configurations on that statustype's name
    Then the zaaktype's configuration is among the results
""")
def test_zaaktype_configurations_are_found_by_a_statustype(  # fixtures
    page: Page,
    podiumd_env: Environment,
    openzaak: ApiClient,
    registry: ResourceRegistry,
    selectielijst_zaaktype: JsonObject,
    parts: ZaaktypeParts,
    need_bootstrap: Callable[..., None],
) -> None:
    """The admin's zaaktype configuration search finds a zaaktype by one of its statustypen."""
    need_bootstrap(ADMIN.name, "openinwoner-zgw-group")
    statustype = f"Zoekstatus {secrets.token_hex(4)}"
    types = ZaaktypeTypes(statustypen=(statustype, "Afgehandeld"), informatieobjecttypen=(parts.informatieobjecttype,))
    zaaktype = make_published_zaaktype(podiumd_env, openzaak, registry, selectielijst_zaaktype, types)
    identificatie = str(zaaktype["identificatie"])
    # notify configures each statustype; off, so the portal sends no mail.
    configure_zaaktype(podiumd_env, registry, identificatie, notify=False)
    http = superuser_session(page, podiumd_env, registry)
    url = f"{podiumd_env.profile.urls['openinwoner']}/admin/openzaak/zaaktypeconfig/"
    results = expect_status(http.get(url, params={"q": statustype}), HTTPStatus.OK).text
    assert identificatie in results
