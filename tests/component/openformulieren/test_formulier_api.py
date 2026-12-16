"""Open Formulieren's public form API for the suite's test form (bootstrap openformulieren-form).

Ported from TA regression 75, 79 and 178, and the cosign part of 153. The submission itself and its
zaak are the integration tests test_formulier_zaak and test_formulier_digid.
"""

from __future__ import annotations

import re

from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import cast

import pytest

from podiumd_tests.basisregistraties import BAG_DAM_ADRES
from podiumd_tests.bootstrap.names import TEST_FORM
from podiumd_tests.bootstrap.steps import OF_BAG
from podiumd_tests.defects import expect_environment_issue
from podiumd_tests.defects import symptom
from podiumd_tests.django_snippets import run_snippet
from podiumd_tests.json_data import entries
from podiumd_tests.openformulieren import forget_submission
from podiumd_tests.openformulieren import is_virus_scan_enabled
from podiumd_tests.openformulieren import make_form
from podiumd_tests.openformulieren import need_opt_in
from podiumd_tests.openformulieren import new_submission
from podiumd_tests.openformulieren import save_step
from podiumd_tests.openformulieren import start_submission
from podiumd_tests.openformulieren import submission_summary
from podiumd_tests.openformulieren import upload_file
from podiumd_tests.responses import describe
from podiumd_tests.responses import expect_status
from podiumd_tests.security import MARKUP

if TYPE_CHECKING:
    from collections.abc import Callable

    import requests

    from podiumd_tests.environment import Environment
    from podiumd_tests.json_data import JsonObject
    from podiumd_tests.seed.registry import ResourceRegistry

pytestmark = [pytest.mark.component, pytest.mark.requires("openformulieren")]
# The EICAR anti-virus test file: every virus scanner reports it, it is no malware.
EICAR = rb"X5O!P%@AP[4\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
# Answers that keep a submission or file from another session.
REFUSED_TO_OTHERS = frozenset((HTTPStatus.FORBIDDEN, HTTPStatus.NOT_FOUND))
# A public address PDOK knows.
PDOK_ADDRESS = "Keizersgracht 117 Amsterdam"
# A text field with a maximum length and an e-mail field, as a form designer configures them.
MAX_LENGTH = 100
TEXT = {
    "type": "textfield",
    "key": "tekst",
    "label": "Tekst",
    "showInSummary": True,
    "validate": {"maxLength": MAX_LENGTH},
}
EMAIL = {"type": "email", "key": "email", "label": "E-mail", "showInSummary": True}
VALID = {"tekst": "ptest", "email": "ptest@example.invalid"}


@pytest.fixture(name="form")
def fixture_form(http: requests.Session, urls: dict[str, str], need_bootstrap: Callable[..., None]) -> JsonObject:
    """The test form as the form's JavaScript SDK reads it, anonymously."""
    need_bootstrap("openformulieren-form")
    return expect_status(http.get(f"{urls['openformulieren']}/api/v2/forms/{TEST_FORM}"), HTTPStatus.OK).json()


# Registration fields that point at the Objecttypen API's content.
OBJECTTYPE_FIELDS = {"objecttype", "objecttype_version"}


@pytest.mark.core
@pytest.mark.source(
    "TA regression/75-of-zaaktype-matching.spec.ts",
    "Checks that the form configuration stays intact between deploys: the form is active and its step has the expected field.",
)
@pytest.mark.scenario("""
    Given the test form in Open Formulieren
    When a visitor opens the form and starts filling it in
    Then the form is active, not in maintenance and accepts submissions
    And it has one step with the klacht field
""")
def test_test_form_takes_submissions(
    http: requests.Session,
    urls: dict[str, str],
    form: JsonObject,
    podiumd_env: Environment,
    registry: ResourceRegistry,
) -> None:
    """The form is active, out of maintenance and has its one step with the klacht field (TA reg-75)."""
    assert (form["active"], form["maintenanceMode"], form["submissionAllowed"]) == (True, False, "yes")
    assert len(entries(form["steps"])) == 1
    # Open Formulieren 4.0.8 and later serve a step's configuration only within a submission.
    submission, _ = start_submission(http, urls["openformulieren"], TEST_FORM)
    forget_submission(podiumd_env, registry, str(submission["id"]))
    step = expect_status(http.get(str(entries(submission["steps"])[0]["url"])), HTTPStatus.OK).json()
    keys = [c.get("key") for c in entries(step["configuration"]["components"])]
    assert "klacht_omschrijving" in keys


