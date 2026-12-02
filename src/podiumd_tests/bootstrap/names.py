"""Names of what bootstrap creates or links: clients, store keys, test catalogus and types, objecttypes, services."""

from __future__ import annotations

PREFIX = "ptest-bootstrap"
# The environment's zgw_consumers Service for the BRP, which Open Inwoner and Open Formulieren link.
BRP_SERVICE = "brp-api"
# The suite's own ZGW client in Open Zaak, and its test catalogus: the client may only touch
# zaken, documenten and besluiten of zaaktypen in that catalogus.
ZGW_CLIENT_ID = "ptest-bootstrap-zgw"
ZGW_STORE_KEY = "ptest_bootstrap_zgw_secret"
ZGW_OPENBAAR_CLIENT_ID = "ptest-bootstrap-zgw-openbaar"
ZGW_OPENBAAR_STORE_KEY = "ptest_bootstrap_zgw_openbaar_secret"
ZGW_NOAUTH_CLIENT_ID = "ptest-bootstrap-zgw-noauth"
ZGW_NOAUTH_STORE_KEY = "ptest_bootstrap_zgw_noauth_secret"
ZGW_GESLOTEN_CLIENT_ID = "ptest-bootstrap-zgw-gesloten"
ZGW_GESLOTEN_STORE_KEY = "ptest_bootstrap_zgw_gesloten_secret"
# Writes Open Zaak's Autorisaties API, so it can grant itself any right: only where the profile allows it.
ZGW_AUTORISATIES_CLIENT_ID = "ptest-bootstrap-zgw-autorisaties"
ZGW_AUTORISATIES_STORE_KEY = "ptest_bootstrap_zgw_autorisaties_secret"
ZGW_AUTORISATIES_SETTING = "zgw_autorisaties_client"
# Scope prefixes per component on the test catalogus, and the Catalogi API scopes.
ZGW_COMPONENTS: dict[str, tuple[str, ...]] = {
    "zrc": ("zaken.", "audittrails."),
    "drc": ("documenten.", "audittrails."),
    "brc": ("besluiten.", "audittrails."),
}
CATALOGI_SCOPES = ("catalogi.lezen", "catalogi.schrijven")
TEST_CATALOGUS_DOMEIN = "PTEST"
TEST_CATALOGUS_RSIN = "000000000"
# The suite's client in Open Notificaties: publishes and subscribes.
NRC_CLIENT_ID = "ptest-bootstrap-nrc"
NRC_STORE_KEY = "ptest_bootstrap_nrc_secret"
# Test zaaktype and informatieobjecttype in the test catalogus (TA TEST-FORMULIER), and the
# Open Formulieren test form that registers zaken on it (TA poc-klacht-test).
TEST_ZAAKTYPE = "ptest-bootstrap-klacht"
TEST_IOT = "ptest-bootstrap-bijlage"
# Fixed uuids the environment owner configures OMC with: uuid5(NAMESPACE_URL,
# "https://github.com/infonl/podiumd-tests/{informatieobjecttype|objecttype}/<name>").
TEST_IOT_UUID = "320da3a6-d87d-5854-88ad-e8c534bc7e8b"
# OMC's taak objecttype (bootstrap step objecttypen-taak).
TAAK_OBJECTTYPE = "ptest-bootstrap-taak"
TAAK_OBJECTTYPE_UUID = "81a4f784-997b-5ab7-a4c5-29c65410ee8b"
# OMC's message objecttype, where it stores a besluit for the portal (bootstrap step objecttypen-bericht).
BERICHT_OBJECTTYPE = "ptest-bootstrap-bericht"
BERICHT_OBJECTTYPE_UUID = "9ce7e670-31a3-52a2-a042-b9ec64910f37"
TEST_BESLUITTYPE = "ptest-bootstrap-besluit"
# ZAC stores a mail it sends as a document of the zaaktype's informatieobjecttype with exactly this omschrijving.
EMAIL_IOT = "e-mail"
# The zaaktype ZAC handles with podiumd-tests' BPMN process (bootstrap step zac-bpmn-process).
BPMN_ZAAKTYPE = "ptest-bootstrap-bpmn"
BPMN_IOT = "ptest-bootstrap-bpmn-bijlage"
BPMN_BESLUITTYPE = "ptest-bootstrap-bpmn-besluit"
# The productaanvraagtype ZAC starts a zaak of BPMN_ZAAKTYPE for (bootstrap step zac-bpmn-productaanvraag).
BPMN_PRODUCTAANVRAAGTYPE = "ptest-bootstrap-bpmn-productaanvraag"
# ZAC's rights on podiumd-tests' own zaaktypen, apart from the estate's PABC dataset: realm roles of test users,
# PABC's functional roles of those names mapped to ZAC application roles, in PABC's domain of those zaaktypen.
ZAC_DOMAIN = "ptest-bootstrap"
# The test admin's realm role.
ZAC_FUNCTIONAL_ROLE = "ptest-bootstrap-zac"
# ZAC's base roles from fewest to most rights; since ZAC 5.9 each has the rights of the ones before it.
ZAC_BASE_ROLES = ("raadpleger", "behandelaar", "coordinator", "recordmanager", "beheerder")
# brp_zoeken is a plus role: without a base role ZAC 5.9.1 refuses the user.
ZAC_FUNCTIONAL_ROLES = {
    ZAC_FUNCTIONAL_ROLE: ("behandelaar", "coordinator"),
    **{f"{ZAC_FUNCTIONAL_ROLE}-{role}": (role,) for role in ZAC_BASE_ROLES},
    f"{ZAC_FUNCTIONAL_ROLE}-brp-zoeken": ("brp_zoeken",),
}
# Application roles ZAC reads as overall roles: PABC mappings for no entity type at all (no domain). The test admin
# searches persons in the BRP, which ZAC allows with brp_zoeken overall or for the person's gemeente; an estate's
# dataset may not give its beheerders brp_zoeken.
ZAC_OVERALL_ROLES = {ZAC_FUNCTIONAL_ROLE: ("brp_zoeken",)}
# ZaakBrug drives ZDS, whose StUF zaaktype code is at most 10 characters; the klacht id (22) is too long.
ZAAKBRUG_ZAAKTYPE = "ZBTESTPT"
ZAAKBRUG_IOT = "ptest-bootstrap-zb-bijlage"
ZAAKBRUG_BESLUITTYPE = "ptest-bootstrap-zb-besluit"
# Two published versions of one zaaktype, the first expired (StUF code at most 10 characters).
ZAAKBRUG_VERSIES_ZAAKTYPE = "ZBVERSIE"
ZAAKBRUG_VERSIES_IOT = "ptest-bootstrap-zbv-bijlage"
ZAAKBRUG_VERSIES_BESLUITTYPE = "ptest-bootstrap-zbv-besluit"
# A zaaktype with a resultaattype per brondatum afleidingswijze, for the archiefactiedatum tests.
ARCHIEF_ZAAKTYPE = "ptest-bootstrap-archief"
ARCHIEF_IOT = "ptest-bootstrap-archief-bijlage"
ARCHIEF_BESLUITTYPE = "ptest-bootstrap-archief-besluit"
TEST_FORM = "ptest-bootstrap-klacht"
# The Ogone merchant of the payment tests in Open Formulieren; the tests play Ogone with its passphrase.
OGONE_MERCHANT = "ptest-bootstrap-ogone"
OGONE_STORE_KEY = "ptest_bootstrap_ogone_secret"
# The Worldline merchant; the mock server plays Worldline's Hosted Checkout API.
WORLDLINE_MERCHANT = "ptest-bootstrap-worldline"
WORLDLINE_STORE_KEY = "ptest_bootstrap_worldline_secret"
# Open Notificaties kanalen the ported tests subscribe on, with the filters of ExternalsPodiumD
# and podiumd-infra.
# The perf tier publishes on its own kanaal, which nothing subscribes to, so no app receives the load.
PERF_KANAAL = "ptest-bootstrap-perf"
# Open Zaak's `manage.py send_test_notification` publishes on this kanaal; it creates the kanaal when missing.
OPENZAAK_TEST_KANAAL = "test"
KANALEN = {
    "zaken": ["bronorganisatie", "zaaktype", "vertrouwelijkheidaanduiding"],
    PERF_KANAAL: [],
    OPENZAAK_TEST_KANAAL: [],
}
# API tokens (TokenAuth identifier = store key).
# The productaanvraag chain (Objecten → Open Notificaties → ZAC → Open Zaak) runs on the
# environment's own wiring: profile settings productaanvraag_type and productaanvraag_zaaktype.
PRODUCTAANVRAAG_OBJECTTYPE = "Productaanvraag-Dimpact"
ZGW_PRODUCTAANVRAAG_CLIENT_ID = "ptest-bootstrap-zgw-productaanvraag"
ZGW_PRODUCTAANVRAAG_STORE_KEY = "ptest_bootstrap_zgw_productaanvraag_secret"
OBJECTEN_STORE_KEY = "ptest_bootstrap_objecten_token"
OBJECTTYPEN_STORE_KEY = "ptest_bootstrap_objecttypen_token"
# ITA forwards internetaken to Afdeling and Groep objects, finds a user's groepen in their Medewerker
# object and logs each action in an Activiteitenlog object; the suite creates and cleans up all four.
ITA_OBJECTTYPES = ("Afdeling", "Groep", "Medewerker", "Activiteitenlog")
# Objecttypes KISS indexes for its search (its elastic-sync jobs vac and kennisbank).
KISS_OBJECTTYPES = ("VAC", "Kennisartikel")
OPENKLANT_STORE_KEY = "ptest_bootstrap_openklant_token"
OPENVTB_STORE_KEY = "ptest_bootstrap_openvtb_token"
# Open Inwoner's token in Open Klant (wiring W6).
OPENKLANT_OI_STORE_KEY = "ptest_bootstrap_openklant_openinwoner_token"
