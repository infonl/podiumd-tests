"""Marker source(origin, reason): where a test comes from and why it exists, in the words of that source."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pytest

# @pytest.mark.source(origin, reason)
SOURCE_ARGS = 2

# First word of an origin: the source repository (MIGRATION.md), a component's own one, another project's suite,
# a draaiboek case, or this suite.
ORIGINS = {
    "TA": "icatt-menselijk-digitaal/podiumd-testautomation",
    "MK": "infonl/podiumd-minikube/tests",
    "PI": "icatt-menselijk-digitaal/podiumd-infra/tests",
    "EX": "scctwente/ExternalsPodiumD/smoke-tests",
    "ZAC": "infonl/dimpact-zaakafhandelcomponent/src/e2e",
    # Another component's own repository, named after the word: "upstream <owner>/<repo> <path>".
    "upstream": "a component's own repository (docs/research/upstream-tests.md)",
    # Another project's test suite: "external <owner>/<repo> <case>".
    "external": "a test suite of another project (docs/research/external-test-sources-plan.md)",
    "draaiboek": "TA test-catalog/cases.yaml",
    # A ZAC sprint's acceptance scenarios: "PZW Sprint <n> <Jira key>".
    "PZW": "Dimpact Confluence space PZW (PodiumD Zaak-ZAC wiki), Sprint <n> - Test Scenarios and Results",
    # A test procedure on a page of PodiumD Cloud Platform: "PCP <page title>, <section>".
    "PCP": "Dimpact Confluence space PCP (PodiumD Cloud Platform)",
    # An activation or test page of PodiumD Contact: "PC <page title>".
    "PC": "Dimpact Confluence space PC (PodiumD Contact)",
    # An analysis or design page of PodiumD Ontwikkeling Overkoepelend: "POO <page title>, <row or section>".
    "POO": "Dimpact Confluence space POO (PodiumD Ontwikkeling Overkoepelend)",
    # A configuration page of the Dimpact Kenniscentrum: "DS <page title>".
    "DS": "Dimpact Confluence space DS (Dimpact Kenniscentrum)",
    # The test goals of a Dimpact Jira story (dimpact.atlassian.net): "Jira <key>".
    "Jira": "Dimpact Jira, a story's test goals",
    # A requirement of the PodiumD hosting standards: "hosting <COMP id>".
    "hosting": "Dimpact-Samenwerking/podiumd-hosting-standards hosting-contract-2025Q4.pdf",
    # Dimpact's manual regression sheet of a release: "Dimpact regressietestscript PodiumD <version> (<tab>)".
    "Dimpact": "Regressietestscript_tbv_vrijgave_PodiumD_<version>.xlsx (docs/research/regressietestscript-4.10.md)",
    # A page of the Platform voor Dienstverlening's Notion: "PvD <page title> <url>".
    "PvD": "Notion of the Platform voor Dienstverlening (platformvoordienstverlening.notion.site)",
    # A CVE issue of the container scanner: "image-scanner #<issue>".
    "image-scanner": "Dimpact-Samenwerking/image-scanner issues",
    "podiumd-tests": "made in this suite",
}


def regressietestscript(tab: str, kind: str = "Functionele tests") -> str:
    """Return the origin of a scenario of the tab "<kind> <tab>" of the PodiumD 4.10 regression sheet.

    A tab without kind, such as "Continuïteit - Connectiviteit", takes kind "".
    """
    return f"Dimpact regressietestscript PodiumD 4.10 ({f'{kind} ' if kind else ''}{tab})"


# Origin of the regression sheet's tab Continuïteit - Connectiviteit.
CONTINUITEIT = regressietestscript("Continuïteit - Connectiviteit", "")
# Origin of the WMEBV werkgroep's chain test plan of formal berichten; a reason names its cases (T01, ...).
CENTRAAL_VERZENDEN = (
    "PvD Testplan Centraal Verzenden https://platformvoordienstverlening.notion.site/26178b5f40748074e9bc4e1121fb77fe8"
)

# Origin of the PvD pattern of berichten: notification, klantcontact and the Berichtenbox's limits and fallback.
BERICHTEN = (
    "PvD Concept - Berichten [voor publicatie]"
    " https://platformvoordienstverlening.notion.site/20178b5f4db48036a429ea5ef8d39583"
)

# Origin of the PvD werkgroep's refinement of the externe taak: its status model, taak soorten and events.
EXTERNE_TAAK = (
    "PvD Werkgroep: refinement externe Taak"
    " https://platformvoordienstverlening.notion.site/1a178b5f40108010b86bfa36059eaf67"
)

# Origin of the PvD story of substatussen in the Zaken API.
SUBSTATUS = "PvD Zaak & Substatus https://platformvoordienstverlening.notion.site/1a178b5f4db48068803ad9ff5e10420d"


# Origin of the PvD item on the gegevenslaag: Open Zaak's handelingen and its notifications as CloudEvents.
GEGEVENSLAAG = (
    "PvD Integrale doorontwikkeling Gegevenslaag"
    " https://platformvoordienstverlening.notion.site/32078b5f4db4806589a1fe3703e48dc8"
)

# Origin of the PvD proposal of how a company is registered and logs in, also without vestigingsnummer.
REGISTRATIE_BEDRIJVEN = (
    "PvD Github voorstel: RFC Registratie bedrijven"
    " https://platformvoordienstverlening.notion.site/1a078b5f4db4808aa7bbfb367e554000"
)


def sources(item: pytest.Item) -> list[str]:
    """Return the test's sources as "origin: reason", nearest marker first."""
    return [f"{marker.args[0]}: {marker.args[1]}" for marker in item.iter_markers("source")]


def source_problems(item: pytest.Item) -> list[str]:
    """Why the test's source markers are missing or malformed; empty when they are fine."""
    markers = list(item.iter_markers("source"))
    if not markers:
        return [f"{item.nodeid}: no @pytest.mark.source(origin, reason)"]
    problems: list[str] = []
    for marker in markers:
        args = marker.args
        texts = all(isinstance(arg, str) and arg.strip() for arg in args)
        if len(args) != SOURCE_ARGS or not texts:
            problems.append(f"{item.nodeid}: source needs two texts, origin and reason: {args!r}")
        elif str(args[0]).split()[0] not in ORIGINS:
            problems.append(f"{item.nodeid}: source origin {args[0]!r} starts with none of {', '.join(ORIGINS)}")
    return problems
