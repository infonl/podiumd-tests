# Regressietestscript PodiumD 4.10

Source: Dimpact's manual regression test sheet for the release of PodiumD 4.10 (`Regressietestscript_tbv_vrijgave_PodiumD_4.10.xlsx`, exported as Gherkin: 12 features, 524 scenarios). Line numbers refer to that Gherkin export. Tags: `@ok`/`@nok` the manual result, `@todo`/`@todo-later` not run manually, `@gh-NNNN` an Open Inwoner ticket.

It is the successor of the draaiboek 4.6 that `docs/draaiboek-coverage.md` maps (same tabs, case ids ARCH-, OF-, ZAC-, ABC-, FB-, INT-, CONT-). Each scenario below is checked against what the tests assert, not against file names.

Classes: **covered** (a test checks it), **extend** (add a step to the named test), **new** (no test checks it; automatable on minikube or podiumd-infra (QA)), **not feasible** (reason given).

## Summary

| Feature | Scenarios | covered | extend | new | not feasible |
| --- | --- | --- | --- | --- | --- |
| Architectuurkaders | 20 | 6 | 0 | 0 | 14 |
| Formulier | 70 | 52 | 0 | 0 | 18 |
| Portaal | 98 | 72 | 0 | 0 | 26 |
| Open Inwoner 2.5.0 | 37 | 27 | 0 | 0 | 10 |
| Contact (KISS) | 62 | 36 | 0 | 0 | 26 |
| ITA | 24 | 24 | 0 | 0 | 0 |
| ZAC | 66 | 60 | 0 | 0 | 6 |
| ABC (Open Archiefbeheer) | 42 | 41 | 0 | 0 | 1 |
| Office Add-in | 9 | 9 | 0 | 0 | 0 |
| FB (functioneel beheer) | 17 | 12 | 0 | 0 | 5 |
| Continuïteit - Connectiviteit | 58 | 40 | 0 | 0 | 18 |
| Integratieteam | 18 | 17 | 0 | 0 | 1 |
| **Total** | **521** | **396** | **0** | **0** | **125** |

Three scenario headings in the export have no body (rules without scenarios); they are left out.

## Plan

Work in this order; each batch is one or a few commits, each test gets `@pytest.mark.source("Dimpact regressietestscript PodiumD 4.10 (<tab>)", "<scenario>")`.