@pytest.mark.source(
    "TA regression/75-of-zaaktype-matching.spec.ts",
    "Checks that the form's login configuration is consistent: public, or authenticated with login options.",
)
@pytest.mark.scenario("""
    Given the test form in Open Formulieren
    When a visitor opens the form
    Then a form that requires a login offers a login option
    And the test form offers a DigiD login
""")
def test_login_options_fit_login_required(form: JsonObject) -> None:
    """A form that requires a login offers one; the test form offers DigiD without requiring it (TA reg-75)."""
    options = [str(o.get("identifier")) for o in entries(form["loginOptions"])]
    assert not form["loginRequired"] or options
    assert "digid_oidc" in options


@pytest.mark.source(
    "TA regression/79-of-form-cosign-config.spec.ts",
    "Checks that Open Formulieren serves the form's cosign, confirmation mail and required-field feature flags.",
)
@pytest.mark.source(
    "TA regression/153-of-features-direct.spec.ts",
    "Checks that the form exposes its cosignLoginOptions, so the co-signer feature is present.",
)
@pytest.mark.scenario("""
    Given the test form in Open Formulieren
    When a visitor opens the form
    Then the form gives its cosign, confirmation mail, required field and pausing settings
    And the resume link of a paused form has a lifetime longer than zero
""")
def test_form_publishes_its_settings(form: JsonObject) -> None:
    """The SDK gets the settings it renders with: cosign, confirmation mail, asterisks, pausing (TA reg-79, reg-153)."""
    assert isinstance(form["cosignLoginOptions"], list)
    for flag in ("sendConfirmationEmail", "requiredFieldsWithAsterisk", "suspensionAllowed"):
        assert isinstance(form[flag], bool), flag
    assert isinstance(form["resumeLinkLifetime"], int)
    assert form["resumeLinkLifetime"] > 0


@pytest.mark.requires("cluster")
@pytest.mark.parametrize(
    ("name", "message"),
    [
        pytest.param("document.pdf", r"geen \.pdf|not a \.pdf|geen geldig|not a valid", id="text-named-pdf"),
        pytest.param(
            "zonderextensie", r"bestandstype kon niet bepaald|extensie|could not.*determine", id="no-extension"
        ),
    ],
)
@pytest.mark.tc("INT-017")
@pytest.mark.source(
    "TA regression/178-blacklist-upload.spec.ts",
    "An uploaded file with a blacklisted or invalid format is refused with a message.",
)
@pytest.mark.scenario("""
    Given a visitor filling in a form in Open Formulieren
    When the visitor uploads a file whose content does not match its name, or without extension
    Then Open Formulieren refuses the file with a reason
""")
def test_upload_of_a_false_file_is_refused(
    http: requests.Session,
    urls: dict[str, str],
    podiumd_env: Environment,
    registry: ResourceRegistry,
    need_bootstrap: Callable[..., None],
    name: str,
    message: str,
) -> None:
    """A file whose content does not match its name, or that has no extension, is refused with a reason (TA reg-178)."""
    need_bootstrap("openformulieren-form")
    submission, headers = start_submission(http, urls["openformulieren"], TEST_FORM)
    forget_submission(podiumd_env, registry, str(submission["id"]))
    upload = {"file": (name, b"plain text, no PDF", "application/pdf")}
    response = http.post(f"{urls['openformulieren']}/api/v2/formio/fileupload", files=upload, headers=headers)
    expect_status(response, HTTPStatus.BAD_REQUEST)
    assert re.search(message, response.text, re.IGNORECASE), response.text[:300]


@pytest.mark.requires("cluster")
@pytest.mark.source(
    "MK test_productaanvraag_flow.py",
    "Validates the form's Objects API registration backend against the live Catalogi and Objecttypen APIs.",
)
@pytest.mark.source(
    "podiumd-tests",
    "An Objects API group no form uses yet can still hold a Service with a wrong token; every group must read with its own Services.",
)
@pytest.mark.scenario("""
    Given the Objects API groups in Open Formulieren
    When each group reads objects and objecttypes with its own connections
    Then every group reads them without an error
    And every active form that registers in the Objects API finds its objecttype and types in the live APIs
""")
def test_objects_api_groups_and_registrations_work(podiumd_env: Environment, request: pytest.FixtureRequest) -> None:
    """Every Objects API group reads with its own Services; every active form's Objects API registration validates."""
    found = cast(
        "dict[str, list[dict[str, object]]]",
        run_snippet(podiumd_env.kube, podiumd_env.deployment_for("openformulieren"), "openformulieren_objects_api", {}),
    )
    assert found["groups"], "no Objects API group in Open Formulieren"
    invalid = [b for b in found["backends"] if b["errors"]]
    # A form that names an objecttype or version the environment's Objecttypen API lacks: the environment's content.
    unknown_types = [b for b in invalid if set(cast("dict[str, object]", b["errors"])) <= OBJECTTYPE_FIELDS]
    failing = [
        *(f"group {g['group']}: {g['errors']}" for g in found["groups"] if g["errors"]),
        *(f"form {b['form']}/{b['backend']}: {b['errors']}" for b in invalid if b not in unknown_types),
    ]
    assert failing == []
    if unknown_types:
        expect_environment_issue(
            request, podiumd_env, "open-formulieren-11", "forms of the environment name an objecttype it does not have"
        )
    with symptom():
        assert unknown_types == [], "; ".join(f"form {b['form']}/{b['backend']}: {b['errors']}" for b in unknown_types)


