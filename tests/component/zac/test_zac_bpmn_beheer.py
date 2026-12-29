"""ZAC's beheer of BPMN procesdefinities and their form.io forms, on a throwaway copy of podiumd-tests' process, and
the choice of procesmodel for a zaaktype."""

from __future__ import annotations

import json
import re
import uuid

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from podiumd_tests.bootstrap.bpmn import DEFINITIONS
from podiumd_tests.bootstrap.bpmn import PROCESS_KEY
from podiumd_tests.bootstrap.bpmn import deploy_process
from podiumd_tests.bootstrap.bpmn import deployed_files
from podiumd_tests.bootstrap.bpmn import process_files
from podiumd_tests.json_data import entries
from podiumd_tests.json_data import section
from podiumd_tests.responses import describe
from podiumd_tests.responses import expect_status
from podiumd_tests.seed.zac_zaaktype import make_zac_zaaktype
from podiumd_tests.seed.zac_zaaktype import zac_as_admin
from podiumd_tests.workloads import skip_older_than
from podiumd_tests.zac import INRICHTING_MANUAL
from podiumd_tests.zac import clean_up_zaak
from podiumd_tests.zac import create_zaak
from podiumd_tests.zac import put_zaakafhandelparameters
from podiumd_tests.zac import read_zaakafhandelparameters
from podiumd_tests.zac import save_zaakafhandelparameters

if TYPE_CHECKING:
    from collections.abc import Callable

    import requests

    from podiumd_tests.clients.api import ApiClient
    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.registry import ResourceRegistry
    from podiumd_tests.seed.zac_zaaktype import ZaakCatalogus

pytestmark = [
    pytest.mark.component,
    pytest.mark.requires("zac", "openzaak", "pabc", "keycloak"),
    pytest.mark.source(
        "podiumd-tests",
        "ZAC team's regression scenarios before PodiumD 4.10 (docs/research/zac-scenario-gaps.md, bpmn): beheer of"
        " BPMN procesdefinities and form.io forms.",
    ),
]

# A form the process names in no user task.
UNUSED_FORM = "ptestUnusedForm"


def _definition(zac: requests.Session, zac_url: str, key: str) -> JsonObject | None:
    """ZAC's beheer view of the process's latest version, with its details; None when ZAC has none."""
    listed = entries(expect_status(zac.get(zac_url + DEFINITIONS, params={"details": "true"}), HTTPStatus.OK).json())
    return next((definition for definition in listed if definition.get("key") == key), None)


def _forms(definition: JsonObject, field: str) -> dict[str, object]:
    """The forms in the details' field (forms, orphanedForms) by name, each with whether it is uploaded."""
    return {
        str(form.get("formKey")): form.get("uploaded") for form in entries(section(definition, "details").get(field))
    }


@pytest.fixture(name="throwaway_process")
def fixture_throwaway_process(
    zac: requests.Session, urls: dict[str, str], registry: ResourceRegistry
) -> tuple[str, dict[str, str]]:
    """A key no process has, and podiumd-tests' process and forms under that key; cleanup deletes the process."""
    key = f"ptestBeheer{uuid.uuid4().hex[:8]}"
    files = process_files()
    model = files.pop(f"{PROCESS_KEY}.bpmn").replace(PROCESS_KEY, key)
    registry.add(f"BPMN process {key}", lambda: zac.delete(f"{urls['zac']}{DEFINITIONS}/{key}"))
    return key, {f"{key}.bpmn": model, **files}


