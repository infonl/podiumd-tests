"""Open Inwoner's portal pages and admin settings that bootstrap sets."""

from __future__ import annotations

from typing import TYPE_CHECKING
from typing import cast

from podiumd_tests.bootstrap import names
from podiumd_tests.bootstrap.snippet_step import SnippetStep
from podiumd_tests.django_snippets import run_snippet
from podiumd_tests.kube import KubeError

if TYPE_CHECKING:
    from podiumd_tests.environment import Environment

SITE_CONFIGURATION = "open_inwoner.configurations.models.SiteConfiguration"
OPENZAAK_CONFIG = "open_inwoner.openzaak.models.OpenZaakConfig"
HAALCENTRAAL_CONFIG = "open_inwoner.haalcentraal.models.HaalCentraalConfig"
KVK_CONFIG = "open_inwoner.kvk.models.KvKConfig"
OPENKLANT2_CONFIG = "open_inwoner.openklant.models.OpenKlant2Config"
# The "Mijn vragen" page of Open Inwoner's setup_configuration (reverse_id mijn-vragen).
MIJN_VRAGEN = {
    "slug": "contactmomenten",
    "title": "Mijn Contactmomenten",
    "template": "cms/fullwidth.html",
    "redirect": "cases:contactmoment_list",
    "reverse_id": "mijn-vragen",
}
# Open Inwoner's portal pages; the contact form is a plugin on a page with its template. No inbox page, as on
# Dimpact's acceptance.
OI_PAGES = [
    {"slug": "welkom", "title": "Welkom bij PodiumD", "template": "cms/fullwidth.html", "home": True},
    {
        "slug": "mijn-zaken",
        "title": "Mijn zaken",
        "template": "cms/fullwidth.html",
        "apphook": "CasesApphook",
        "namespace": "cases",
    },
    MIJN_VRAGEN,
    {
        "slug": "mijn-profiel",
        "title": "Mijn profiel",
        "template": "cms/fullwidth.html",
        "apphook": "ProfileApphook",
        "namespace": "profile",
    },
    {
        "slug": "onderwerpen",
        "title": "Onderwerpen",
        "template": "cms/fullwidth.html",
        # Search results link to product pages through this namespace; without it every search with hits fails.
        "apphook": "ProductsApphook",
        "namespace": "products",
    },
    {
        "slug": "samenwerken",
        "title": "Samenwerken",
        "template": "cms/fullwidth.html",
        "apphook": "CollaborateApphook",
        "namespace": "collaborate",
    },
    {
        "slug": "contactformulier",
        "title": "Contactformulier",
        "template": "cms/contactform/form_outer.html",
        # The apphook's view puts the form in the context; without it the plugin renders empty fields.
        "apphook": "OpenklantApphook",
        "namespace": "openklant",
        "plugin": {"slot": "contact_form", "type": "ContactFormPlugin"},
    },
]
# Wiring W5: Open Inwoner's portal pages (TA seed-oi-cms-pages.sh).
OI_CMS_PAGES = SnippetStep(
    "openinwoner-cms-pages",
    ("openinwoner",),
    "oi_cms_pages",
    "ptest_bootstrap_openinwoner_cms_pages_record",
    {
        "pages": OI_PAGES,
        "author": f"{names.PREFIX}-cms@example.invalid",
        "contact_email": "noreply@example.invalid",
    },
    record=True,
    wiring=True,
    # Open Inwoner's Celery workers load the pages' apphook URLs (cases, ...) only at start; without a restart
    # their mails fail with NoReverseMatch "'cases' is not a registered namespace".
    restart=("openinwoner-worker", "openinwoner-low-latency-worker"),
)
# Mijn zaken as on the environments ontw-dim2 and test-dimp: no status filter, no zaken without status, zaken and
# documents up to openbaar; registration of new accounts; the site name (the logo link's accessible name); the BRP
# through the environment's service. E-mail verification on (integration team, 2026-12-16; Open Inwoner's default is
# off): an address is used only once its owner confirmed it.
PORTAL_SETTINGS = {
    OPENZAAK_CONFIG: {
        "zaken_filter_enabled": False,
        "show_cases_without_status": False,
        "zaak_max_confidentiality": "openbaar",
        "document_max_confidentiality": "openbaar",
    },
    SITE_CONFIGURATION: {
        "login_allow_registration": True,
        "name": "Dimpact - OIP/PORTAAL",
        "email_verification_required": True,
    },
    HAALCENTRAAL_CONFIG: {"service": {"service": names.BRP_SERVICE}},
}
# The security header tests fetch a file of Open Inwoner's /media/ (pentest: its files got no security headers).
OI_MEDIA_FILE_NAME = f"{names.PREFIX}-media.txt"
OI_MEDIA_FILE = SnippetStep(
    "openinwoner-media-file",
    ("openinwoner",),
    "oi_media_file",
    None,
    {"name": OI_MEDIA_FILE_NAME, "content": "podiumd-tests"},
)


def oi_media_url(env: Environment) -> str | None:
    """Return the path of OI_MEDIA_FILE's file; None without it or without the cluster."""
    params: dict[str, object] = {"action": "status", "name": OI_MEDIA_FILE_NAME}
    try:
        found = run_snippet(env.kube, env.deployment_for("openinwoner"), "oi_media_file", params)
    except KubeError:
        return None
    url = cast("dict[str, object]", found).get("url") if isinstance(found, dict) else None
    return url if isinstance(url, str) else None


OI_SETTINGS = SnippetStep(
    "openinwoner-settings",
    ("openinwoner",),
    "solo_config",
    "ptest_bootstrap_openinwoner_settings_record",
    {"configs": PORTAL_SETTINGS},
    record=True,
    wiring=True,
)


def _virus_scan(clamav: str) -> dict[str, object]:
    """SiteConfiguration's ClamAV fields for "host:port"; none without it."""
    if not clamav:
        return {}
    host, port = clamav.rsplit(":", 1)
    return {"enable_virus_scan": True, "clamav_host": host, "clamav_port": int(port)}


# Open Inwoner scans uploads with the environment's ClamAV (profile setting clamav), for TA 123.
OI_VIRUS_SCAN = SnippetStep(
    "openinwoner-virus-scan",
    ("openinwoner",),
    "solo_config",
    "ptest_bootstrap_openinwoner_virus_scan_record",
    {},
    record=True,
    wiring=True,
    context_params=lambda ctx: {
        "configs": {SITE_CONFIGURATION: _virus_scan(ctx.env.profile.settings.get("clamav", ""))}
    },
)