@pytest.mark.source("podiumd-tests", "Hardening baseline of a portal citizens log in to with DigiD.")
@pytest.mark.scenario("""
    Given a visitor who started the test form and uploaded a file for it
    When another visitor's session or a client without a session asks for that submission or that file
    Then Open Formulieren gives neither of them
""")
def test_submission_and_its_files_stay_with_its_session(
    podiumd_env: Environment, urls: dict[str, str], registry: ResourceRegistry, need_bootstrap: Callable[..., None]
) -> None:
    """Another session and an anonymous client get 403 or 404 for a submission and its uploaded file."""
    need_bootstrap("openformulieren-form")
    base = urls["openformulieren"]
    owner = podiumd_env.session()
    submission, headers = start_submission(owner, base, TEST_FORM)
    forget_submission(podiumd_env, registry, str(submission["id"]))
    upload = expect_status(upload_file(owner, base, submission, headers, "ptest.txt", b"ptest"), HTTPStatus.OK)
    other = podiumd_env.session()
    start_submission(other, base, TEST_FORM)
    for url in (str(submission["url"]), str(upload.json()["url"])):
        for stranger in (other, podiumd_env.session()):
            response = stranger.get(url)
            assert response.status_code in REFUSED_TO_OTHERS, describe(response)


@pytest.mark.requires("cluster")
@pytest.mark.source("podiumd-tests", "Hardening baseline of a portal citizens log in to with DigiD.")
@pytest.mark.scenario("""
    Given Open Formulieren scans uploads for viruses
    When a visitor uploads the EICAR anti-virus test file for the test form
    Then Open Formulieren refuses the file and names the virus
""")
def test_upload_with_a_virus_is_refused(
    http: requests.Session,
    podiumd_env: Environment,
    urls: dict[str, str],
    registry: ResourceRegistry,
    need_bootstrap: Callable[..., None],
) -> None:
    """With ClamAV on, the EICAR test file is refused with 400 and a virus message."""
    if not is_virus_scan_enabled(podiumd_env):
        pytest.skip("Open Formulieren scans no uploads: enable_virus_scan is off in its configuration")
    need_bootstrap("openformulieren-form")
    submission, headers = start_submission(http, urls["openformulieren"], TEST_FORM)
    forget_submission(podiumd_env, registry, str(submission["id"]))
    response = upload_file(
        http, urls["openformulieren"], submission, headers, "ptest.com", EICAR, "application/x-msdownload"
    )
    expect_status(response, HTTPStatus.BAD_REQUEST)
    assert "virus" in response.text.lower(), response.text[:300]


@pytest.mark.tc("INT-003")
@pytest.mark.source("draaiboek INT-003", "Integratieteam link check of PDOK.")
@pytest.mark.scenario("""
    Given a visitor filling in a form in Open Formulieren
    When the visitor searches for a known address
    Then the PDOK Locatieserver finds the address with its postcode
""")
def test_address_search_reaches_pdok(
    http: requests.Session,
    urls: dict[str, str],
    podiumd_env: Environment,
    registry: ResourceRegistry,
    need_bootstrap: Callable[..., None],
) -> None:
    """A form's address search finds a known address in the PDOK Locatieserver (Open Formulieren's Kadaster plugin).

    Open Formulieren answers it only within an active submission.
    """
    need_bootstrap("openformulieren-form")
    submission, headers = start_submission(http, urls["openformulieren"], TEST_FORM)
    forget_submission(podiumd_env, registry, str(submission["id"]))
    found = http.get(
        f"{urls['openformulieren']}/api/v2/geo/address-search", params={"q": PDOK_ADDRESS}, headers=headers
    )
    labels = [str(a.get("label")) for a in entries(expect_status(found, HTTPStatus.OK).json())]
    assert any("1015CJ Amsterdam" in label for label in labels), labels


