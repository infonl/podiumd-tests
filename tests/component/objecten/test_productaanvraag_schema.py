"""The Productaanvraag-Dimpact objecttype holds Dimpact's published schema and the podiumd chart's."""

from __future__ import annotations

from typing import TYPE_CHECKING
from typing import cast

import pytest

from podiumd_tests.bootstrap.names import PRODUCTAANVRAAG_OBJECTTYPE
from podiumd_tests.django_snippets import run_snippet
from podiumd_tests.json_data import differences
from podiumd_tests.json_data import section
from podiumd_tests.seed.objecten import CHART_SCHEMAS
from podiumd_tests.seed.objecten import chart_objecttype_schema
from podiumd_tests.seed.objecten import dimpact_productaanvraag_schema
from podiumd_tests.seed.objecten import named_objecttypes
from podiumd_tests.seed.objecten import newest_version

if TYPE_CHECKING:
    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject

pytestmark = [pytest.mark.component, pytest.mark.requires("objecttypen")]


@pytest.mark.source(
    "external Dimpact/objecttypes Productaanvraag/productaanvraag-dimpact.json",
    "Dimpact's canonical Productaanvraag-Dimpact schema for the Objecttypen API in PodiumD.",
)
@pytest.mark.scenario("""
    Given Dimpact's published Productaanvraag-Dimpact schema
    When the newest version of the Productaanvraag-Dimpact objecttype is read in Objecttypen
    Then its JSON schema equals Dimpact's, apart from anyOf for a betrokkene (podiumd-chart-42)
""")
def test_productaanvraag_schema_is_dimpacts(objecttypen: ApiClient) -> None:
    """The newest Productaanvraag-Dimpact version's jsonSchema equals Dimpact's published schema."""
    found = named_objecttypes(objecttypen, PRODUCTAANVRAAG_OBJECTTYPE)
    assert len(found) == 1, f"Objecttypen API lists {len(found)} objecttypes named {PRODUCTAANVRAAG_OBJECTTYPE}"
    deployed = _betrokkene_one_of(section(newest_version(objecttypen, found[0]), "jsonSchema"))
    canonical = dimpact_productaanvraag_schema()
    drift = {"missing or changed": differences(canonical, deployed), "added": differences(deployed, canonical)}
    assert deployed == canonical, f"{PRODUCTAANVRAAG_OBJECTTYPE} schema differs from Dimpact's: {drift}"


def _betrokkene_one_of(schema: JsonObject) -> JsonObject:
    """Return the schema with $defs.betrokkene's anyOf read as oneOf, the one deviation PodiumD makes on purpose.

    podiumd-chart-42 (helm-charts #729): anyOf accepts a company with kvkNummer and vestigingsNummer; Dimpact's
    canonical schema should follow.
    """
    defs = section(schema, "$defs")
    betrokkene = section(defs, "betrokkene")
    if "oneOf" in betrokkene or "anyOf" not in betrokkene:
        return schema
    one_of = {("oneOf" if key == "anyOf" else key): value for key, value in betrokkene.items()}
    return {**schema, "$defs": {**defs, "betrokkene": one_of}}


@pytest.mark.requires("cluster")
@pytest.mark.source(
    "podiumd-tests",
    "An upgraded estate keeps its published Productaanvraag-Dimpact version unless it opts in (podiumd-chart-42).",
)
@pytest.mark.scenario("""
    Given the Productaanvraag-Dimpact schema the podiumd chart ships
    When the newest version of the Productaanvraag-Dimpact objecttype is read in Objecttypen
    Then that version is published with the chart's schema
""")
@pytest.mark.check_env(
    "platform",
    f"add {PRODUCTAANVRAAG_OBJECTTYPE} to objecten.create_required_objecttypen_job.updateExistingVersions"
    " (upgrade guide 4.10.3-to-4.11.0, step C2)",
)
def test_productaanvraag_schema_is_the_charts(podiumd_env: Environment) -> None:
    """The newest Productaanvraag-Dimpact version is published with the schema the podiumd chart ships."""
    schema = chart_objecttype_schema(podiumd_env, PRODUCTAANVRAAG_OBJECTTYPE)
    if schema is None:
        pytest.skip(f"the podiumd chart ships no {PRODUCTAANVRAAG_OBJECTTYPE} schema (ConfigMap {CHART_SCHEMAS})")
    params: dict[str, object] = {"action": "status", "name": PRODUCTAANVRAAG_OBJECTTYPE, "schema": schema}
    found = run_snippet(podiumd_env.kube, podiumd_env.deployment_for("objecttypen"), "objecttypen_published", params)
    status = cast("dict[str, object]", found)
    assert status["uuid"], f"Objecttypen has no objecttype {PRODUCTAANVRAAG_OBJECTTYPE}"
    assert status["present"], (
        f"{PRODUCTAANVRAAG_OBJECTTYPE} (objecttype {status['uuid']}): its newest version in Objecttypen differs from"
        " the podiumd chart's schema or is not published"
    )
