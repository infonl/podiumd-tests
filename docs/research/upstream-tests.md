# Tests in the components' own repositories

Scanned 2026-10-21, read-only, on each repository's default branch: which tests of PodiumD's components could
become podiumd-tests tests. podiumd-tests tests a deployed environment, so only scenarios that work against a
running instance count; unit tests count only as hints for edge cases. ZAC's e2e suite is already ported
(`tests/component/zac`, source marker `ZAC`).

Verdict: **port** (worth a test here), **maybe** (only under a condition), **no**.

## Summary

| Component | Repository @ commit | Tests that run against an instance | Verdict |
| --- | --- | --- | --- |
| KISS | klantinteractie-servicesysteem/KISS-frontend @ 90a79fa | `Kiss.Bff.EndToEndTest`: Playwright (C#), ~120 scenarios | port, largest gain |
| ITA | interne-taak-afhandeling/ITA @ 54056be | `InterneTaakAfhandeling.EndToEndTest`: Playwright (C#), ~140 scenarios | port, largest gain |
| ZaakBrug | wearefrank/zaakbrug @ cdd465f | `e2e/SoapUI/zaakbrug-e2e-soapui-project.xml`: 127 ZDS cases against Open Zaak | port a selection |
| ZAC | infonl/dimpact-zaakafhandelcomponent @ v5.9.1 | `src/e2e/features` and `src/e2e/bdd`: Cucumber and playwright-bdd, 29 scenarios against a live ZAC; `src/main/resources/policies`: OPA rights per role | ported 2026-11-04, see below; the policies in `test_zac_rollen.py` |
| ZGW Office Add-in | infonl/zgw-office-addin @ 3b74f94 | `e2e/tests`: Playwright, 10 tests (Office mocked) | maybe |
| Open Beheer | maykinmedia/open-beheer @ 7ce9f34 | ~25 Gherkin Playwright scenarios (VCR against Open Zaak) | port the write path |
| Open Archiefbeheer | maykinmedia/open-archiefbeheer @ 7d77889 | ~60 Gherkin Playwright scenarios (Open Zaak mocked) | port 3, rest covered |
| Open Inwoner | maykinmedia/open-inwoner @ 18a50ae | Playwright e2e, OIDC e2e against Keycloak, locust | port 3 |
| Open Formulieren | open-formulieren/open-forms @ 52e9a04 | Django Playwright e2e, VCR, `bin/report_component_problems.py` | port 2 |
| Open Formulieren SDK | open-formulieren/open-forms-sdk @ f9f9e4c | Storybook play tests against MSW mocks | no |
| Objecten | maykinmedia/objects-api @ b8215b2 | Postman quickstart collection, locust | port 3 |
| Open Zaak | open-zaak/open-zaak @ 9f6a26e | `performance_test/` (pytest-benchmark), performance docs | port perf endpoints, edge cases |
| Open Notificaties | open-zaak/open-notificaties @ 729ade3 | performance scenario doc only | maybe (perf) |
| OMC (NotifyNL) | Worth-NL/NotifyNL-OMC @ 0cde7cf | `EventsHandler.IntegrationTests`: 6 checks of `/Events` | covered (expired token new) |
| PABC | platform-autorisatie-beheer-component/PABC-API @ ea770ae | unit and controller tests only | no |
| Objecttypen, Open Klant, Referentielijsten, Open VTB | maykinmedia | unit tests and the shared quick-start check | no |

The Maykin repositories have no tests against a deployed stack: their e2e tests run in Django's live test server
with factories and mocked or recorded (VCR) external APIs. Their scenarios still port as podiumd-tests flows.
KISS and ITA log in through Azure AD in their own tests; here the same flows log in through Keycloak.

## Ranked: what to port first

1. **ITA**: forwarding a contactverzoek to an afdeling or groep with and without a groepsmailbox (17 cases), the
   daily reminder mail for expired contactverzoeken (8 cases, checkable in Mailpit: aggregated mail, afdeling
   without address, no personal data in the body), reopening a closed contactverzoek with logboek line (7),
   search by klantcontactnummer including one outside the user's rights (6), access to Alle contactverzoeken
   for beheerder vs medewerker (4), urgency labels with weekends excluded (12).
2. **KISS**: contactverzoek forms for afdeling and groep by phone and e-mail, with prefill from a BSN or
   vestigingsnummer and field validation (14); person search by name and date of birth, BSN, postcode and
   huisnummer, and company search by name, KvK and vestigingsnummer, found and not found (21); contactmoment
   registered on a zaak (4); two vragen in one contactmoment (8); beheer of kanalen, gespreksresultaten and
   skills (12, cleaned up afterwards); nieuws en werkinstructies with read markers and pagination.
3. **Open Beheer**: create a concept zaaktype from the template, edit it, add statustype and roltype, delete
   the concept through the Catalogi API (`test_22`, `test_24`, `test_25`). Publishing leaves residue: maybe.
4. **Objecten**: an object that breaks its objecttype's JSON schema gets 400 naming the field; PUT/PATCH adds
   a record, `/history` lists both, `?date=` and `?registrationDate=` return the older one; creating an object
   notifies kanaal `objecten`.
5. **ZaakBrug**: a selection of the SoapUI cases in Python: verlenging (valid, duur 0, empty reden ignored),
   kenmerken, status with an existing datumStatusGezet, document update refused once definitief, role changes
   by verwerkingssoort (T, W, V, I). Each suite creates and deletes its own zaaktype.
6. **Open Formulieren**: follow the mailed resume link, finish and submit the paused submission
   (`test_resume_form.py`; `test_formulier_pauzeren.py` stops at the mail); the admin designer pages render
   their JS bundle marker `data-testid="e2e-test-id"` (`test_admin_js.py`).
7. **Open Archiefbeheer**: a zaak deleted in Open Zaak while on a list does not break review and processing;
   reassign the reviewer, also after changes were requested; delete a new list, refused past status new.
8. **Open Inwoner**: a repeat DigiD or eHerkenning login reuses the account (one User per BSN or KvK);
   admin OIDC login through Keycloak; profile edit validation (duplicate or malformed e-mail, malformed phone)
   and adding and deleting a contact detail.
9. **Open Zaak**: perf endpoints for the documenten list with a deep page and ordering, and the zaken list for
   a client limited to a few vs many zaaktypen (PodiumD's clients are never superuser); two documents with the
   same file name created at the same time keep their own content (CHANGELOG #2592); `laatstGemuteerd` follows
   a new status, rol or document (#2308).
10. **Maybe**: Office Add-in zaak search and upload through its frontend (needs its Office mock page); Open
    Formulieren backend refusal of an invalid BSN, e-mail or date (needs those fields in the test form) and
    `report_component_problems.py` as a post-upgrade check; Open Inwoner Mijn zaken cards for paused
    submissions where an estate shows them; OMC `/Events/Listen` with an expired token; Open Notificaties and
    Objecten throughput in the perf tier; CloudEvents only where an estate turns on `ENABLE_CLOUD_EVENTS`.

## Not ported, and why

- Admin and designer UI details (Open Formulieren form designer, Open Zaak object history, Objecten permission
  admin, sorting and filter widgets of Open Archiefbeheer and Open Beheer): no system behaviour beyond the UI.
- Writes to shared configuration (Open Inwoner CMS homepage editing, select-all in Open Archiefbeheer): they leave
  residue or touch other users' data. Published zaaktypen and objecttypes are run-tagged throwaways that a Django
  snippet deletes (`test_catalogi_publicatie.py`, `test_objecttypen_publicatie.py`).
- Recorded or mocked integrations (VCR tests of BRP, BRK, Signicat; SDK MSW stories): replay, not a test of
  the environment; the live paths are covered by `test_brp.py` and `test_formulier_login.py`.
- eIDAS logins and appointment plugins (JCC, Qmatic): no estate configures them.

## Port plan

Ordered by value per effort. Each item names what it reuses; new seeding is added only where no step covers it.
Every new test gets `@pytest.mark.source` with the upstream file and the reason it gives.

### Phase 1: API and chain tests on existing seeding (no new bootstrap)

Done 2026-10-21, verified on minikube: 1 and 2 (cfd2671), 3 (84ff644; known issue open-zaak-4, fixed in Open Zaak
1.31.0; the `laatstGemuteerd` part is dropped: #2308 is about the experimental cloud event), 4 (65072ca),
5 (e8b2ad3), 6 (5866ed9, 262766b; cases 3 to 7 and 9 of suite 1), 7 (42d244c; known issue open-archiefbeheer-6),
8 (4c3ce11).

| # | Tests (upstream source) | Where | Reuses |
| --- | --- | --- | --- |
| 1 | Objecten: a record that breaks its objecttype's JSON schema gets 400 naming the field; PUT/PATCH adds a record, `/history` lists both, `?date=` and `?registrationDate=` return the older record (objects-api Postman quickstart) | `tests/component/objecten/test_objecten.py` (new) | `make_object`, `objecttype_url`, bootstrap `objecten-token`, `registry` |
| 2 | Objecten: creating an object notifies kanaal `objecten` | `tests/integration/test_notificaties.py` | `callback` fixture (mock server), the abonnement pattern of the other kanaal tests |
| 3 | Open Zaak: two documents with the same file name created at once keep their own content (CHANGELOG #2592); `laatstGemuteerd` follows a new status, rol and document (#2308) | `test_documenten.py`, `test_zaken.py` | `make_zaak`, `make_document`, `make_status`, `make_rol` |
| 4 | Open Zaak perf: EIO list with a deep page and `ordering=-auteur`; zaken list for a client limited to one zaaktype (`performance_test/`) | `src/podiumd_tests/perf/locustfile.py`, `perf.yaml` | the `openzaak-client-productaanvraag` client (one zaaktype), seed-volume data |
| 5 | Open Formulieren: follow the mailed resume link, finish and submit the paused submission (`test_resume_form.py`) | `tests/integration/test_formulier_pauzeren.py` | `start_submission`, `submit`, `received` (Mailpit), `registered_zaak` |
| 6 | ZaakBrug: verlenging (valid, duur 0 and empty reden ignored), kenmerken, status with an existing datumStatusGezet refused, document update refused once definitief (SoapUI suite 1) | `tests/component/zaakbrug/test_zaakbrug.py` | `creeer_zaak`, `geef_zaak_details`, `voeg_zaakdocument_toe`, bootstrap `openzaak-zaaktype-zaakbrug`; new `updateZaak`/`actualiseerZaakstatus` builders in `zaakbrug.py` |
| 7 | Open Archiefbeheer: a zaak deleted in Open Zaak while on a list does not break review and processing; reassign the reviewer, also after changes were requested; delete a new list, refused past status new (features `list_review`, `list_reassign`, `list_delete`, issue 841) | `test_vernietigingslijst.py` | the module's list fixtures and OAB users, `oab.login`, `delete_zaak` |
| 8 | Open Inwoner: a repeat DigiD and eHerkenning login reuses the account, one User per BSN or KvK (`test_oidc_login_e2e.py`) | `test_portaal_login.py` | `portal_login`, snippet `oi_account` (read) |

### Phase 2: KISS and ITA scenarios

The full comparison of both suites against this suite, and the batches for what is left:
[kiss-ita-scenario-gaps.md](kiss-ita-scenario-gaps.md), [kiss-ita-port-plan.md](kiss-ita-port-plan.md).

Done 2026-10-21, verified on minikube: 11 and 12 (6d70c35), 9, 14, 15 and 16 (c7c2bf0). Not ported: 10's form
prefill and 13 (UI only; their API paths are covered). 17 (ea51d9a): chaos tier; it skips where the reminder
CronJob is off, as in podiumd 4.10 (DRT-726).
 (largest gain; mostly API through the BFFs, browser where the UI is the behaviour)

| # | Tests (upstream source) | Reuses | New |
| --- | --- | --- | --- |
| 9 | KISS person search by BSN, name and date of birth, postcode and huisnummer, and company search by name, KvK and vestigingsnummer, each found and not found (`SearchPersonScenarios`, `SearchCompanyScenarios`) | `kcc_login`, `kiss_register`, BRP test set (`EREBOS`), `KVK_TEST_NUMMER` | one parametrized test over the BFF proxy routes |
| 10 | KISS contactverzoek to an afdeling and to a groep, by phone and by e-mail, with prefill from BSN or vestigingsnummer; it arrives in ITA for that afdeling or groep (`AnonymousContactverzoek*`) | `kiss_klantcontact`, `ita_detail_text`, bootstrap `objecten-medewerker-kcc`, `openklant-actor-kcc` | parametrize the existing contactverzoek test |
| 11 | KISS beheer: kanalen, gespreksresultaten and skills created, changed and deleted (`Beheer/*Scenarios`) | ADMIN has `kiss:Beheerder`; `registry` for cleanup | BFF beheer routes |
| 12 | KISS nieuws en werkinstructies: a bericht with a skill shows for the KCC user, read marker set and cleared (`NieuwsEnWerkInstructiesScenarios`) | ADMIN to create, KCC to read | BFF berichten routes |
| 13 | KISS: two vragen in one contactmoment become two klantcontacten (`VraagScenarios`); contactmoment registered on a zaak (`AnonymousContactmomentZaakScenarios`, extends `test_klantcontact_zaak.py`) | `kiss_klantcontact`, `make_zaak` | |
| 14 | ITA: forward a contactverzoek to an afdeling and a groep with and without a groepsmailbox, and to a medewerker; the mail goes to the groepsmailbox (`ContactverzoekDoorsturen*`) | the existing forward test, Mailpit `wait_for_mail` | groepsmailbox addresses on the seeded afdeling and groep (extend the ITA seeding of `objecten-medewerker-kcc`) |
| 15 | ITA: search by klantcontactnummer (found, unknown, one outside the user's rights); actor display; digitale adressen fallback (`KlantcontactZoekenScenarios`, `DigitaleAdressenFallbackScenarios`) | `kcc_login`, `make_klantcontact`, `make_digitaal_adres` | |
| 16 | ITA beheer: Alle contactverzoeken for a beheerder only; reopen a closed contactverzoek with a reason and a logboek line (`AlleContactverzoekenAccessScenarios`, `HeropenContactverzoekScenarios`) | `KeycloakUser` | bootstrap user `ita-beheerder` with client role `ita:ITA_Functioneel_Beheerder` (the chart has the role) |
| 17 | ITA daily reminder mail for an expired contactverzoek: medewerker, afdeling, aggregated, no personal data in the body (`DagelijkseHerinneringScenarios`) | Mailpit, CronJob trigger as `kiss_sync_cronjob` | a contactverzoek past its afhandeltermijn (needs a back-dated klantcontact; check what ITA reads); chaos or destructive marker if the trigger mails others |

### Phase 3: browser checks and smaller additions

Done 2026-10-21, verified on minikube: 18 (698c7b6, related types added later), 19 (cc07fc4), 20 (ae71d6f),
21 (2e08549), 22 (55ff808).

| # | Tests (upstream source) | Reuses |
| --- | --- | --- |
| 18 | Open Beheer: create a concept zaaktype from the template, edit it, add statustype and roltype; delete the concept (`test_22`, `test_24`, `test_25`) | `openbeheer_session`, test catalogus of `openzaak-zaaktype`, `make_concept_zaaktype` cleanup pattern |
| 19 | Open Formulieren: the form designer admin pages render the bundle marker `data-testid="e2e-test-id"` (`test_admin_js.py`) | `auth/django_admin.py`, Playwright fixtures |
| 20 | Open Inwoner: profile edit refuses a malformed and a duplicate e-mail and a malformed phone; a second phone is added and deleted (`test_profile_edit_e2e.py`) | `portal` fixture, `set_account` for cleanup |
| 21 | OMC: `/Events/Listen` with an expired token answers 401 (`EventsControllerTests`) | `test_events_listen.py`, `omc_jwt_secret` |
| 22 | Open Formulieren: `bin/report_component_problems.py` in the pod reports no broken form definitions (post-upgrade) | `Kube.exec` |

### Not in the plan

- ZGW Office Add-in frontend specs: the frontend is only reachable inside the cluster and the specs need an Office
  mock page; the backend is covered.
- ZaakBrug's role and translation suites (`2-` to `4-TestSuite...`): each needs its own zaaktype trees for one
  municipality's message flavour; revisit when an estate uses ZaakBrug for them.
- CMS editing, select-all in Open Archiefbeheer: they leave residue in a shared environment.
- PABC, Open Klant, Open Notificaties, Referentielijsten, Open VTB: no upstream scenario beyond what is covered.

## ZAC's own end-to-end suite (2026-11-04)

ZAC's scenarios (29, in `src/e2e/features` and `src/e2e/bdd`), against `tests/component/zac/`:

- Covered before: login, failed login, logout, zaak with initiator in the werkvoorraad, verdelen and vrijgeven of
  zaken and taken, the initiator's person view.
- Ported: login again after logout (`test_login_after_logout_shows_the_dashboard`), the status
  "Wacht op aanvullende informatie" (`test_aanvullende_informatie_gives_the_zaak_its_waiting_status`), a form zaak
  in the werkvoorraad (`test_new_form_becomes_a_zac_zaak`), and `9-bpmn.feature` in `test_zac_bpmn.py` on
  podiumd-tests' own process (`src/podiumd_tests/bpmn/`, bootstrap steps `openzaak-zaaktype-bpmn` and
  `zac-bpmn-process`): start and intake form, assignment, select and sign documents, summary and close.
- Not ported: the SmartDocuments scenarios (`4-smartdocuments.feature` and the BPMN step that creates Word files):
  no environment has SmartDocuments. A second ZAC user receiving a task (Oscar in `5-taken-toevoegen.feature`) needs
  a second ZAC test user; the assignment itself is covered.

## ZAC E2E journeys (src/e2e/bdd, ZAC 5.13/5.14)

ZAC's team replaces its 30 old scenarios with 11 journeys and 2 live ones (Confluence PZW "E2E Journey Overview and
Review Process for ZAC", feature files in `src/e2e/bdd/@login` and `src/e2e/bdd/@zaak/{@cmmn,@bpmn}`). ZAC 5.13.0 has
J1 to J11; L1 (Open Formulieren) and L2 (SmartDocuments) come with ZAC 5.14. Upstream runs them in a browser on ZAC's
kind stack, with WireMock for BRP, KvK, BAG and SmartDocuments and GreenMail for mail; here they run against a
deployed PodiumD, mostly through the REST API ZAC's UI calls. Source marker: `ZAC src/e2e/bdd/<feature file>`.

Scope: **PodiumD flow** (the journey crosses components PodiumD deploys), **partly** (part of it does),
**ZAC-internal** (ZAC with Open Zaak, Flowable and Solr only), **not applicable**.

| Journey | Scope | Our tests | Status |
| --- | --- | --- | --- |
| J1 Inloggen en uitloggen | PodiumD flow | `test_login_after_logout_shows_the_dashboard`, `test_refused_login_stays_on_the_login_form` | covered |
| J2 Zaak aanmaken | partly: BRP, KvK and BAG are WireMock upstream | `test_zaak_aanmaken_screen_sends_what_the_behandelaar_chose` (persoon and bedrijf, default groep), `test_zaak_with_an_initiator_is_in_the_werkvoorraad` | covered |
| J3 Intake | ZAC-internal | `test_aanvullende_informatie_with_opschorten_suspends_once_until_hervatten`, `test_extension_moves_the_planned_and_final_dates` (historie with reden) | covered |
| J4 Documenten en ontvangstbevestiging | partly: GreenMail upstream, Mailpit here | `test_ontvangstbevestiging_is_sent_once_and_clears_the_indicatie` | covered |
| J5 Taak afhandelen | ZAC-internal | `test_goedkeuren_signs_the_selected_document` | covered |
| J6 Zaken koppelen | ZAC-internal | `test_hoofdzaak_closes_once_its_open_deelzaak_is_ontkoppeld_or_afgehandeld` | covered |
| J7 Besluit, afhandelen, heropenen | ZAC-internal | `test_zaak_with_a_besluit_is_afgehandeld_and_heropend` (besluit with document, Afgehandelde zaken with resultaat), `test_besluit_links_a_document_of_the_zaak`, `test_heropend_zaak_loses_its_resultaat_and_can_be_closed_again` | covered; zac-62 |
| J8 Werkvoorraad verdelen en vrijgeven | partly: the websocket passes the ingress | `test_zaken_from_the_list_are_assigned_and_released` (pushes over the websocket), `test_two_pages_of_taken_are_assigned_and_released`, `test_zaak_is_assigned_to_me_from_the_werkvoorraad` | covered |
| J9 Zaakafhandelparameters | ZAC-internal | `test_saved_zaakafhandelparameters_are_read_back`, `test_new_zaaktype_version_keeps_the_zaakafhandelparameters` | covered; zac-61 |
| J10 BPMN-proces | ZAC-internal | `test_summary_closes_the_zaak_with_its_resultaat` | covered |
| J11 Productaanvraag via de inbox | PodiumD flow | `test_unhandled_productaanvraag_becomes_a_zaak_from_the_inbox` | covered |
| L1 Open Formulieren | PodiumD flow | `test_form_pdf_and_bijlage_become_documents_of_the_zaak` (PDF, bijlage and photo) | covered on ZAC 5.13 |
| L2 SmartDocuments | not applicable: no environment has SmartDocuments | none | not ported |

J8's lists update from ZAC's websocket (`/websocket`, with the login session's cookie): the browser subscribes to the
job's `screenEventResourceId` and to each zaak, and ZAC pushes `ZAKEN_VERDELEN`, `ZAKEN_VRIJGEVEN` and `ZAAK_ROLLEN`.
The test opens the socket through the ingress, so an edge or WAF that drops the upgrade fails it.
