"""The chains across components that tests follow, marked flow(name) on their module; docs/flows.md shows each."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Flow:
    """A chain across components."""

    title: str
    # Each hop passes the chain's data from one node to the next, a key of LABELS.
    hops: tuple[tuple[str, str], ...]
    # The test ("<path from the repository root>::<function>") whose scenario gives the flow's steps.
    steps: str
    # Steps of the chain that no test checks.
    missing: tuple[str, ...] = ()


# Diagram labels of the components in the flows.
COMPONENT_LABELS = {
    "zac": "ZAC",
    "openzaak": "Open Zaak",
    "keycloak": "Keycloak",
    "kiss": "KISS",
    "ita": "ITA",
    "openarchiefbeheer": "Open Archiefbeheer",
    "openinwoner": "Open Inwoner",
    "openformulieren": "Open Formulieren",
    "openklant": "Open Klant",
    "objecten": "Objecten",
    "opennotificaties": "Open Notificaties",
    "omc": "OMC",
    "referentielijsten": "Referentielijsten",
    "openvtb": "Open VTB",
    "mailpit": "Mailpit",
}
# Nodes without a key in COMPONENTS.
ACTORS = {
    "inwoner": "Inwoner or company",
    "medewerker": "Medewerker",
    "django-admins": "Django admins",
    "abonnee": "Subscriber (mock server)",
    "notify": "Notify (mock server)",
    "betaalprovider": "Payment provider (mock server)",
    "brp": "BRP",
    "kvk": "KvK",
    "website": "Website",
    "elasticsearch": "Elasticsearch",
}
LABELS = {**COMPONENT_LABELS, **ACTORS}

FLOWS = {
    "inwoner-login": Flow(
        "Inwoner or company logs in with DigiD or eHerkenning",
        (
            ("inwoner", "keycloak"),
            ("keycloak", "openinwoner"),
            ("keycloak", "openformulieren"),
            ("openformulieren", "openzaak"),
        ),
        "tests/integration/test_formulier_login.py::test_digid_submission_has_the_inwoner_as_initiator",
    ),
    "medewerker-sso": Flow(
        "Medewerker single sign-on through Keycloak",
        (("medewerker", "keycloak"), ("keycloak", "zac"), ("keycloak", "django-admins")),
        "tests/integration/test_sso.py::test_one_login_opens_every_admin",
    ),
    "formulier-zaak": Flow(
        "A form submission becomes a zaak in Open Zaak",
        (
            ("inwoner", "openformulieren"),
            ("referentielijsten", "openformulieren"),
            ("openformulieren", "mailpit"),
            ("openformulieren", "openzaak"),
        ),
        "tests/integration/test_formulier_zaak.py::test_submission_creates_a_zaak_with_the_form_pdf",
    ),
    "formulier-betaling": Flow(
        "A form with a payment",
        (
            ("inwoner", "openformulieren"),
            ("openformulieren", "betaalprovider"),
            ("betaalprovider", "openformulieren"),
            ("openformulieren", "openzaak"),
        ),
        "tests/integration/test_formulier_betaling.py::test_paid_form_registers_a_zaak",
    ),
    "formulier-mail": Flow(
        "Open Formulieren mails a submission and asks a co-signer",
        (
            ("inwoner", "openformulieren"),
            ("openformulieren", "mailpit"),
            ("inwoner", "keycloak"),
            ("keycloak", "openformulieren"),
        ),
        "tests/integration/test_formulier_medeondertekening.py::test_cosigned_form_is_registered",
    ),
    "formulier-prefill": Flow(
        "Open Formulieren prefills a form from the BRP, KvK or Objecten",
        (
            ("inwoner", "keycloak"),
            ("keycloak", "openformulieren"),
            ("brp", "openformulieren"),
            ("kvk", "openformulieren"),
            ("objecten", "openformulieren"),
            ("openformulieren", "objecten"),
        ),
        "tests/integration/test_formulier_prefill.py::test_digid_login_prefills_the_form_from_the_brp",
    ),
    "klantprofiel": Flow(
        "Open Formulieren's klantprofiel reads and writes Open Klant",
        (
            ("inwoner", "keycloak"),
            ("keycloak", "openformulieren"),
            ("openklant", "openformulieren"),
            ("openformulieren", "mailpit"),
            ("openformulieren", "openklant"),
            ("openklant", "zac"),
        ),
        "tests/integration/test_formulier_klantprofiel.py::test_klantprofiel_writes_new_voorkeur_to_open_klant",
    ),
    "productaanvraag": Flow(
        "A productaanvraag becomes a zaak in ZAC",
        (
            ("inwoner", "openformulieren"),
            ("openformulieren", "objecten"),
            ("objecten", "opennotificaties"),
            ("opennotificaties", "zac"),
            ("brp", "zac"),
            ("zac", "openzaak"),
        ),
        "tests/integration/test_productaanvraag.py::test_new_form_becomes_a_zac_zaak",
        missing=(
            (
                "ZAC's KvK lookup of a productaanvraag's company betrokkene: the tests check the rol's "
                "vestigingsnummer, and only a person's name and address from the BRP"
            ),
        ),
    ),
    "ontvangstbevestiging": Flow(
        "ZAC mails an ontvangstbevestiging for a productaanvraag",
        (
            ("objecten", "opennotificaties"),
            ("opennotificaties", "zac"),
            ("openklant", "zac"),
            ("zac", "mailpit"),
            ("zac", "openzaak"),
        ),
        "tests/integration/test_productaanvraag_bevestiging.py::test_zac_mails_the_initiator_an_ontvangstbevestiging",
    ),
    "mijn-zaken": Flow(
        "A zaak shows in Open Inwoner's Mijn zaken",
        (
            ("medewerker", "zac"),
            ("zac", "openzaak"),
            ("inwoner", "keycloak"),
            ("keycloak", "openinwoner"),
            ("openzaak", "openinwoner"),
            ("openinwoner", "openzaak"),
        ),
        "tests/integration/test_portaal_zaken.py::test_zaak_started_in_zac_shows_in_mijn_zaken",
    ),
    "portaal-vragen": Flow(
        "A question asked in Open Inwoner reaches the KCC",
        (
            ("inwoner", "keycloak"),
            ("keycloak", "openinwoner"),
            ("openinwoner", "openklant"),
            ("openklant", "ita"),
            ("openklant", "zac"),
            ("ita", "openklant"),
            ("openklant", "openinwoner"),
        ),
        "tests/integration/test_portaal_openklant.py::test_question_answered_in_ita_shows_as_answered",
        missing=("KISS shows a question asked in Open Inwoner: no test; ITA and ZAC are tested",),
    ),
    "portaal-notificaties": Flow(
        "A zaak's status or document informs the inwoner through the portal and OMC",
        (
            ("openzaak", "opennotificaties"),
            ("opennotificaties", "openinwoner"),
            ("openinwoner", "mailpit"),
            ("opennotificaties", "omc"),
            ("openklant", "omc"),
            ("omc", "notify"),
        ),
        "tests/integration/test_portaal_notificaties.py::test_portal_and_omc_both_inform",
    ),
    "omc-zaak": Flow(
        "OMC informs the inwoner of a zaak through Notify",
        (
            ("zac", "openzaak"),
            ("openzaak", "opennotificaties"),
            ("opennotificaties", "omc"),
            ("openklant", "omc"),
            ("omc", "notify"),
            ("notify", "omc"),
            ("omc", "openklant"),
            ("omc", "objecten"),
        ),
        "tests/integration/test_omc.py::test_productaanvraag_zaak_informs_the_inwoner_at_the_voorkeursadres",
    ),
    "omc-bericht": Flow(
        "OMC delivers an Open VTB bericht to the Berichtenbox or by e-mail",
        (
            ("openvtb", "opennotificaties"),
            ("opennotificaties", "omc"),
            ("openzaak", "omc"),
            ("openklant", "omc"),
            ("omc", "notify"),
            ("notify", "omc"),
            ("omc", "openklant"),
        ),
        "tests/integration/test_omc_bericht.py::test_published_bericht_reaches_the_berichtenbox_with_its_brief",
    ),
    "kiss-contactverzoek": Flow(
        "A contactverzoek registered in KISS reaches ITA",
        (("medewerker", "kiss"), ("objecten", "kiss"), ("kiss", "openklant"), ("openklant", "ita")),
        "tests/integration/test_kiss_contactverzoek.py::test_contactverzoek_from_kiss_shows_in_full_in_ita",
    ),
    "kiss-zaak": Flow(
        "A klantcontact about a zaak, in Open Klant and through KISS",
        (("medewerker", "kiss"), ("openzaak", "kiss"), ("kiss", "openklant")),
        "tests/integration/test_klantcontact_zaak.py::test_contactmoment_on_a_zaak_in_kiss_is_listed_for_the_zaak",
    ),
    "kiss-zoeken": Flow(
        "KISS finds kennisartikelen, VAC's and websites",
        (
            ("objecten", "elasticsearch"),
            ("website", "elasticsearch"),
            ("elasticsearch", "kiss"),
            ("kiss", "mailpit"),
        ),
        "tests/integration/test_kiss_kennis.py::test_object_is_found_in_kiss_search",
    ),
    "notificaties": Flow(
        "Changes reach subscribers through Open Notificaties",
        (
            ("openzaak", "opennotificaties"),
            ("openklant", "opennotificaties"),
            ("objecten", "opennotificaties"),
            ("opennotificaties", "abonnee"),
        ),
        "tests/integration/test_notificaties.py::test_every_subscriber_gets_the_notification",
        missing=(
            (
                "Which kanaal each component subscribes to (ZAC, Open Inwoner, OMC): the tests subscribe callbacks of "
                "their own; only the productaanvraag, portal and OMC flows show a component receiving its kanaal"
            ),
        ),
    ),
    "wachtrij": Flow(
        "Notifications and queued work survive an outage",
        (
            ("openformulieren", "openzaak"),
            ("openzaak", "opennotificaties"),
            ("opennotificaties", "abonnee"),
            ("opennotificaties", "zac"),
        ),
        "tests/integration/test_continuiteit_belasting.py::test_no_notificatie_is_lost_while_the_notifier_is_down",
        missing=(
            (
                "A lost Celery task message of Open Zaak's notificatie or Open Formulieren's registration: only Open "
                "Notificaties' delivery task is tested"
            ),
        ),
    ),
    "archiefvernietiging": Flow(
        "Open Archiefbeheer destroys a zaak",
        (
            ("zac", "openzaak"),
            ("medewerker", "openarchiefbeheer"),
            ("openarchiefbeheer", "openzaak"),
            ("openarchiefbeheer", "objecten"),
            ("openarchiefbeheer", "mailpit"),
        ),
        "tests/component/openarchiefbeheer/test_vernietiging.py::test_destruction_deletes_the_zaak_and_leaves_a_report",
        missing=(
            "The klantcontacten in Open Klant about a destroyed zaak: no test",
            "What ZAC shows of a destroyed zaak (its search, its zaak page): no test",
        ),
    ),
}