@pytest.mark.requires("cluster")
@pytest.mark.source(
    "external Dimpact-Samenwerking/testscripts testopzet release 1.2",
    "Open Formulieren completes an address from the BAG.",
)
@pytest.mark.scenario("""
    Given a visitor filling in a form in Open Formulieren
    When the visitor enters postcode 1012JS and huisnummer 1
    Then the form fills in street Dam and woonplaats Amsterdam from the BAG
""")
def test_postcode_and_huisnummer_complete_the_address_from_the_bag(
    http: requests.Session,
    urls: dict[str, str],
    podiumd_env: Environment,
    registry: ResourceRegistry,
    need_bootstrap: Callable[..., None],
) -> None:
    """Open Formulieren's address-autocomplete finds the street and woonplaats of a postcode and huisnummer in the BAG."""
    need_opt_in(podiumd_env, need_bootstrap, OF_BAG, "openformulieren-form")
    submission, headers = start_submission(http, urls["openformulieren"], TEST_FORM)
    forget_submission(podiumd_env, registry, str(submission["id"]))
    autocomplete = f"{urls['openformulieren']}/api/v2/geo/address-autocomplete"
    adres = expect_status(http.get(autocomplete, params=BAG_DAM_ADRES, headers=headers), HTTPStatus.OK).json()
    assert (adres.get("streetName"), adres.get("city")) == ("Dam", "Amsterdam"), adres


def _invalid_params(response: requests.Response) -> list[str]:
    """Return the names of the fields a 400 of Open Formulieren names as invalid."""
    return [
        str(param["name"]) for param in entries(expect_status(response, HTTPStatus.BAD_REQUEST).json()["invalidParams"])
    ]


@pytest.mark.requires("cluster")
@pytest.mark.source("podiumd-tests", "Hardening baseline of a portal citizens log in to with DigiD.")
@pytest.mark.scenario("""
    Given a form with a text field of at most 100 characters and an e-mail field
    When a visitor saves the step through the API with markup and an SQL fragment in the text field
    Then Open Formulieren keeps the text as it was typed, and the overview gives it back unchanged
    When the visitor saves 10000 characters in the text field, or a malformed e-mail address
    Then Open Formulieren refuses the step and names that field
""")
def test_step_data_is_checked_and_kept_as_typed(
    http: requests.Session, podiumd_env: Environment, urls: dict[str, str], registry: ResourceRegistry
) -> None:
    """Markup is stored as text; a too-long text and a malformed e-mail address are refused with 400 per field."""
    slug = registry.tagged("invoer")
    make_form(podiumd_env, registry, slug, [TEXT, EMAIL], {})
    submission, headers = start_submission(http, urls["openformulieren"], slug)
    expect_status(save_step(http, submission, headers, {**VALID, "tekst": MARKUP}), HTTPStatus.CREATED, HTTPStatus.OK)
    assert ("Tekst", MARKUP) in submission_summary(http, submission, headers)
    too_long = save_step(http, submission, headers, {**VALID, "tekst": "x" * 10_000})
    assert _invalid_params(too_long) == ["data.tekst"]
    malformed = save_step(http, submission, headers, {**VALID, "email": "geen-e-mailadres"})
    assert _invalid_params(malformed) == ["data.email"]


@pytest.mark.requires("cluster")
@pytest.mark.source("podiumd-tests", "Hardening baseline of a portal citizens log in to with DigiD.")
@pytest.mark.scenario("""
    Given a form that is switched off, and a form in maintenance
    When a visitor opens either form or starts a submission of it through the API
    Then the switched-off form does not exist for the visitor
    And the form in maintenance refuses the submission
""")
def test_inactive_or_maintenance_form_takes_no_submission(
    http: requests.Session, podiumd_env: Environment, urls: dict[str, str], registry: ResourceRegistry
) -> None:
    """An inactive form answers 404 on its page and API; a form in maintenance refuses a new submission with 400."""
    base = urls["openformulieren"]
    inactive, maintenance = registry.tagged("inactief"), registry.tagged("onderhoud")
    make_form(podiumd_env, registry, inactive, [TEXT], {}, active=False)
    make_form(podiumd_env, registry, maintenance, [TEXT], {}, maintenance_mode=True)
    for url in (f"{base}/api/v2/forms/{inactive}", f"{base}/{inactive}/"):
        expect_status(http.get(url), HTTPStatus.NOT_FOUND)
    response, _ = new_submission(http, base, maintenance)
    expect_status(response, HTTPStatus.BAD_REQUEST)
