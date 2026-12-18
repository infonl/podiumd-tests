"""The Productaanvraag-Dimpact objecttype holds Dimpact's published schema and the podiumd chart's."""

from __future__ import annotations

from typing import TYPE_CHECKING
from typing import cast

import pytest

from podiumd_tests.bootstrap.names import PRODUCTAANVRAAG_OBJECTTYPE
from podiumd_tests.defects import expect_environment_issue
from podiumd_tests.defects import symptom
from podiumd_tests.django_snippets import run_snippet
from podiumd_tests.json_data import differences
from podiumd_tests.json_data import section
from podiumd_tests.seed.objecten import CHART_SCHEMAS
from podiumd_tests.seed.objecten import chart_objecttype_schemas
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
    "An upgraded estate keeps the published versions of the required objecttypen unless it opts in (podiumd-chart-42).",
)
@pytest.mark.scenario("""
    Given the schemas of the objecttypen the podiumd chart requires
    When the newest version of each of those objecttypen is read in Objecttypen
    Then each is published with the chart's schema
""")
@pytest.mark.check_env(
    "platform",
    "publish the chart's schema as a new version of each objecttype named; from podiumd 4.11.0 the chart does it"
    " with objecten.create_required_objecttypen_job.updateExistingVersions (upgrade guide 4.10.3-to-4.11.0, step C2)",
)
def test_required_objecttypen_have_the_charts_schema(request: pytest.FixtureRequest, podiumd_env: Environment) -> None:
    """The newest version of every objecttype the podiumd chart requires is published with the chart's schema."""
    schemas = chart_objecttype_schemas(podiumd_env)
    if not schemas:
        pytest.skip(f"the podiumd chart ships no objecttype schemas (ConfigMap {CHART_SCHEMAS})")
    deployment = podiumd_env.deployment_for("objecttypen")
    missing, different = [], []
    for name, schema in sorted(schemas.items()):
        params: dict[str, object] = {"action": "status", "name": name, "schema": schema}
        status = cast("dict[str, object]", run_snippet(podiumd_env.kube, deployment, "objecttypen_published", params))
        if not status["uuid"]:
            missing.append(name)
        elif not status["present"]:
            different.append(f"{name} ({status['uuid']})")
    assert missing == [], f"objecttypen missing in Objecttypen: {missing}"
    if different:
        expect_environment_issue(
            request, podiumd_env, "externalspodiumd-11", "the environment's own objecttype versions"
        )
    with symptom():
        assert different == [], (
            f"newest version differs from the podiumd chart's schema or is not published: {different}"
        )