@pytest.mark.scenario("""
    Given a BPMN procesdefinitie that no zaaktype uses
    When the beheerder uploads it without its forms
    Then ZAC lists it as version 1, not in use, with each form it needs not uploaded
    When the beheerder uploads its forms and a form it does not use
    Then ZAC lists each needed form as uploaded and the other as unused
    And the download is a ZIP named after its key and version, with the process, its forms and the unused form apart
    When the beheerder uploads the same procesdefinitie again
    Then ZAC still lists it as version 1
    When the beheerder uploads a changed procesdefinitie
    Then ZAC lists it as version 2
    When the beheerder deletes the unused form and the procesdefinitie
    Then ZAC lists the procesdefinitie no more
""")
def test_procesdefinitie_beheer_from_upload_to_delete(
    zac: requests.Session, urls: dict[str, str], throwaway_process: tuple[str, dict[str, str]]
) -> None:
    """Upload, versions, required and orphaned forms, ZIP download and delete of a process not in use."""
    zac_url = urls["zac"]
    key, files = throwaway_process
    model = {name: content for name, content in files.items() if name.endswith(".bpmn")}
    forms = {name: content for name, content in files.items() if name.endswith(".json")}
    deploy_process(zac, zac_url, key, model)
    first = _definition(zac, zac_url, key)
    assert first is not None
    assert (first.get("version"), section(first, "details").get("inUse")) == (1, False)
    names = {name.removesuffix(".json") for name in forms}
    assert _forms(first, "forms") == dict.fromkeys(names, False)

    unused = json.dumps({**json.loads(next(iter(forms.values()))), "name": UNUSED_FORM})
    deploy_process(zac, zac_url, key, {**forms, f"{UNUSED_FORM}.json": unused})
    uploaded = _definition(zac, zac_url, key)
    assert uploaded is not None
    assert (_forms(uploaded, "forms"), _forms(uploaded, "orphanedForms")) == (
        dict.fromkeys(names, True),
        {UNUSED_FORM: True},
    )
    download = zac.get(f"{zac_url}{DEFINITIONS}/{key}/download")
    assert f'filename="{key}-v1.zip"' in str(expect_status(download, HTTPStatus.OK).headers.get("Content-Disposition"))
    assert deployed_files(zac, zac_url, key) == {**model, **forms, f"unused-forms/{UNUSED_FORM}.json": unused}

    deploy_process(zac, zac_url, key, model)
    assert (_definition(zac, zac_url, key) or {}).get("version") == 1
    changed = {
        name: content.replace('name="podiumd-tests BPMN process"', 'name="podiumd-tests v2"')
        for name, content in model.items()
    }
    deploy_process(zac, zac_url, key, changed)
    assert (_definition(zac, zac_url, key) or {}).get("version") == 2

    deleted_form = zac.delete(f"{zac_url}{DEFINITIONS}/{key}/forms/{UNUSED_FORM}")
    expect_status(deleted_form, HTTPStatus.NO_CONTENT)
    expect_status(zac.delete(f"{zac_url}{DEFINITIONS}/{key}"), HTTPStatus.NO_CONTENT)
    assert _definition(zac, zac_url, key) is None


# ZAC 5.13 (PZ-13470) refuses a procesdefinitie without a process name or id, or with two processes.
CHECKS_PROCESS = (5, 13)
# ZAC 5.14 (PZ-13637) refuses a procesdefinitie with a part outside its allowed list, naming the element.
CHECKS_PARTS = (5, 14)
# An element ZAC 5.14 does not allow, by fault; the first id in it is the element ZAC names.
NOT_ALLOWED = {
    "script-task": '<scriptTask id="ptestScript" scriptFormat="groovy"><script>1</script></scriptTask>',
    "shell-task": '<serviceTask id="ptestShell" flowable:type="shell"/>',
    "http-task": '<serviceTask id="ptestHttp" flowable:type="http"/>',
    "delegate-expression": '<serviceTask id="ptestDelegate" flowable:delegateExpression="${ptestBean}"/>',
    "get-class": '<userTask id="ptestGetClass" flowable:assignee="${zaakGroep.getClass().getName()}"/>',
    "class-property": '<userTask id="ptestClass" flowable:assignee="${zaakGroep.class.name}"/>',
}


@pytest.mark.source(
    "PZW Sprint 84 PZ-13470",
    "Uploading a procesdefinitie without name, without id, or with more than one process fails with a message.",
)
@pytest.mark.source(
    "upstream infonl/dimpact-zaakafhandelcomponent docs/manuals/bpmn-guide",
    "ZAC 5.14 allowed elements and expressions: the upload of another part fails, naming the element and the reason.",
)
@pytest.mark.parametrize("fault", ["no-name", "no-id", "two-processes", *NOT_ALLOWED])
@pytest.mark.scenario("""
    Given a BPMN procesdefinitie with one fault: no process name, no process id, or two processes
    And from ZAC 5.14 also a script task, a shell or http task, a delegate expression or a class in an expression
    When the beheerder uploads it
    Then ZAC refuses it with a message, which names the element it does not allow
    And ZAC does not list it
""")
def test_procesdefinitie_without_name_or_id_or_with_two_processes_is_refused(
    zac: requests.Session,
    urls: dict[str, str],
    podiumd_env: Environment,
    throwaway_process: tuple[str, dict[str, str]],
    fault: str,
) -> None:
    """ZAC answers 400 to a .bpmn without process name or id, with two processes or a part it does not allow."""
    zac_url = urls["zac"]
    key, files = throwaway_process
    name, model = next((name, content) for name, content in files.items() if name.endswith(".bpmn"))
    if fault in NOT_ALLOWED:
        skip_older_than(podiumd_env, "zac", CHECKS_PARTS, "no check of the procesdefinitie's elements")
        broken = model.replace("</process>", f"{NOT_ALLOWED[fault]}</process>", 1)
    else:
        skip_older_than(podiumd_env, "zac", CHECKS_PROCESS, "no check of the process's name, id and count")
        broken = {
            "no-name": model.replace(' name="podiumd-tests BPMN process"', ""),
            "no-id": re.sub(r'<process id="[^"]+" ', "<process ", model, count=1),
            "two-processes": model.replace(
                "</definitions>", f'<process id="{key}Second" isExecutable="false"/></definitions>'
            ),
        }[fault]
    assert broken != model
    response = zac.post(zac_url + DEFINITIONS, json={"filename": name, "content": broken})
    assert response.status_code == HTTPStatus.BAD_REQUEST, describe(response)
    assert response.text, "ZAC gave no message"
    if fault in NOT_ALLOWED:
        element = re.search(r'id="([^"]+)"', NOT_ALLOWED[fault])
        assert element is not None
        refusal = response.json()
        assert refusal.get("message") == "msg.error.bpmn.processdefinition.not-allowed", describe(response)
        assert f"{element[1]!r}:" in str(refusal.get("exception")), describe(response)
    assert _definition(zac, zac_url, key) is None