1. **ITA logboek and answers** (8 extend, no new setup, done): `test_ita_zaak.py::test_logboek_lists_each_action` (empty logboek, contactmoment without closing, forward, notitie); `test_ita_herinnering.py::test_new_contactverzoek_is_mailed_to_its_actor` (toewijzen aan jezelf sends no mail); `test_portaal_openklant.py::test_question_answered_in_ita_shows_as_answered` (close no); `test_kiss_contactverzoek.py::test_contactverzoek_for_a_klant_is_listed_for_that_klant` (ITA answer shows in KISS, closed and not closed).
2. **ZAC and Open Archiefbeheer extends** (12, done): refusals without groep or reden, vertrouwelijkheid from the zaaktype, omschrijving required, status Intake, second locatie, Excel and PowerPoint edits, closed zaak in the afgehandelde zaken search; co-reviewer mail, partial and full agreement with proposals.
3. **Portaal extends, inwoner and bedrijf** (27 + 10 of Open Inwoner 2.5.0, done; 742, 747, 789, 1022, 1027 and 1333 followed once bootstrap set Open Inwoner as on Dimpact's acceptance, see 9): mostly a bedrijf parameter on `test_portaal_zaken.py` tests (strict xfail open-inwoner-2 where the detail page is involved), closed zaken and the status filter in Mijn zaken, question click-through and listing on the zaak page, two answers and Afgehandeld after the last interne taak, phone number in the profile, vestigingsnummer, onderwerp search, page 2 after reload.
4. **Formulier productaanvraag route** (10 extend, 2 new, done): DigiD and eHerkenning variants that register through Objecten to ZAC, zaakdata, toelichting, dates and vertrouwelijkheid, co-signing and unpaid forms on that route, PDF text content (needs a PDF text helper), point/line/polygon locations (line and polygon: strict xfail if the chain carries one point).
5. **Continuïteit extends** (14, 2 new, done): Prometheus shows a stopped component (available replicas 0, one assertion for four scenarios), KISS zaak lookup and ZAC writes while Open Zaak is down, a form completes without Open Klant or Open Notificaties or Objecten, ZAC finds zaken made while Open Notificaties was down, BAG through a stopped outway; new: a form submitted while Open Zaak is down becomes a zaak afterwards, portal login and pages while Open Klant is down.
6. **Open Inwoner admin and deployment** (done): `tests/component/openinwoner/test_portaal_beheer.py` (admin menu groups, CMS draft discard, configuration checks incl. fetch_cases, zaaktypeconfig search on a statustype; the Keycloak test admin is made superuser for the test and back at cleanup) and `test_portaal_deployment.py` (setup_configuration from YAML, beat sentinel, upgrade-check, uWSGI lazy-apps and segfaults); B2 and B12 in `test_portaal_zaken.py`. User menu and side navigation were done with 9. F5 was done with 7.
7. **Larger new work, needs a decision or setup first**:
   - Partial Open Klant failure message (F5, done): destructive `test_portaal_openklant.py::test_mijn_vragen_warns_when_replies_are_missing`. Open Inwoner warns only when looking the replies up times out or errors (a missing parent, 404, counts as complete), so the test gives the inwoner 40 questions and limits the lookup to one worker for 1 s (OpenKlant2Config, set back afterwards and by sweep). A Cilium L7 deny is not possible: minikube and the estates run Cilium without the L7 proxy.
   - Metrics RED and Loki error-log check (3184-3201, done) in `tests/smoke/test_metrics.py`: RED series of Keycloak, Frank!Gateway and the Django apps (skipped by name where OpenTelemetry is off, as on minikube); error lines of the last hour less `KNOWN_ERRORS`.
   - Open Inwoner version check (620, done): the admin footer against the image. Open Archiefbeheer zaak link to ZAC (2573, done): the link comes from `OAB_ZAAK_URL_TEMPLATE`, deployment configuration that minikube sets to ZAC; no bootstrap step.
   - SmartDocuments (3177, done): `test_smartdocuments_koppeling_off_makes_no_document` checks the koppeling off; a WireMock would change ZAC's deployment, and the earlier decision keeps SmartDocuments off.
   - ZAC UI prefills (2027, 2038, 2155, 2161, done): in the browser; `zac/test_zac_zaak_aanmaken.py` (default groep and behandelaar) and `zac/test_zac_document_uploads.py::test_document_toevoegen_screen_fills_in_defaults_and_adds_another`.
8. **Correct `docs/draaiboek-coverage.md`** (done): the report comes only from `@pytest.mark.tc` markers on tests that assert the case and from `MIGRATION.md`'s Draaiboek reasons.

9. **Open Inwoner as on Dimpact's acceptance** (done): bootstrap step openinwoner-settings sets the status filter, zaken without status and up to beperkt openbaar, registration and the BRP service; openinwoner-cms-pages nests the pages under the home page and adds the redirect page Mijn Contactmomenten, no inbox page. Rows 652, 742, 747, 755, 789, 904, 1022, 1027, 1214, 1246, 1261, 1333, 1402 and 3213 followed.

## Not feasible, by reason

| Reason | Lines |
| --- | --- |
| eSuite (not in PodiumD's test environments) | 355, 361, 367, 373, 380, 402, 437, 446, 466, 474, 480, 494, 506, 512, 554, 561, 630, 693, 710, 720, 760, 772, 783, 795, 801, 816, 827, 916, 929, 975, 991, 1001, 1510, 1516, 1641, 1649-1770 (19), 2673, 3206 |
| Legal, organisational or audit check (WCAG statement, AVG rights, WMEBV, BIO) | 16, 23, 28, 33, 38, 43, 48, 53, 75, 80, 87, 92, 97, 102 |
| Real AD/Entra login | 1386, 1952, 2643, 2647 |
| Real Signicat DigiD/eHerkenning broker down | 3065, 3071, 3077, 3083 |
| Alerting to the functioneel beheerder (SSC's alerting, PodiumD has no rules) | 2752, 2785, 2811, 2837 |
| Expected result unknown in the sheet ("?") | 2997, 3004, 3023, 3030, 3037, 3044, 3051, 3058 |
| Needs a snapshot from before the upgrade | 1971, 2704, 2709, 1204 |
| SmartDocuments live (off on every estate) | 2144, 2149, 2991 |
| Feature absent in PodiumD or the component | 570 (productaanvraag object retention), 870 and 1069 (anonymous question with zaak), 1296 (Mijn Afval), 1276 (SOAP/SSD), 1363 (Laposta), 2352 (selection traceability, Open Archiefbeheer 2.0.0), 1625 and 1631 (shared Afdeling/Groep/Medewerker component) |
| ZAC side of anonymous contact (ZAC finds contactmomenten by BSN only) | 1565, 1571 |
| UI-only rule or visual judgement | 592, 1613, 1266, 1306, 1338, 1343 |
| Shared configuration would affect parallel tests | 1353 |
| RSIN-type eHerkenning (needs new mock claims) | 954 |
| Wrong assumption in the sheet (Open Formulieren serves the published form itself) | 2758 |
| Not a concrete check | 1171 |
| eSuite Formulieren API (openstaande formulieren in the portal) | 660, 665, 675 |

## Architectuurkaders (lines 1-116)

| line | scenario | class | test or target | note |
| --- | --- | --- | --- | --- |
| 11 | WCAG 2.1 check | covered | `platform/test_toegankelijkheid.py::test_page_has_no_critical_wcag_violation` | portal homepage, test form, Mijn zaken, ZAC dashboard, KISS start page; critical and serious fail (on minikube 2026-12-02: serious on the portal, Mijn zaken and ZAC) |
| 16-53 | Toegankelijkheidsverklaring, AVG rights (8) | not feasible | - | organisational and legal checks |
| 60 | WMEBV elektronisch inzenden | covered | `test_formulier_zaak.py::test_submission_creates_a_zaak_with_the_form_pdf` | |
| 65 | WMEBV ontvangstbevestiging | covered | `test_formulier_mail.py::test_confirmation_mail_summarises_the_submission` | |
| 70 | WMEBV afschrift | covered | `test_formulier_zaak.py::test_submission_creates_a_zaak_with_the_form_pdf` | PDF report |
| 75, 80 | WMEBV niet-verplichte gegevens, termijn bij storing | not feasible | - | form design, legal |
| 87-102 | BIO 8.03.2, 8.05.1, 8.07.1, 8.07.4 | not feasible | - | audit; related tests: `test_zgw_auth.py`, `test_realm.py`, `test_infected_upload_is_refused` |
| 109 | eIDAS DigiD | covered | `test_formulier_login.py::test_digid_submission_has_the_inwoner_as_initiator` | mock IdP |
| 114 | eIDAS eHerkenning | covered | `test_formulier_login.py::test_eherkenning_submission_has_the_vestiging_as_initiator` | mock IdP |

## Formulier (lines 119-603)

`int/` = `tests/integration/`.

| line | scenario | class | test or target | note |
| --- | --- | --- | --- | --- |
| 127 | Form becomes a ZAC zaak, formulierdata in zaakdata | covered | `int/test_productaanvraag.py::test_new_form_becomes_a_zac_zaak` | zaakdata holds the submitted values |
| 133 | ZAC ontvangstbevestiging with zaaknummer | covered | `int/test_productaanvraag_bevestiging.py::test_zac_mails_the_initiator_an_ontvangstbevestiging` | |
| 140 | DigiD: initiator in ZAC | covered | `int/test_formulier_login.py::test_digid_submission_has_the_inwoner_as_initiator` | route zgw and productaanvraag |
| 145 | On behalf of a company (KvK, vestiging, RSIN) | covered | `int/test_formulier_login.py::test_eherkenning_submission_has_the_vestiging_as_initiator` | route zgw and productaanvraag (strict xfail podiumd-chart-42 where Objecten's schema has oneOf); RSIN not checked |
| 151 | Zaaktype matches the form | covered | `int/test_formulier_zaak.py::test_submission_creates_a_zaak_with_the_form_pdf` | |
| 156 | Toelichting from form data | covered | `int/test_productaanvraag.py::test_new_form_becomes_a_zac_zaak` | form variable into toelichting |
| 161 | Anonymous zaak with NAW | covered | `int/test_formulier_zaak.py::test_submission_creates_a_zaak_with_the_form_pdf` | |
| 168 | PDF download | covered | same | |
| 174 | E-mail registration | covered | `int/test_formulier_mail.py::test_email_registration_mails_the_submission` | |
| 182 | Data passed to ZAC | covered | `int/test_productaanvraag.py::test_productaanvraag_zaak_takes_the_details_and_documents`, `::test_new_form_becomes_a_zac_zaak` | dates and vertrouwelijkheid on the BPMN zaak; status on the CMMN zaak (the BPMN test process sets none) |
| 191, 197 | Co-signer named, mailed | covered | `int/test_formulier_medeondertekening.py::test_cosigned_form_is_registered` | |
| 203 | ZAC zaak only after co-signing | covered | same | route e-mail and productaanvraag |
| 211 | Form PDF on the ZAC zaak | covered | `int/test_productaanvraag.py::test_form_pdf_and_bijlage_become_documents_of_the_zaak` | |
| 217 | Form PDF for the burger | covered | `int/test_formulier_zaak.py::test_submission_creates_a_zaak_with_the_form_pdf` | |
| 223 | PDF content correct | covered | same | filled-in values in the PDF text (`pdf.pdf_text`); readability is visual |
| 231 | Upload becomes a ZAC document | covered | `int/test_productaanvraag.py::test_form_pdf_and_bijlage_become_documents_of_the_zaak` | |
| 239, 246 | Assignment flow, corrected in ZAC | covered | `test_productaanvraag_zaak_takes_the_details_and_documents`, `zac/test_zac_toekennen.py::test_zaak_is_assigned_to_a_group_and_behandelaar` | |
| 254 | Form without payment | covered | `int/test_formulier_zaak.py::test_submission_creates_a_zaak_with_the_form_pdf` | |
| 259 | Payment option | covered | `int/test_formulier_betaling.py::test_form_asks_for_a_payment` | mock provider |
| 264 | Unpaid form not in ZAC | covered | `int/test_formulier_betaling.py::test_unpaid_form_leaves_no_zaak` | route productaanvraag passes; route zgw strict xfail open-formulieren-5 |
| 270-317 | Cancelled, status visible, Ogone statuses | covered | `int/test_formulier_betaling.py` (`test_unpaid_form_tells_the_inwoner_and_registers_nothing`, `test_zaak_of_a_paid_form_is_marked_paid`, `test_uncertain_payment_registers_once_the_provider_confirms_it`, `test_paid_form_registers_a_zaak`) | mock; the sheet drops the Ogone statuses |
| 326, 339 | Location as line, polygon | covered | `int/test_productaanvraag.py::test_line_or_polygon_from_a_form_becomes_the_zaak_location` | strict xfail podiumd-chart-59: the objecttype allows only a Point (Objecten 400), ZAC takes only a Point |
| 333 | Location as point | covered | `int/test_productaanvraag.py::test_new_form_becomes_a_zac_zaak` | map component mapped to the geometry |
| 346 | Location in the ZAC zaak | covered | `int/test_productaanvraag.py::test_productaanvraag_zaak_takes_the_details_and_documents` | |
| 387, 393 | OF mails an overview; e-mail registration | covered | `int/test_formulier_mail.py` | |
| 410-431 | Co-signing (eSuite tab, OF behaviour) | covered | `int/test_formulier_medeondertekening.py::test_cosigned_form_is_registered` | |
| 452 | PDF for the burger | covered | `int/test_formulier_zaak.py::test_submission_creates_a_zaak_with_the_form_pdf` | |
| 458 | PDF content | covered | same as 223 | |
| 488, 500, 518-545 | Worldline | covered | `int/test_formulier_betaling.py` | mock |
| 576 | Form data deleted after registration | covered | `int/test_formulier_opschonen.py::test_registered_submission_is_removed_after_the_limit` | |
| 584 | Variabelenkoppelingen | covered | `int/test_formulier_wijzigen.py::test_changed_form_registers_the_new_field` | |
| 599 | Mail registration without eSuite/ZAC | covered | `int/test_formulier_mail.py::test_email_registration_mails_the_submission` | |
| 355-561 (eSuite), 570, 592 | | not feasible | - | see table above |

## Portaal (lines 604-1173)

`oi/` = `tests/component/openinwoner/`, `int/` = `tests/integration/`.

| line | scenario | class | test or target | note |
| --- | --- | --- | --- | --- |
| 614, 960 | DigiD, eHerkenning login | covered | `oi/test_portaal_login.py::test_login_through_the_keycloak_mock_starts_a_session` | mock |
| 620 | Portal version | covered | `oi/test_portaal_deployment.py::test_admin_shows_the_deployed_version` | the admin footer names the image's version; `deployed_release` shared with `zac/test_zac_versie.py` |
| 625, 766 | E-mail in profile, Open Klant | covered | `oi/test_portaal_inwoner.py::test_profile_contact_details_reach_open_klant` | |
| 635 | Homepage after login | covered | `oi/test_portaal_login.py::test_login_through_the_keycloak_mock_starts_a_session` | |
| 640 | Other DigiD, no data mix | covered | `oi/test_portaal_inwoner.py::test_second_inwoner_sees_own_profile` | own e-mail address, not the first inwoner's (the profile shows no BSN) |
| 646 | Unknown inwoner gets a profile in Open Klant | covered | `oi/test_portaal_login.py::test_second_login_reuses_the_account[digid]` | account deleted first, one partij after the login; the partij stays (Open Inwoner caches its uuid) |
| 652 | E-mail verification | covered | `oi/test_portaal_login.py::test_new_inwoner_verifies_email_and_chooses_notifications` | destructive (tier chaos): switches verification on, then restores it; Dimpact's acceptance has it off |
| 660, 665, 675 | Open forms in the portal, resume | not feasible | - | Open Inwoner lists openstaande formulieren through the eSuite Formulieren API |
| 670 | Aanvraagformulier leads to a zaak | covered | `int/test_formulier_login.py::test_digid_submission_has_the_inwoner_as_initiator` | |
| 683 | Open and closed zaken | covered | `int/test_portaal_zaken.py::test_open_and_closed_zaken_are_in_mijn_zaken[inwoner]` | |
| 688 | ZAC zaken shown | covered | `int/test_portaal_zaken.py::test_zaak_started_in_zac_shows_in_mijn_zaken` | |
| 698, 703 | Upload, EICAR | covered | `int/test_portaal_zaken.py::test_uploaded_document_reaches_the_zaak`, `::test_infected_upload_is_refused` | |
| 715 | ZAC documents | covered | `int/test_portaal_zaken.py::test_zaak_document_can_be_downloaded` | |
| 725 | Status as in ZAC | covered | `int/test_portaal_zaken.py::test_zaak_shows_its_current_status` | |
| 730 | No information without right | covered | `int/test_portaal_zichtbaarheid.py::test_mijn_zaken_lists_only_zaken_the_inwoner_may_see` | |
| 736, 1017 | Gemachtigde | covered | `int/test_portaal_zaken.py::test_gemachtigde_sees_the_zaak_in_mijn_zaken` | |
| 742, 747 | Filter (desktop, phone) | covered | `int/test_portaal_zaken.py::test_open_and_closed_zaken_are_in_mijn_zaken[inwoner]`, `::test_inwoners_zaak_is_in_mijn_zaken` (phones) | the filter's values are its Dutch labels Lopende zaken and Afgeronde zaken; the phone view offers a Filters button |
| 755 | Profile shows BRP data | covered | `oi/test_portaal_inwoner.py::test_profile_shows_the_brp_data` | name and address of the BRP test person, Mijn profiel opened from the user menu |
| 778 | Phone in profile to Open Klant | covered | `oi/test_portaal_inwoner.py::test_profile_contact_details_reach_open_klant` | Open Klant gets +316... as 00316... |
| 789 | BRP NAW read-only | covered | `oi/test_portaal_inwoner.py::test_profile_can_be_edited` | the edit page has no name or address field |
| 806, 834 | Contact form, question becomes contactverzoek | covered | `int/test_portaal_openklant.py::test_question_shows_in_mijn_vragen` | |
| 811 | Menu item and heading | covered | `oi/test_portaal_inwoner.py::test_page_heading_matches_its_menu_item` | |
| 821 | Contact in ZAC | covered | `int/test_portaal_openklant.py::test_question_from_the_portal_shows_in_zac` | |
| 840 | Question about a zaak | covered | `int/test_portaal_zaken.py::test_question_about_a_zaak_reaches_open_klant` | |
| 846 | Question about a zaak in ZAC | covered | `int/test_portaal_openklant.py::test_question_from_the_portal_shows_in_zac[zaak]` | |
| 852, 858 | Click-through, listed on the zaak page | covered | `int/test_portaal_zaken.py::test_question_about_a_zaak_reaches_open_klant` | |
| 863, 1063 | Anonymous question | covered | `int/test_portaal_openklant.py::test_anonymous_question_reaches_open_klant` | |
| 876 | More than 25 contactmomenten | covered | `int/test_portaal_openklant.py::test_mijn_vragen_shows_more_than_one_page_of_questions` | |
| 883-898 | Notifications status, document, source, both | covered | `int/test_portaal_notificaties.py` | |
| 904 | Preference at registration | covered | `oi/test_portaal_login.py::test_new_inwoner_verifies_email_and_chooses_notifications` | as 652, with the channel choice switched on |
| 910 | Preference in profile | covered | `oi/test_portaal_inwoner.py::test_notification_setting_is_saved` | |
| 922 | Preference off, no mail | covered | `int/test_portaal_notificaties.py::test_portal_does_not_mail_a_status_it_does_not_report[voorkeur]` | |
| 934 | Historic contactmomenten | covered | `int/test_portaal_openklant.py::test_question_answered_in_ita_shows_as_answered` | |
| 941, 948 | KvK, vestiging | covered | `int/test_portaal_zaken.py::test_gemachtigde_sees_the_zaak_in_mijn_zaken[bedrijf]` | listed by kvkNummer and vestigingsNummer |
| 965 | Bedrijf: open and closed zaken | covered | `int/test_portaal_zaken.py::test_open_and_closed_zaken_are_in_mijn_zaken[bedrijf]` | strict xfail open-inwoner-2 (the Mijn zaken search) |
| 970 | Bedrijf: ZAC zaken | covered | `int/test_portaal_zaken.py::test_zaak_started_in_zac_shows_in_mijn_zaken[bedrijf]` | |
| 980, 996 | Bedrijf upload, documents | covered | `int/test_portaal_zaken.py::test_uploaded_document_reaches_the_zaak[bedrijf]`, `::test_zaak_document_can_be_downloaded[bedrijf]` | strict xfail open-inwoner-2 |
| 985, 1006 | Bedrijf EICAR, status | covered | `int/test_portaal_zaken.py` `[bedrijf]` | strict xfail open-inwoner-2 |
| 1011 | Bedrijf: no information without right | covered | `int/test_portaal_zichtbaarheid.py::test_mijn_zaken_lists_only_zaken_the_inwoner_may_see[bedrijf]` | strict xfail open-inwoner-2 (the Mijn zaken search) |
| 1022, 1027 | Bedrijf filter | covered | `int/test_portaal_zaken.py::test_open_and_closed_zaken_are_in_mijn_zaken[bedrijf]` | strict xfail open-inwoner-2 (the Mijn zaken search); the phone view is the inwoner's template (747), not 'niet beschikbaar' as the sheet says |
| 1035 | Bedrijf question | covered | `int/test_portaal_openklant.py::test_company_question_reaches_open_klant` | |
| 1040-1057 | Bedrijf question about a zaak, click-through | covered | `int/test_portaal_zaken.py::test_question_about_a_zaak_reaches_open_klant[bedrijf]` | strict xfail open-inwoner-2 |
| 1075 | Bedrijf more than 25 | covered | `int/test_portaal_openklant.py::test_mijn_vragen_shows_more_than_one_page_of_questions[bedrijf]` | |
| 1083, 1089, 1100 | Bedrijfsprofiel handelsnaam, KvK, vestigingsnaam | covered | `oi/test_portaal_inwoner.py::test_company_profile_shows_kvk_names` | |
| 1094 | Vestigingsnummer | covered | same | |
| 1108, 1113 | Samenwerking | covered | `int/test_portaal_samenwerken.py::test_begeleider_starts_a_samenwerking` | |
| 1120, 1147 | Search on zaaknummer | covered | `int/test_portaal_zaken.py::test_search_on_a_zaaknummer_opens_the_zaak` | klantcontacten are not indexed |
| 1125 | Search products | covered | `oi/test_portaal_zoeken.py::test_search_finds_a_product` | |
| 1130 | Search onderwerpen | covered | `oi/test_portaal_zoeken.py::test_search_finds_a_product[onderwerp]` | strict xfail open-inwoner-9: the search leaves out onderwerp names |
| 1136, 1141, 1153, 1159, 1164 | Feedback, filter, suggestions, switched off | covered | `oi/test_portaal_zoeken.py` | |

## Open Inwoner 2.5.0 (lines 1176-1370)

| line | scenario | class | test or target | note |
| --- | --- | --- | --- | --- |
| 1184 | D1 admin menu groups | covered | `oi/test_portaal_beheer.py::test_admin_menu_has_the_groups` | the six groups in order; subgroups under Gebruikers & Authenticatie, Modules and Beheer; "all known parts" not checked |
| 1189 | D2 notification records with UUID | covered | `int/test_portaal_notificaties.py::test_portal_and_omc_both_inform` | |
| 1194 | D3 setup_configuration from YAML | covered | `oi/test_portaal_deployment.py::test_setup_configuration_takes_the_yaml_and_ignores_old_variables` | `--validate-only` in the web pod with SITE_CONFIG_ENABLE and ZGW_CONFIG_ENABLE set |
| 1199 | D4 Open Klant api_key | covered | `oi/test_portaal_inwoner.py::test_mijn_vragen_answers` | auth_type and header_key via snippet |
| 1204 | D5 javascript:/ftp: links removed by migration | not feasible | - | needs pre-upgrade data |
| 1209 | D6 contrast | covered | `platform/test_toegankelijkheid.py::test_page_has_no_critical_wcag_violation[openinwoner]` | |
| 1214, 1246, 1261 | D7, F6, F9 user menu and side navigation | covered | `oi/test_portaal_inwoner.py::test_user_menu_and_side_navigation`; F9's registration and e-mail verification pages: `oi/test_portaal_login.py::test_new_inwoner_verifies_email_and_chooses_notifications` | bootstrap's redirect page Mijn Contactmomenten (reverse_id mijn-vragen); F9's logout, KvK vestiging choice and mobile menu not checked |
| 1221 | F1 answer on another kanaal | covered | `int/test_portaal_openklant.py::test_question_answered_in_ita_shows_as_answered` | |
| 1226, 1231 | F2 several answers, F3 afgehandeld after all taken | covered | same | |
| 1236 | F4 answer on question and zaak shown once | covered | `int/test_portaal_zaken.py::test_question_about_a_zaak_reaches_open_klant` | |
| 1241 | F5 message on partly failed answers | covered | `int/test_portaal_openklant.py::test_mijn_vragen_warns_when_replies_are_missing` | destructive: reply lookup limited to one worker for 1 s |
| 1251 | F7 show cases from date everywhere | covered | `int/test_portaal_zichtbaarheid.py::test_mijn_zaken_lists_only_zaken_the_inwoner_may_see` | search and direct link; notifications not checked |
| 1256 | F8 delete unpublished CMS version | covered | `oi/test_portaal_beheer.py::test_unpublished_page_version_can_be_discarded` | throwaway page; the draft is discarded through the admin's discard form |
| 1271, 1358 | F11 config checks, B10 fetch_cases | covered | `oi/test_portaal_beheer.py::test_configuration_checks_pass` | run in a Django shell as the admin runs them: podiumd leaves `settings.enableInteractiveChecks` (ENABLE_INTERACTIVE_CHECKS) off, so the admin lists no checks; the userfeed check from the user admin not checked |
| 1281 | F13 zaaktypeconfig search on statustype | covered | `oi/test_portaal_beheer.py::test_zaaktype_configurations_are_found_by_a_statustype` | |
| 1286 | F14 notification record outcome | covered | `int/test_portaal_notificaties.py::test_portal_and_omc_both_inform` | outcome only; payload search, is_valid and retention are admin checks (plan 6) |
| 1291 | F15 beat sentinel | covered | `oi/test_portaal_deployment.py::test_beat_publishes_the_sentinel_every_minute` | crontab every minute and beat's liveness file under 90 s old; the Docker Compose healthcheck does not apply (podiumd's `beat.livenessProbe` is off by default) |
| 1301 | F17 upgrade-check | covered | `oi/test_portaal_deployment.py::test_upgrade_check_records_the_running_version` | the image tag's version, recorded for each running web pod |
| 1313 | B1 uwsgi lazy-apps, no segfaults | covered | `oi/test_portaal_deployment.py::test_web_server_has_no_segfaults`, `::test_web_server_runs_with_lazy_apps` | lazy-apps skips on minikube: podiumd-minikube starts /start.sh without `--lazy-apps` (`fork_open_inwoner_workers`) |
| 1318 | B2 loading indicator on timeout | covered | `int/test_portaal_zaken.py::test_stalled_zaken_list_ends_with_an_error` | the Mijn zaken list request stalls (`page.route`); the page's 90 s XHR timeout is shortened to 3 s |
| 1323 | B3 pdf/docx/png in samenwerking | covered | `int/test_portaal_samenwerken.py::test_begeleider_starts_a_samenwerking` | |
| 1328 | B4 upload choice without catalogus URL | covered | `int/test_portaal_zaken.py::test_uploaded_document_reaches_the_zaak` | |
| 1333 | B5 inbox breadcrumb | covered | `oi/test_portaal_inwoner.py::test_page_heading_matches_its_menu_item[inbox]` | Dimpact's acceptance has no inbox page: the test adds one and removes it |
| 1348 | B8 page 2 after reload | covered | `int/test_portaal_zaken.py::test_open_and_closed_zaken_are_in_mijn_zaken` | |
| 1368 | B12 upload API error in the log | covered | `int/test_portaal_zaken.py::test_refused_upload_logs_the_api_error` | a file name over 200 characters: the Documenten API refuses the titel with 400 |
| 1266, 1276, 1296, 1306, 1338, 1343, 1353, 1363 | F10, F12, F16, F18, B6, B7, B9, B11 | not feasible | - | see table above |

## Contact (KISS) (lines 1373-1781)

| line | scenario | class | test or target | note |
| --- | --- | --- | --- | --- |
| 1381 | Contact starts | covered | `kiss/test_kcc_session.py::test_kiss_renders_for_the_kcc_user` | |
| 1392 | KCC role | covered | `kiss/test_kcc_session.py::test_kcc_user_is_a_klantcontactmedewerker` | |
| 1397 | Beheerder role | covered | `kiss/test_kiss_beheer.py::test_beheerder_adds_changes_and_deletes` | |
| 1402 | Kennisbank role: search only | covered | `kiss/test_kcc_session.py::test_kennisbank_user_may_only_search` | bootstrap user with only the realm's KISS client role Kennisbank |
| 1409-1430 | Person search | covered | `kiss/test_kiss_zoeken.py::test_person_search` | |
| 1437, 1539 | Contactmomenten of an inwoner | covered | `kiss/test_kcc_session.py::test_contactmoment_for_a_klant_is_listed_for_that_klant[persoon]` | |
| 1444 | Contactverzoeken of an inwoner | covered | `int/test_kiss_contactverzoek.py::test_contactverzoek_for_a_klant_is_listed_for_that_klant[persoon]` | |
| 1453-1472 | Company search | covered | `kiss/test_kiss_zoeken.py::test_company_search`, `::test_company_of_each_rechtsvorm` | |
| 1478, 1545 | Contactmomenten of a company | covered | `kiss/test_kcc_session.py::test_contactmoment_for_a_klant_is_listed_for_that_klant[organisatie]` | |
| 1484, 1557 | Contactverzoeken of a company | covered | `int/test_kiss_contactverzoek.py::test_contactverzoek_for_a_klant_is_listed_for_that_klant[organisatie]` | |
| 1492, 1498 | VAC, Kennisbank | covered | `int/test_kiss_kennis.py::test_object_is_found_in_kiss_search` | |
| 1504 | Indexed website | covered | `int/test_kiss_website.py::test_crawled_website_is_found_in_kiss_search` | |
| 1524 | Zaak by zaaknummer | covered | `int/test_klantcontact_zaak.py::test_kcc_finds_a_zaak_in_kiss_by_its_zaaknummer` | |
| 1531 | Download a zaak document | covered | same | through KISS's Documenten tab |
| 1551 | Contactmoment on a zaak | covered | `int/test_klantcontact_zaak.py::test_contactmoment_on_a_zaak_in_kiss_is_listed_for_the_zaak` | |
| 1579, 1585 | Kanaal | covered | `kiss/test_kcc_session.py::test_klantcontact_keeps_the_kanaal_chosen_in_kiss` | |
| 1593, 1603 | Afdeling, groep | covered | `int/test_kiss_contactverzoek.py::test_contactverzoek_from_kiss_is_found_by_the_klants_adres` | |
| 1598 | Person within an afdeling | covered | `int/test_kiss_contactverzoek.py::test_contactverzoek_to_a_medewerker_from_the_smoelenboek[afdeling]` | medewerker and afdeling are the internetaak's actoren; KISS finds it by the klant's address |
| 1608 | Person within a groep | covered | same | |
| 1618 | Medewerker with two afdelingen | covered | same | found within each afdeling; the second one is assigned |
| 1776 | Contactverzoek on a ZAC zaak, in ITA and Contact | covered | `int/test_kiss_contactverzoek.py::test_contactverzoek_from_kiss_shows_in_full_in_ita` | zaak onderwerpobject; ITA shows the zaak, KISS lists it with the zaak |
| 1386, 1510, 1516, 1565, 1571, 1613, 1625, 1631, 1641, 1649-1770 | | not feasible | - | see table above |

## ITA (lines 1784-1941)

| line | scenario | class | test or target | note |
| --- | --- | --- | --- | --- |
| 1792, 1814 | Forward to a medewerker, mail | covered | `ita/test_ita_doorsturen.py::test_forward_to_a_medewerker_mails_one_party` | |
| 1797, 1802 | Forward to afdeling, groep | covered | `ita/test_ita_doorsturen.py::test_forwarded_internetaak_is_assigned_to_the_afdeling_or_groep` | |
| 1809 | Toewijzen aan jezelf, no mail | covered | `ita/test_ita_herinnering.py::test_new_contactverzoek_is_mailed_to_its_actor` | the poller mails the medewerker nothing |
| 1821, 1828 | Contactmoment gelukt, niet gelukt | covered | `ita/test_ita_internetaken.py::test_answering_an_internetaak_registers_a_klantcontact` | |
| 1835 | Close, Mijn historie | covered | `ita/test_ita_afsluiten.py::test_closing_a_contactverzoek_moves_it_to_mijn_historie` | |
| 1842-1857 | Logboek: empty, contactmoment, forward, notitie | covered | `ita/test_ita_zaak.py::test_logboek_lists_each_action` | ITA refuses a forward it cannot mail about, so the test requires mailpit |
| 1862 | Logboek on closing | covered | same | |
| 1869-1897 | Tabs | covered | `ita/test_ita_beheer.py`, `ita/test_ita_afsluiten.py`, `ita/test_ita_internetaken.py` | |
| 1904, 1910 | Portal contactverzoek in ITA, closed | covered | `int/test_portaal_openklant.py::test_question_answered_in_ita_shows_as_answered` | |
| 1917 | Not closed | covered | same | Mijn vragen shows Beantwoord; the taak stays te_verwerken |
| 1926 | From Contact in full | covered | `int/test_kiss_contactverzoek.py::test_contactverzoek_from_kiss_shows_in_full_in_ita` | |
| 1931, 1938 | ITA answer in Contact | covered | `int/test_kiss_contactverzoek.py::test_contactverzoek_for_a_klant_is_listed_for_that_klant` | the contactverzoek also goes to the KCC groep, so ITA may answer it |

## ZAC (lines 1944-2330)

`zac/` = `tests/component/zac/`.

| line | scenario | class | test or target | note |
| --- | --- | --- | --- | --- |
| 1958, 1964 | Login, logout | covered | `zac/test_zac_login.py` | |
| 1978-2022 | New zaak, zaaktype, initiator, startdatum, BAG | covered | `zac/test_zac_zaak.py`, `zac/test_zac_klanten.py`, `zac/test_zac_bedrijven.py`, `zac/test_zac_bag.py` | |
| 2027, 2038 | Groep and behandelaar prefilled from the ZAP | covered | `zac/test_zac_zaak_aanmaken.py::test_zaak_aanmaken_screen_sends_what_the_behandelaar_chose` | browser |
| 2033, 2044, 2093 | Change groep, behandelaar | covered | `zac/test_zac_toekennen.py::test_zaak_is_assigned_to_a_group_and_behandelaar` | |
| 2050 | Behandelaar cleared, groep required | covered | `zac/test_zac_toekennen.py::test_zaak_bewerken_without_a_behandelaar_releases_it` | ZAC 5.13.0 does not refuse Zaak bewerken without groep (200), it keeps groep and behandelaar |
| 2055, 2070 | Communicatiekanaal, toelichting | covered | `zac/test_zac_zaak.py::test_new_zaak_keeps_the_chosen_fields` | |
| 2060 | Vertrouwelijkheid from the zaaktype | covered | `zac/test_zac_zaak.py::test_new_zaak_dates_come_from_the_zaaktype` | |
| 2065 | Omschrijving required | covered | `zac/test_zac_zaakgegevens.py::test_new_zaak_with_invalid_gegevens_is_refused` | strict xfail zac-63: only the UI requires it, the REST API starts the zaak |
| 2075 | Status Intake after creation | covered | `zac/test_zac_zaak.py::test_new_zaak_keeps_the_chosen_fields` | |
| 2080 | Indicaties | covered | `zac/test_zac_klanten.py::test_person_shows_the_brp_indicaties` | |
| 2088 | Reden required on toekennen | covered | `zac/test_zac_toekennen.py::test_zaak_is_assigned_to_a_group_and_behandelaar` | Zaak bewerken, which the UI uses, refuses an empty reden (400) |
| 2098, 2104 | Zaakgegevens with reden, historie | covered | `zac/test_zac_zaak.py`, `zac/test_zac_afhandelen.py` | |
| 2111-2121 | Notities | covered | `zac/test_zac_notities.py` | |
| 2128, 2133 | Aanvullende informatie | covered | `zac/test_zac_taak_mail.py`, `zac/test_zac_taken.py` | |
| 2140 | Mail | covered | `zac/test_zac_mail.py` | |
| 2155, 2161 | Document upload prefills, another document | covered | `zac/test_zac_document_uploads.py::test_document_toevoegen_screen_fills_in_defaults_and_adds_another` | browser |
| 2166-2198 | Verzenden, intake, opschorten, hervatten, verlengen, afbreken | covered | `zac/test_zac_zaak.py`, `zac/test_zac_afhandelen.py`, `zac/test_zac_taken.py` | |
| 2205-2233 | Taken, betrokkenen, BAG, locatie | covered | `zac/test_zac_taken.py`, `zac/test_zac_klanten.py`, `zac/test_zac_bag.py` | |
| 2238 | Locatie wijzigen | covered | `zac/test_zac_bag.py::test_locatie_is_set_kept_and_removed_with_a_reden` | second point |
| 2243-2254 | Locatie ontkoppelen, relaties | covered | `zac/test_zac_bag.py`, `zac/test_zac_relaties.py` | |
| 2261 | Edit in Word, Excel, PowerPoint | covered | `zac/test_zac_zaak.py::test_word_saves_an_edited_document_as_a_new_version` | .docx, .xlsx, .pptx |
| 2266, 2271 | Document ontkoppelen, verwijderen | covered | `zac/test_zac_documenten.py` | |
| 2278-2289 | Afhandelen, heropenen | covered | `zac/test_zac_afhandelen.py` | |
| 2296 | Closed zaak in the afgehandelde zaken list | covered | `zac/test_zac_afhandelen.py::test_afhandelen_closes_the_zaak_with_its_resultaat` | |
| 2301, 2306 | Filter, assign to myself | covered | `zac/test_zac_zoeken.py`, `zac/test_zac_toekennen.py` | |
| 2313-2325 | Form, portal zaken, portal contactverzoek | covered | `int/test_productaanvraag.py`, `int/test_portaal_zaken.py`, `int/test_portaal_openklant.py` | |
| 1952, 1971, 2144, 2149 | | not feasible | - | see table above |

## ABC: Open Archiefbeheer (lines 2333-2576)

`oab/` = `tests/component/openarchiefbeheer/`. 38 of 42 are covered by `oab/test_vernietigingslijst.py` and `oab/test_vernietiging.py`.

| line | scenario | class | test or target | note |
| --- | --- | --- | --- | --- |
| 2374 | Co-reviewer gets a notification | covered | `oab/test_vernietiging.py::test_reviewer_and_record_manager_get_their_mails` | the sheet's nok (DRT-589) does not show: the reviewer assigns a co-reviewer, who gets the mail |
| 2416 | Record manager agrees to some reviewer proposals | covered | `oab/test_vernietigingslijst.py::test_record_manager_takes_the_proposals_over` | |
| 2448 | Record manager agrees to all archivist proposals | covered | `oab/test_vernietigingslijst.py::test_record_manager_takes_archivist_proposals_over` | the sheet's nok (DRT-588) does not show on minikube |
| 2573 | Zaaknummer opens the zaak in ZAC | covered | `oab/test_vernietigingslijst.py::test_record_manager_creates_a_list_in_the_ui` | link from `OAB_ZAAK_URL_TEMPLATE`; ZAC finds the zaak by its identificatie |
| 2352 | Selection traceable | not feasible | - | not in Open Archiefbeheer 2.0.0 |
| 2500 | Co-reviewer niet akkoord | covered | `oab/test_vernietigingslijst.py::test_coreviewer_feedback_reaches_the_reviewer` | Open Archiefbeheer refuses a co-reviewer decision; the sheet expects otherwise |

## Office Add-in (lines 2579-2633)

| line | scenario | class | test or target | note |
| --- | --- | --- | --- | --- |
| 2587, 2597, 2602, 2614-2631 | Outlook mail and attachment, Word, Excel, metadata | covered | `zgw_office_addin/test_office_addin.py::test_user_stores_a_document_on_a_zaak` | backend path; the Office clients are not tested |
| 2592 | Vertrouwelijkheid values as in ZAC | covered | `zgw_office_addin/test_office_addin.py::test_user_stores_several_documents_at_once` | the form's choices are the eight ZGW values; each is stored |
| 2607 | Several files at once | covered | same | eight concurrent uploads |

## FB (lines 2636-2729)

| line | scenario | class | test or target | note |
| --- | --- | --- | --- | --- |
| 2652 | Username/password login | covered | `zac/test_zac_login.py::test_login_shows_the_dashboard` | |
| 2657 | Password policy | covered | `keycloak/test_realm.py::test_realm_enforces_its_password_policy` | |
| 2662, 2667 | One login, logout | covered | `int/test_sso.py` | |
| 2678, 2683 | New form to ZAC, form edited | covered | `int/test_productaanvraag.py`, `int/test_formulier_wijzigen.py` | |
| 2687, 2692, 2697 | Zaaktype versions, new zaaktype in ZAC, delete | covered | `openzaak/test_catalogi.py`, `zac/test_zac_catalogus.py` | |
| 2716-2726 | ZAP carried over, new groep, old zaken unchanged | covered | `zac/test_zac_zaakafhandelparameters.py::test_new_zaaktype_version_keeps_the_zaakafhandelparameters` | |
| 2643, 2647, 2673, 2704, 2709 | | not feasible | - | AD, eSuite, upgrade snapshot |

## Continuïteit - Connectiviteit (lines 2732-3118)

`cont` = `int/test_continuiteit.py`. All 58 are `@todo` in the sheet.

| line | scenario | class | test or target | note |
| --- | --- | --- | --- | --- |
| 2740-2843 | Formulier, Portaal, Contact, ZAC stopped and restarted | covered | `cont::test_stopped_component_harms_no_other` | |
| 2746, 2779, 2805, 2831 | Monitoring shows the stopped component | covered | same | Prometheus available replicas 0; checked only where Prometheus collects kube-state-metrics (off on minikube and ExternalsPodiumD) |
| 2851 | Open Zaak down: form becomes a zaak later | covered | `cont::test_form_sent_during_an_outage_becomes_a_zaak_later[openzaak]` | Open Formulieren retries the registration every 5 minutes; the inwoner gets the usual confirmation with Open Formulieren's own reference (OF-...), which becomes the zaak's identificatie, not the message the sheet expects |
| 2857, 2863, 2875 | Open Zaak down: OF, portal, ZAC | covered | `cont::test_without_open_zaak_the_apps_say_so` | |
| 2869, 2881 | Open Zaak down: KISS lookup, ZAC writes | covered | same | KISS zaak lookup fails, ZAC refuses a change to a zaak; contactverzoeken (breng) go to Open Klant, not checked |
| 2889 | Open Klant down: anonymous zaak | covered | `cont::test_forms_become_zaken_without_open_klant_or_open_notificaties[openklant]` | the test form has no prefill |
| 2896 | Open Klant down: OF | covered | same | |
| 2902 | Open Klant down: portal login and pages | covered | `cont::test_without_open_klant_the_inwoner_logs_in_to_the_portal` | a contactverzoek is not checked: Open Inwoner keeps questions in Open Klant |
| 2908 | Open Klant down: KISS finds a zaak | covered | `cont::test_kiss_refuses_a_contactmoment_while_open_klant_is_down` | |
| 2914 | Open Klant down: ZAC | covered | `cont::test_without_open_klant_a_zaak_with_a_person_cannot_be_opened` | |
| 2922 | Open Notificaties down: form becomes a zaak | covered | `cont::test_forms_become_zaken_without_open_klant_or_open_notificaties[opennotificaties]` | |
| 2928-2940 | Open Notificaties down: OF, portal, Contact | covered | same, `int/test_continuiteit_belasting.py::test_no_notificatie_is_lost_while_the_notifier_is_down` | |
| 2946 | Open Notificaties down: ZAC catches up | covered | `int/test_continuiteit_belasting.py::test_no_notificatie_is_lost_while_the_notifier_is_down` | |
| 2954, 2961 | Objecten down: forms | covered | `cont::test_without_objecten_forms_portal_kiss_and_zac_work` | the test forms have no field that searches Objecten; a productaanvraag sent while Objecten is down becomes a ZAC zaak after Open Formulieren's retry: `cont::test_form_sent_during_an_outage_becomes_a_zaak_later[objecten]` |
| 2968-2982 | Objecten down: portal, Contact, ZAC | covered | same | |
| 3011, 3017 | BAG down: ZAC, form | covered | `cont::test_frankgateway_outage_does_not_cascade` | BAG through the stopped Frank!Gateway outway: ZAC's BAG lookup fails, a zaak without BAG object and a form without location field work |
| 3089 | Payment provider down | covered | `int/test_formulier_betaling.py::test_unpaid_form_tells_the_inwoner_and_registers_nothing` | the sheet expects a zaak; Open Formulieren registers none |
| 3095-3113 | Mail down: ZAC, OF, portal, ITA | covered | `cont` mail outage tests | strict xfails zac-3, open-formulieren-2, ita-1 |
| others | | not feasible | - | see table above |

## Integratieteam (lines 3119-3231)

| line | scenario | class | test or target | note |
| --- | --- | --- | --- | --- |
| 3127-3149 | BRP, BAG, PDOK, NHR, KvK | covered | `basisregistraties/`, `openformulieren/test_formulier_api.py` | mocks and test upstreams |
| 3154, 3160 | Signicat DigiD, eHerkenning | covered | `int/test_formulier_login.py` | mock broker |
| 3165, 3171 | Ogone, mail | covered | `int/test_formulier_betaling.py`, `int/test_formulier_mail.py` | |
| 3177 | SmartDocuments | covered | `zac/test_zac_smartdocuments.py::test_smartdocuments_koppeling_off_makes_no_document` | the koppeling off, strict xfail zac-53; SmartDocuments itself is off on every estate |
| 3184-3194 | Grafana RED | covered | `smoke/test_metrics.py::test_every_component_reports_rate_errors_and_duration` | request, status code and duration series per component; Django apps skipped where OpenTelemetry is off (minikube) |
| 3201 | No unexpected errors in the logs | covered | `smoke/test_metrics.py::test_logs_have_no_unexpected_errors` | Loki, last hour, `KNOWN_ERRORS`; fails on minikube 2026-12-02 (Open Archiefbeheer nginx, Grafana provisioning, ClamAV exporter) |
| 3206 | eSuite logging | not feasible | - | |
| 3213 | Admin not reachable from the internet | covered | `platform/test_public_surface.py::test_admin_route_applies_the_ip_allowlist`, `::test_admin_refuses_an_address_outside_the_allowlist` | the edge's route of each admin applies the profile's SnippetsFilter (`admin_allowlist_filter`); the refusal from an EER address outside the allowlist, sent as `X-Forwarded-For` from a pod to the edge (`admin_probe_address`); both skip where the profile sets neither |
| 3222, 3228 | Blacklisted upload, Formulier and Portaal | covered | `openformulieren/test_formulier_api.py`, `int/test_portaal_zaken.py` | |