@pytest.mark.scenario("""
    Given the BPMN procesdefinitie of a zaaktype
    When the beheerder deletes it, or one of its forms
    Then ZAC refuses both: the procesdefinitie is in use
    And ZAC still lists it as in use
""")
def test_procesdefinitie_in_use_is_not_deleted(
    zac: requests.Session, urls: dict[str, str], need_bootstrap: Callable[..., None]
) -> None:
    """ZAC answers 400 to deleting a process a zaaktype-bpmn-configuration links, or a form its user tasks name."""
    need_bootstrap("zac-bpmn-process")
    zac_url = urls["zac"]
    form = next(name.removesuffix(".json") for name in sorted(process_files()) if name.endswith(".json"))
    expect_status(zac.delete(f"{zac_url}{DEFINITIONS}/{PROCESS_KEY}/forms/{form}"), HTTPStatus.BAD_REQUEST)
    expect_status(zac.delete(f"{zac_url}{DEFINITIONS}/{PROCESS_KEY}"), HTTPStatus.BAD_REQUEST)
    in_use = _definition(zac, zac_url, PROCESS_KEY)
    assert in_use is not None
    assert section(in_use, "details").get("inUse") is True


# The ZAC release that lets the beheerder change the procesmodel until the first zaak.
PROCESMODEL_FIXED_BY_FIRST_ZAAK = (5, 13, 0)


@pytest.mark.source(
    INRICHTING_MANUAL,
    "Procesmodel: another CMMN model or BPMN process until the first zaak of the zaaktype version, fixed after it.",
)
@pytest.mark.source(
    "PZW Sprint 84 PZ-13372",
    "ZAC 5.13: switch between CMMN and BPMN until the first zaak of the zaaktype version; then the procesmodel stays.",
)
@pytest.mark.requires("cluster")
@pytest.mark.scenario("""
    Given a zaaktype configured in ZAC with its CMMN model and no zaak yet
    When the beheerder chooses the BPMN process and then the CMMN model again
    Then ZAC saves both
    When a behandelaar starts a zaak of it
    And the beheerder chooses the BPMN process
    Then ZAC refuses it: the procesmodel is fixed
""")
def test_procesmodel_is_fixed_by_the_first_zaak(
    podiumd_env: Environment,
    urls: dict[str, str],
    openzaak: ApiClient,
    test_zaaktype: JsonObject,
    zaak_catalogus: ZaakCatalogus,
    registry: ResourceRegistry,
    need_bootstrap: Callable[..., None],
) -> None:
    """PUT zaakafhandelparameters with another processDefinition answers 400 msg.error.process.definition.cannot.change
    once the zaaktype version has a zaak."""
    skip_older_than(podiumd_env, "zac", PROCESMODEL_FIXED_BY_FIRST_ZAAK, "the procesmodel is fixed from the first save")
    need_bootstrap("zac-bpmn-process")
    cmmn = make_zac_zaaktype(podiumd_env, openzaak, registry, test_zaaktype, catalogus=zaak_catalogus.url)
    # A session from after the grant of the zaaktype.
    zac, zac_url = zac_as_admin(podiumd_env), urls["zac"]
    bpmn = {"processDefinition": {"processEngine": "BPMN", "key": PROCESS_KEY}}
    saved = save_zaakafhandelparameters(zac, zac_url, {**cmmn, **bpmn})
    assert section(saved, "processDefinition").get("processEngine") == "BPMN"
    cmmn = save_zaakafhandelparameters(zac, zac_url, {**saved, "processDefinition": cmmn["processDefinition"]})
    assert cmmn.get("isProcessDefinitionChangeable") is True

    zaak = create_zaak(zac, zac_url, cmmn, omschrijving=registry.tagged("procesmodel"))
    clean_up_zaak(zac, zac_url, openzaak, registry, zaak, with_documents=False)
    fixed = read_zaakafhandelparameters(zac, zac_url, str(section(cmmn, "zaaktype")["uuid"]))
    response = put_zaakafhandelparameters(zac, zac_url, {**fixed, **bpmn})
    assert (response.status_code, response.json().get("message")) == (
        HTTPStatus.BAD_REQUEST,
        "msg.error.process.definition.cannot.change",
    ), describe(response)
    assert fixed.get("isProcessDefinitionChangeable") is False
