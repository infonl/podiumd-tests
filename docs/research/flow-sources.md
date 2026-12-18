# Flow descriptions and manuals as test sources

Researched 2026-12-01, read-only. Scope: the components' own descriptions of the productaanvraag and contactverzoek
flows and their user and beheer manuals, checked statement by statement against the suite (test docstrings,
scenarios and source markers). Only statements about behaviour of the deployed platform count; screen layout,
navigation and wording do not.

Sources, read through the GitHub API:

| Source | Repository, commit | Read |
| --- | --- | --- |
| ZAC productaanvraag flow | infonl/dimpact-zaakafhandelcomponent `0d571289` | `docs/solution-architecture/productRequestSupport.md` |
| ZAC manuals | same | `docs/manuals/ZAC-gebruikershandleiding`, `docs/manuals/inrichting-zaakafhandelcomponent` |
| KISS | klantinteractie-servicesysteem/KISS-frontend `ca1abdb8` | `docs/architectuur/Architectuur.md`, `docs/decision-record/contactverzoeken.md`, `docs/manual` |
| ITA | interne-taak-afhandeling/ITA `c75842a6` | `docs/decision-record/index.rst`, `docs/steering/TECH.md`, `docs/manual/index.rst` |
| Open Inwoner | maykinmedia/open-inwoner `08c35241` | `docs/beheerhandleiding/` 14_zaken, 09_klantensysteem, 05_inlog_koppelingen |
| Open Archiefbeheer | maykinmedia/open-archiefbeheer `242602ef` | `backend/docs/manual/index.rst` (Processtappen) and the pages it links |

The manuals describe main; minikube runs ZAC 5.13.0, ITA 3.3.4, KISS 3.2.2, Open Inwoner 2.5.1, Open Archiefbeheer
2.0.0 and Open Formulieren 4.0.10. Where code was read to settle a statement, it was the deployed version's tag.

## ZAC productaanvraag flow

Source marker: `upstream infonl/dimpact-zaakafhandelcomponent docs/solution-architecture/productRequestSupport.md`
(`zac.PRODUCTAANVRAAG_FLOW`), with the step number in the reason.

| Step | Statement | Test |
| --- | --- | --- |
| 1.1, 1.2 | Open Formulieren stores the form as PDF and each upload as a document in Open Zaak | `test_form_pdf_and_bijlage_become_documents_of_the_zaak` (new) |
| 1.3 | The form's data becomes a productaanvraag in Objecten, which notifies Open Notificaties | `test_new_form_becomes_a_zac_zaak`, `test_productaanvraag_becomes_a_zaak` |
| 1.3.1 | The DigiD BSN is stored in the productaanvraag | `test_omc.py` (`submit_digid_aanvraag`) |
| 2.1, claim | Of notifications at the same time one wins the claim; one zaak | `test_repeated_notifications_start_one_zaak` |
| 2.2 to 2.6 | ZAC links the productaanvraag, its PDF and its bijlagen to the new zaak | `test_productaanvraag_zaak_takes_the_details_and_documents`, `test_form_pdf_and_bijlage_become_documents_of_the_zaak` |
| 2.7 | BSN or KvK-nummer (and vestigingsnummer) become a rol; ZAC stores only the number and shows the company's naam from the KvK | `test_betrokkenen_of_a_productaanvraag_become_rollen` (extended: the KvK lookup), `test_company_betrokkene_at_vestiging_level_becomes_a_rol` |
| 2.8.1, 2.8.2 | A CMMN case or BPMN process is started | `test_productaanvraag_fouten.py` (CMMN), `handled_zaak` in `test_productaanvraag.py` (BPMN) |
| 2.8.3 | CMMN wins when both are mapped | `test_productaanvraagtype_is_unique_and_can_be_cleared` (extended): ZAC refuses to give a CMMN zaaktype the BPMN zaaktype's productaanvraagtype, so the case cannot be configured |
| 2.8 | ZAC finds the form's klantcontact in Open Klant and links it to the zaak | `test_aanvraagspecifieke_contactgegevens_are_on_the_zaak` (extended: the onderwerpobject in Open Klant) |
| 2.8 | CMMN: confirmation mail to the aanvraag's address, else the initiator's | `test_productaanvraag_bevestiging.py` |
| no mapping | An inbox productaanvraag, no zaak | `test_productaanvraag_inbox.py` |
| outage | A productaanvraag made while ZAC or Open Notificaties is down becomes a zaak | `test_productaanvraag_fouten.py` (chaos tier) |

For a CMMN zaak ZAC adds the rollen, documents and contactgegevens after it started the case (section "Handling
redelivered notifications"), so a test reads them only once they are there: `added_rollen`,
`zaak_with_contactgegevens`. `test_kvk_betrokkene_without_kvk_koppeling_still_starts_the_zaak` asserts that no rol
was added right after the case started; that assertion holds also before ZAC set up the zaak.

Not tested:

- The claim timeout (`PRODUCTAANVRAAG_CLAIM_TIMEOUT_MINUTES`, 10 minutes): needs ZAC stopped halfway through a
  handling.
- "On an error ZAC logs it and acknowledges the notification": a productaanvraag that makes the handling fail is not
  known; `test_document_of_another_informatieobjecttype_leaves_the_process_running` shows a bad document is no error.
- "Open Formulieren does not call Objecttypes": not observable without request logs.

## KISS and ITA: contactverzoek

Source marker for the decision records: `upstream interne-taak-afhandeling/ITA docs/decision-record/index.rst`.
KISS's statements (a contactverzoek is a klantcontact with an internetaak, contactgegevens on the betrokkene's
digitale adressen, actoren of soort medewerker or organisatorische eenheid, afdeling and groep as objecttypen, a
medewerker from the smoelenboek index) are covered by `test_kiss_contactverzoek.py` and
`tests/component/ita/` (see [kiss-ita-scenario-gaps.md](kiss-ita-scenario-gaps.md)). A question asked in Open
Inwoner is such a contactverzoek: KISS lists it on the inwoner's Contactverzoeken tab
(`test_question_answered_in_ita_shows_as_answered`, extended).

| ITA statement | Test |
| --- | --- |
| The poller mails each new contactverzoek to its actoren | `test_new_contactverzoek_is_mailed_to_its_actor` (new) |
| Each contactmoment is about the previous one: a chain from the contactverzoek's klantcontact | `test_answering_an_internetaak_registers_a_klantcontact` (extended) |
| Linking a zaak creates an onderwerpobject, a second replaces it | `test_zaak_is_linked_and_replaced_by_zaaknummer` |
| With two or more zaken linked, ITA refuses a new link | same test (extended) |
| A closed contactverzoek is verwerkt, off the open lists, still readable | `test_closing_a_contactverzoek_moves_it_to_mijn_historie`, `test_a_verwerkt_contactverzoek_is_read_only` |
| Beheer only with the beheerrol; kanalen are added, renamed and deleted | `test_beheerder_manages_kanalen`, `test_only_the_beheerder_lists_all_contactverzoeken` |
| Telefoonnummers labelled with their omschrijving, one e-mail address | `test_detail_falls_back_to_the_partijs_adressen` (e-mail only) |

Not tested: the first page of 100 internetaken per actor (needs over 100 contactverzoeken of one actor); without
kanalen a contactverzoek cannot be handled (needs every kanaal deleted on a shared environment); the kanalen order
in the detail screen (UI).

The two ITA documents disagree with the code of 3.3.4 (ita-6). The decision record says every assigned actor with a known
e-mail address gets the mail; `ActorEmailResolutionService` mails the medewerkers, and the afdelingen and groepen
only when no medewerker has an address (one party, as on forwarding; the test asserts that). It says the poller
runs once a minute and tracks the creation time; `TECH.md` and the chart say every 15 minutes, and `NieuweInternetakenNotifier` tracks
`toegewezenOp`: when forwarding sets a new `toegewezenOp` (verify), the new actoren are mailed again. The tests that assert that an
address got no mail share an xdist group with the tests that run the poller (`ita.POLLER_GROUP`).

## ZAC manuals

About 115 statements; most are covered by `tests/component/zac/`. Source marker for the user manual:
`upstream infonl/dimpact-zaakafhandelcomponent docs/manuals/ZAC-gebruikershandleiding` (`zac.MANUAL`), with the
section in the reason. Gaps closed:

| Manual section | Statement | Test |
| --- | --- | --- |
| Document verzenden | Only a definitief PDF without ontvangstdatum, not confidentieel or higher, is offered and accepted | `test_zac_zaak.py::test_sent_document_is_marked_verzonden` (extended) |
| Zaak heropenen | A heropende zaak offers no taken, no opschorten or verlengen; documents can still be added | `test_zac_afhandelen.py::test_heropend_zaak_loses_its_resultaat_and_can_be_closed_again` (extended) |
| Zoeken | `bbq + park` finds only results with both words | `test_zac_zoeken.py::test_text_search_for_two_words_finds_the_zaak_with_both` (new) |
| Zaakspecifieke autorisatie opheffen | Lifting removes the medewerkers with the reden in the historie; marking again does not restore them | `test_zac_zaakspecifiek.py::test_marked_zaak_is_reached_only_by_its_behandelaar` (extended) |
| Werken met een zaakspecifiek geautoriseerde zaak | A CMMN taak toegekend to a colleague gives access; that colleague cannot be detached while the taak is open, and can be after | `test_zac_zaakspecifiek.py::test_taak_of_a_marked_zaak_is_read_only_by_its_behandelaar` (extended) |
| Taakgegevens | A taak switched off in the zaakafhandelparameters is not offered | `test_zac_taken.py::test_switched_off_taak_is_not_offered_or_started` (new) |
| Inrichtingscheck | Reports two roltypen Initiator, Afgerond before the last statustype, only one part of zaakspecifieke autorisatie | `test_zac_catalogus.py::test_inrichtingscheck_reports_what_a_broken_zaaktype_lacks` (extended) |
| Procesmodel (inrichting manual) | Another CMMN model or BPMN process until the first zaak, fixed after it | `test_zac_bpmn_beheer.py::test_procesmodel_is_fixed_by_the_first_zaak` (new) |
| Mailtemplates (inrichting manual) | A mailtemplate a zaaktype links is not deleted (zac-60: ZAC answers 500) | `test_zac_mail.py::test_zaakafhandelparameters_choose_the_mailtemplate` (extended) |
| Zaakafhandelparameters (inrichting manual) | A streefdatum waarschuwingsvenster above 31 days is refused (zac-61: ZAC stores it) | `test_zac_zaakafhandelparameters.py::test_saved_zaakafhandelparameters_are_read_back` (extended) |
| Besluit vastleggen | A document of a type the besluittype does not allow is refused (Open Zaak; zac-62: the besluit stays) | `test_zac_besluiten.py::test_besluit_links_a_document_of_the_zaak` (extended) |
| Documenten | Selected documents download as one zip: `<zaak>/<inkomend or intern>/<naam>-<identificatie>` and a samenvatting | `test_zac_document_uploads.py::test_selected_documents_download_as_one_zip` (new) |
| BAG-objecten | Nummeraanduiding, pand, openbare ruimte and woonplaats are linked once, unlinked with a reden, and in the historie | `test_zac_bag.py::test_bag_object_is_linked_once_and_unlinked` (extended) |
| Intake afronden | Not offered while an Aanvullende informatie taak is open | `test_zac_taken.py::test_aanvullende_informatie_with_opschorten_suspends_once_until_hervatten` (extended) |
| Werk verdelen, vrijgeven | The reden is the toelichting in the zaak's historie | `test_zac_toekennen.py::test_zaken_from_the_list_are_assigned_and_released` (extended) |

ZAC 5.13.0's API differs from the manual where only the UI holds the rule; each is a known issue with a strict xfail:

- Zoeken (zac-58): ZAC escapes the search text (`ClientUtils.escapeQueryChars`), so `OR`, `NOT`, `!`, `*` and `?`
  are plain text; `AND` finds nothing, `+`, `&&`, `||` and `-` are dropped and the words joined with AND
  (`test_text_search_for_two_words_finds_the_zaak_with_both`).
- Zaak verlengen and opschorten (zac-56): ZAC extends and suspends a zaak of a zaaktype without verlenging or
  opschorting (`verlengingMogelijk`, `opschortingEnAanhoudingMogelijk` false); only the UI hides the actions
  (`test_zaaktype_without_servicenorm_gives_no_streefdatum`).
- Mailtemplates (zac-60): ZAC deletes a linked mailtemplate without a check; the database foreign key refuses it and
  ZAC answers 500 instead of a 4xx (`test_zaakafhandelparameters_choose_the_mailtemplate`).
- Waarschuwingsvenster (zac-61): ZAC stores a streefdatum waarschuwingsvenster above 31 days
  (`test_saved_zaakafhandelparameters_are_read_back`).
- Besluit vastleggen (zac-62): ZAC does not check the documenttypen of the besluittype; Open Zaak refuses the
  document after ZAC created the besluit, which stays (`test_besluit_links_a_document_of_the_zaak`).
- Taakgegevens (zac-57): ZAC starts a switched-off taak at a plan item id read before it was switched off
  (`test_switched_off_taak_is_not_offered_or_started`).

Not testable here: SmartDocuments document creation, the BRP proxy's own protocollering, the PABC role
`zaakspecifiek_geautoriseerd` (not in PodiumD's PABC dataset), verdelen continuing after an Open Zaak error for one
zaak.

Two statements conflict with what the suite finds: "a document added to a beëindigde zaak becomes definitief" (no
role may add a document to a closed zaak, `test_closed_zaak_rights_follow_the_role`), and "taken can be repeated"
(ZAC refuses a second Aanvullende informatie after an opschorting). Both are manual mismatches, not test gaps
(zac-59).

## Open Inwoner beheerhandleiding

Source marker: `upstream maykinmedia/open-inwoner docs/beheerhandleiding` (`openinwoner.OI_MANUAL`), with the
chapter in the reason.

Covered: Mijn zaken by BSN, KvK and vestiging and for a gemachtigde (`test_portaal_zaken.py`), statuses and
documents of a zaak, questions to Open Klant (DigiD, eHerkenning, anonymous) and Mijn vragen
(`test_portaal_openklant.py`), status notifications through the portal and OMC (`test_portaal_notificaties.py`),
the zaken webhook refusing unauthenticated calls, DigiD and eHerkenning through Keycloak and one account per BSN or
KvK (`tests/component/openinwoner/`).

| Chapter | Statement | Test |
| --- | --- | --- |
| 14.1.8, 14.3.1, 14.3.2, 14.10.1 | With bootstrap's settings of Dimpact's acceptance, a zaak without status and a beperkt openbare zaak are listed; one of an intern zaaktype, vertrouwelijk or started before "Toon zaken vanaf" is not | `test_portaal_zichtbaarheid.py::test_mijn_zaken_lists_only_zaken_the_inwoner_may_see` |
| 14.3.1, 14.3.2 | A beperkt openbaar document is shown; one in bewerking or vertrouwelijk is not, and its download is refused | `test_zaak_document_can_be_downloaded` (extended) |
| 14.10.1 | Without the eSuite workaround, a statustype with informeren false gives no portal mail | `test_portal_does_not_mail_a_status_it_does_not_report[statustype]` (extended, renamed from `test_without_the_portal_only_omc_informs`) |
| 14.10.2, 14.3.1 | "Actie nodig" sends the action mail with a deadline of today plus 15 days | `test_portal_and_omc_both_inform[actie-nodig]` (extended) |
| 14.10.1, 14.10.2 | Contact form off per zaaktype; uploads off per informatieobjecttype or statustype | `test_portaal_zichtbaarheid.py::test_zaak_page_offers_only_what_the_zaaktype_switches_on` (new) |
| 9.1.2 | A question's klantcontact has kanaal `mijn_vragen_kanaal`, its interne taak goes to `mijn_vragen_actor` | `test_question_shows_in_mijn_vragen` (extended) |
| 9.1.2 | Mijn vragen shows answers of every kanaal | `test_question_answered_in_ita_shows_as_answered` (extended: the answer is on kanaal telefoon) |
| 9.1 | A login takes the e-mail address and phone number of the partij in Open Klant into the profile | `test_profile_contact_details_reach_open_klant` (extended) |
| 14.1.9 | A login without BSN or KvK number (the Keycloak admin) gets the 403 message in Mijn zaken | `test_login_without_bsn_or_kvk_gets_no_mijn_zaken` (new) |
| 14.10.1 | A zaak with an einddatum offers no upload | `test_uploaded_document_reaches_the_zaak` (extended) |
| 14.10.1 | An external upload URL gives a button to it instead of the upload form | `test_zaak_page_offers_only_what_the_zaaktype_switches_on[external-upload]` (extended) |

Settled: at each DigiD or eHerkenning login Open Inwoner 2.5.x pulls the partij's digitale adressen from Open Klant
(`update_user_from_partij`): a known adres takes the value of Open Klant, a new one is added, a removed one deleted;
Open Klant's standaard e-mail address becomes the account's e-mail address unless another account has it. Only the
primary backend (`KlantenSysteemConfig.primary_backend`) is read; `partij_cache_timeout` caches only the partij's uuid.

Settled: Mijn vragen fetches the klantcontacten of the partij on every kanaal from Open Inwoner 2.5.0
(`klantcontacten_for_partij`, no kanaal filter); 2.4.3 listed only `mijn_vragen_kanaal`. The manual is right for
2.5.x; the test's comment that only that kanaal shows was true up to 2.4.x, so the test answers on the question's
kanaal below 2.5.0.

Not testable here: eSuite settings, several klantensystemen, eIDAS and RSIN-type eHerkenning (need new mock claims),
session renewal, notificatiebericht retry and retention. The defaults of 14.3.1 (zaken without status hidden, maximum
openbaar) are not tested: bootstrap sets the values of Dimpact's acceptance (step openinwoner-settings).

## Open Archiefbeheer Processtappen

Source marker: `upstream maykinmedia/open-archiefbeheer backend/docs/manual/<page>.rst`.

Covered: the states of a vernietigingslijst through both reviews, rejection and the record manager's answer,
the short procedure, the waiting period and abort, destruction with its report, the mails
(`tests/component/openarchiefbeheer/`).

| Step | Statement | Test |
| --- | --- | --- |
| 3.4 | The report zaak gets the configured resultaattype and statustype, its document the configured informatieobjecttype | `test_destruction_deletes_the_zaak_and_leaves_a_report` (extended) |
| 2.1 | A list without zaak exceptions can only be approved, one with exceptions only rejected | `test_rejected_list_goes_back_to_the_record_manager` (extended) |
| 2.2 | The reviewer assigns co-reviewers; a co-reviewer cannot approve or reject | `test_coreviewer_feedback_reaches_the_reviewer` (extended) |
| 1.3, 1.4 | A list in review cannot be changed; abort makes it new and editable again | `test_record_manager_adds_zaken_before_review` (extended; open-archiefbeheer-2: PATCH changes a list in review) |
| 1.5 | A changed selectielijstklasse takes the zaak off the list and changes it, with a resultaat of the chosen resultaattype, in Open Zaak | `test_record_manager_takes_the_proposals_over[selectielijstklasse_and_bewaartermijn]` (new case) |
| 1.1, 1.7 | A zaak whose archiefactiedatum is still to come is not destroyed | `test_zaak_not_yet_due_is_not_destroyed` (new) |
| 1.8 | The audit log lists a reviewer change with user, time and reason | `test_record_manager_assigns_another_reviewer` (extended) |

The report zaak's archiefnominatie blijvend bewaren (3.4) is open-archiefbeheer-13, a strict xfail in
`test_destruction_deletes_the_zaak_and_leaves_a_report`: Open Archiefbeheer creates the zaak with it, but Open Zaak
1.31.1 takes the archiefnominatie of the resultaattype when the eindstatus is set, and the test zaaktype's only
resultaattype is vernietigen.

Not testable here: a user with both record manager and reviewer roles (needs another Keycloak user), list filters and
confirmations in the UI, the real 7-day wait.

## Confluence architecture pages: productaanvraag, taken, archiefbeheer, Office Add-in

Researched 2026-12-10, read-only, through the Confluence REST API. Checked against podiumd 4.11.0: ZAC 5.13.0,
Open Formulieren 4.0.10, Open Object 4.3.0, Open Archiefbeheer 2.2.0, ITA 3.3.4, zgw-office-addin 0.12.0, Open Zaak
1.31.1. Where code settled a statement, it was the deployed version's tag (zgw-office-addin `v0.12.0`, ZAC `v5.13.0`,
Open Archiefbeheer `2.2.0`).

| Page | Space, id | Version, last modified |
| --- | --- | --- |
| Productaanvraag flow: zaak aanmaken in ZAC vanuit Open Formulieren | PZW 861995111 | v2, 2026-03-30 |
| Foutafhandeling in de productaanvraag-flow - architectuur | POO 459767920 | v14, 2025-08-11 |
| Architectuur onderlegger rondom Taken & Taakafhandeling | POO 356941827 | v10, 2025-08-01 |
| Archief Beheer Component (ABC) architectuur onderlegger | POO 378471294 | v12, 2025-07-30 |
| Office Add-in: epics en fasering | POO 357925071 | v11, 2025-11-18 |
| C. Office Add-in | POO 234520646 | v57, 2025-10-13 |
| Voorstel ontwikkelen Office Add-in | PZW 178814977 | v42, 2025-03-25 |

Child pages not read for substance: "Office Add-in: meetings en taken" (358187182) and the two ABC meeting pages
(466452647, 469991469) hold meeting notes, no platform behaviour.

### Productaanvraag flow: zaak aanmaken in ZAC vanuit Open Formulieren

An inrichting guide with a ketentest (step 5). Steps 1 to 4 set up what bootstrap and the chart provide; the
statements below are the behaviour they lead to.

| Step | Statement | Test |
| --- | --- | --- |
| 1 | The productaanvraag objecttype carries Dimpact's JSON schema | `objecten/test_productaanvraag_schema.py::test_productaanvraag_schema_is_dimpacts` |
| 2 | A token with read and write permission on the objecttype creates and reads its objects; others cannot | `objecten/test_authorizations.py::test_token_cannot_create_an_object_of_an_unpermitted_objecttype`, `::test_token_cannot_read_an_object_of_an_unpermitted_objecttype` |
| 3 | The productaanvraag type, unique per form, selects the zaaktype | `zac/test_zac_zaakafhandelparameters.py::test_productaanvraagtype_is_unique_and_can_be_cleared`, `int/test_productaanvraag.py::test_new_form_becomes_a_zac_zaak` |
| 3 | The inzendings-PDF and the bijlagen get their configured informatieobjecttypen | `int/test_productaanvraag.py::test_form_pdf_and_bijlage_become_documents_of_the_zaak` |
| 3 | An optional CSV of the submission gets its own informatieobjecttype | gap (the registration sets `upload_submission_csv` false) |
| 3 | The documents get the gemeente's RSIN as bronorganisatie | `int/test_productaanvraag.py::test_form_pdf_and_bijlage_become_documents_of_the_zaak` (the form sets `organisatie_rsin`; without it Open Formulieren takes the Objects API group's RSIN) |
| 3 | The JSON template's `productaanvraag_type` equals the backend's value | not applicable (inrichting; bootstrap's template) |
| 4 | ZAC's zaakafhandelparameters map the productaanvraagtype to the zaaktype | `int/test_productaanvraag.py::test_productaanvraag_becomes_a_zaak` |
| 4 | The BSN koppeling enriches persons from the BRP | `int/test_productaanvraag.py::test_betrokkenen_of_a_productaanvraag_become_rollen` |
| 4 | The KvK koppeling recognises a vestigingsnummer; without it the zaak still starts | `int/test_productaanvraag.py::test_company_betrokkene_at_vestiging_level_becomes_a_rol`, `int/test_productaanvraag_fouten.py::test_kvk_betrokkene_without_kvk_koppeling_still_starts_the_zaak` |
| 5.1 | The submission has a public_reference and its registration succeeds | `int/test_productaanvraag.py::test_new_form_becomes_a_zac_zaak` (`complete_submission` requires both) |
| 5.2 | The object is found by `bron.kenmerk` = public_reference | `int/test_productaanvraag.py::test_form_pdf_and_bijlage_become_documents_of_the_zaak` (`registered_productaanvraag`) |
| 5.2 | The object has `type` = productaanvraag type, `bron.naam`, and the form's data in `aanvraaggegevens` | `int/test_productaanvraag.py::test_form_pdf_and_bijlage_become_documents_of_the_zaak` |
| 5.2 | Betrokkenen: a DigiD person by inpBsn, an eHerkenning company by vestigingsnummer | `int/test_formulier_login.py::test_digid_submission_has_the_inwoner_as_initiator`, `::test_eherkenning_submission_has_the_vestiging_as_initiator` |
| 5.3 | The PDF and each bijlage are informatieobjecten in Open Zaak | `int/test_productaanvraag.py::test_form_pdf_and_bijlage_become_documents_of_the_zaak` |
| 5.4 | The zaak has the mapped zaaktype and names the public_reference | `int/test_productaanvraag.py::test_new_form_becomes_a_zac_zaak` |
| 5.4 | The PDF and bijlagen are linked to the zaak | `int/test_productaanvraag.py::test_form_pdf_and_bijlage_become_documents_of_the_zaak` |
| 5.4 | The zaak is related to the productaanvraag object | `int/test_productaanvraag.py::test_productaanvraag_becomes_a_zaak` |
| 5.5 | The zaak is in ZAC's werkvoorraad | `int/test_productaanvraag.py::test_new_form_becomes_a_zac_zaak` |
| 5.5 | ZAC shows the aanvraaggegevens as zaakdata | same |
| 5.5 | Betrokkenen enriched from BRP and KvK | `int/test_productaanvraag.py::test_betrokkenen_of_a_productaanvraag_become_rollen` |
| 5.5 | The first status and first taak follow the zaakafhandelparameters | `int/test_productaanvraag.py::test_new_form_becomes_a_zac_zaak` (status); `handled_zaak` waits for the intake taak |
| tip | On errors read Open Formulieren's registration log, then the consumer, then ZAC | not applicable |

The page names an "Open Zaak-consumer" that picks the zaaktype; in PodiumD 4.11 ZAC does that (its own step 4).
Outdated wording, no test impact.

### Foutafhandeling in de productaanvraag-flow - architectuur

A target design; only some of it is built in ZAC 5.13.0.

| Statement | Test |
| --- | --- |
| On an error the flow still ends in a zaak, possibly incomplete | `int/test_productaanvraag_fouten.py::test_document_of_another_informatieobjecttype_leaves_the_process_running`, `::test_kvk_betrokkene_without_kvk_koppeling_still_starts_the_zaak` |
| An invalid productaanvraag still becomes a zaak with its process started where possible | same, and `int/test_productaanvraag.py::test_productaanvraag_zaak_takes_the_details_and_documents` (a bijlage of another informatieobjecttype stays in the Inbox documenten) |
| Errors are logged with context in the application's log, within the AVG rules | partial (`smoke/test_metrics.py::test_logs_have_no_unexpected_errors` reads the logs; no test provokes a failing productaanvraag or checks that no BSN is logged) |
| Every logged error names the productaanvraag's source id (formulierkenmerk) | not built (ZAC 5.13.0 logs the object UUID: "Failed to handle productaanvraag-Dimpact object UUID") |
| A trace id from Open Formulieren follows the productaanvraag through every component | not built |
| Monitoring notifies beheerders of errors in the flow | not built (no Alertmanager routes on the test environments) |
| The behandelaar sees an indicatie on a zaak whose flow had errors | not built (ZAC 5.13.0 `ZaakIndicatie` has no such value; the only related one, ontvangstbevestiging niet verstuurd, is `int/test_productaanvraag_bevestiging.py::test_without_an_e_mail_address_no_ontvangstbevestiging_is_sent`) |

### Architectuur onderlegger rondom Taken & Taakafhandeling

Mostly target architecture; the built part is ITA for interne taken, ZAC's CMMN taken and the externe taken of Open
Inwoner.

| Statement | Test |
| --- | --- |
| A medewerker gives a taak to another medewerker | `ita/test_ita_doorsturen.py::test_forward_to_a_medewerker_mails_one_party`, `int/test_kiss_contactverzoek.py::test_contactverzoek_to_a_medewerker_from_the_smoelenboek` |
| A medewerker gives a taak to a team or afdeling | `ita/test_ita_doorsturen.py::test_forwarded_internetaak_is_assigned_to_the_afdeling_or_groep`, `zac/test_zac_taken.py::test_taak_needs_a_group` |
| A medewerker gives a taak to a ketenpartner | partial (ZAC's Advies extern mails an external adviseur: `zac/test_zac_taak_mail.py::test_advies_extern_mails_the_adviseur`; no taak in a register for a ketenpartner) |
| A medewerker gives a taak to a klant | `int/test_portaal_taken.py::test_mijn_taken_shows_the_inwoners_externe_taak`, `zac/test_zac_taak_mail.py::test_aanvullende_informatie_mails_and_returns_the_zaak_to_intake` |
| A klant gives a taak to a team or afdeling | `int/test_portaal_openklant.py::test_question_shows_in_mijn_vragen` (the internetaak goes to `mijn_vragen_actor`) |
| Terugbelverzoek, adviesverzoek, opvragen documenten | `int/test_kiss_contactverzoek.py::test_contactverzoek_from_kiss_shows_in_full_in_ita`, `zac/test_zac_taken.py::test_open_advies_intern_holds_off_afhandelen`, `zac/test_zac_taak_mail.py::test_aanvullende_informatie_mails_and_returns_the_zaak_to_intake` |
| ITA handles interne taken | `tests/component/ita/` (`test_answering_an_internetaak_registers_a_klantcontact`, `test_closing_a_contactverzoek_moves_it_to_mijn_historie`) |
| Streefdatum and prioriteit are not stored in Open Klant | `ita/test_ita_internetaken.py::test_werklijst_shows_the_urgency_of_each_contactverzoek` (ITA computes the afhandeltermijn itself; ITA 3.3.4 has no prioriteit) |
| Opmerkingen about a klantcontact are objects in Objecten, related to the klantcontact | partial (ITA's logboek, with the interne toelichting, is in Objecten but keyed on the internetaak; `ita/test_ita_zaak.py::test_logboek_lists_each_action` and `ita/test_ita_internetaken.py::test_kiss_reads_itas_logboek` read it through ITA and KISS) |
| ITA becomes the basis for all kinds of taken, including those of zaken | not built |
| Taken get their own register, apart from Open Klant | not built |
| Klantcontacten and taken each have their own register and API | not built |
| The logboek moves out of Objecten | not built |
| ITA consists of an interaction part and a procesinrichting part | not built |
| Every kind of taak is recorded the same way | not built (ZAC taken in Flowable, internetaken in Open Klant, externe taken in Objecten) |

### Archief Beheer Component (ABC) architectuur onderlegger

| Statement | Test |
| --- | --- |
| A vernietigingslijst removes information at its source | `openarchiefbeheer/test_vernietiging.py::test_destruction_deletes_the_zaak_and_leaves_a_report` |
| ABC keeps no case data and changes no inrichting of registers | not applicable (principle) |
| Everything follows the selectielijst; a zaak follows its zaaktype's | `openarchiefbeheer/test_vernietigingslijst.py::test_record_manager_takes_the_proposals_over` |
| ABC changes only exceptions to the selectielijst rule, and logs each change | `openarchiefbeheer/test_vernietigingslijst.py::test_record_manager_takes_the_proposals_over` (Open Zaak's audittrail of the zaak; OAB 2.2.0's token names no user, so the entries have no gebruiker) |
| ABC orders the destruction in the registers | `openarchiefbeheer/test_vernietiging.py::test_destruction_deletes_a_zac_zaak_and_its_document`, `::test_destruction_deletes_the_besluit_and_its_document` |
| ABC destroys nothing in basisregistraties | not applicable |
| Destruction only once the archiefactiedatum has passed | `openarchiefbeheer/test_vernietiging.py::test_zaak_not_yet_due_is_not_destroyed` |
| ABC needs an archiefactiedatum on the information | `openarchiefbeheer/test_vernietigingslijst.py::test_record_manager_adds_zaken_before_review` |
| Review by the proceseigenaar and the toezichthouder | `openarchiefbeheer/test_vernietigingslijst.py::test_list_goes_through_both_reviews` |
| Verantwoording of what was destroyed | `openarchiefbeheer/test_vernietiging.py::test_destruction_deletes_the_zaak_and_leaves_a_report` |
| Lists are made, kept, sent round and archived | `openarchiefbeheer/test_vernietigingslijst.py::test_record_manager_adds_zaken_before_review`, `openarchiefbeheer/test_vernietiging.py::test_reviewer_and_record_manager_get_their_mails` |
| The archiefactiedatum is assessed | `openarchiefbeheer/test_vernietigingslijst.py::test_record_manager_takes_the_proposals_over[bewaartermijn-one]` |
| Destruction of zaken in Open Zaak first | `openarchiefbeheer/test_vernietiging.py::test_destruction_deletes_the_zaak_and_leaves_a_report` |
| Destruction in other registers (objecten, contacten) | `openarchiefbeheer/test_vernietiging.py::test_destruction_deletes_the_productaanvraag_of_the_zaak`, `::test_destruction_keeps_the_klantcontact_about_the_zaak` |
| Roles record manager, beoordelaar, toezichthouder and beheerder, through IAM | `openarchiefbeheer/test_vernietigingslijst.py::test_role_permissions`, `::test_anonymous_lists_are_refused`, `openarchiefbeheer/test_vernietiging.py::test_beheerder_sets_the_short_procedure_zaaktypen` |
| Transfer to an archiefbewaarplaats, and migration to PodiumD | not built (Open Archiefbeheer 2.2.0 has no transfer) |
| Monitoring of metadata quality | not built |
| Archiefbeheer on dossiers | not built |
| Preservation | not applicable (out of scope) |

The page lists destruction in other registers as a later work package; Open Archiefbeheer 2.2.0 already deletes the
zaak's productaanvraag in Objecten and its onderwerpobject in Open Klant (`external_registers`). Outdated page.

### Office Add-in: epics en fasering

| Statement | Test |
| --- | --- |
| A Word document is stored on a zaak | `zgw_office_addin/test_office_addin.py::test_user_stores_a_document_on_a_zaak[word]` (zgw-office-addin-4), `[word-97]` |
| An Excel spreadsheet is stored on a zaak | same, `[excel]` |
| An Outlook mail and its attachments are stored on a zaak | same, `[outlook-mail]`, `[outlook-attachment]` |
| Phase 1: only the gemeente's medewerkers may use the add-in | `zgw_office_addin/test_office_addin.py::test_backend_refuses_an_unsigned_token`, `::test_backend_refuses_a_document_upload_with_an_unsigned_token` (zgw-office-addin-1) |
| The add-in is distributed with PodiumD | `zgw_office_addin/test_office_addin.py::test_manifest_points_to_an_https_host` |
| Phase 3: a medewerker adds documents only to zaken of zaaktypen they are authorised for | not built (0.12.0 has no per-zaaktype check) |
| Web and desktop apps; Rotterdam as koploper | not applicable |

### C. Office Add-in

| Statement | Test |
| --- | --- |
| Word, Excel and an Outlook mail with bijlagen, or one bijlage, are added to an existing zaak | `zgw_office_addin/test_office_addin.py::test_user_stores_a_document_on_a_zaak` |
| The add-in stores the document at the zaak through Open Zaak's ZGW APIs, apart from ZAC; ZAC shows it | same (Open Zaak audittrail, ZAC's documents list) |
| The add-in is delivered as part of PodiumD | `smoke/test_api_health.py` (`/health`, `/proxy/health`), `zgw_office_addin/test_office_addin.py::test_manifest_points_to_an_https_host` |
| The user picks the document's taal from ZAC's list, Nederlands preselected | partial (0.12.0 offers no taal field; the backend sets `taal: "dut"` on every document; not asserted) |
| The maximum file size is a setting of the backend (80 MB in ZAC) | `zgw_office_addin/test_office_addin.py::test_user_stores_a_document_on_a_zaak[large-pdf]`, `::test_backend_refuses_a_large_upload_without_a_token_as_a_small_one` (zgw-office-addin-3: a fixed 1 MiB limit) |
| Only authorised medewerkers add documents; the add-in uses PodiumD IAM (API gateway) | not built |
| A medewerker completes an externe klanttaak with documents the klant mailed | not built |
| Cloud-based, no desktop rollout; Windows and the latest Office only | not applicable |

### Voorstel ontwikkelen Office Add-in

| Statement | Test |
| --- | --- |
| A Node.js backend is the bridge to Open Zaak | all tests in `zgw_office_addin/test_office_addin.py` (through `/proxy`) |
| Open Zaak authorises the backend's client, provisioned by the Helm chart | partial (uploads work; the scope of the client's autorisaties is not checked) |
| No audit logging | covered, page outdated: `test_user_stores_a_document_on_a_zaak` asserts Open Zaak's audittrail with the user and "Document toevoegen vanuit ZGW Office Add-in" |
| Documents are streamed from frontend to backend to Open Zaak | covered, page outdated: 0.12.0 posts base64 in JSON, hence zgw-office-addin-3 |
| An auth layer that accepts every request | covered, page outdated: `test_backend_refuses_an_unsigned_token` (401 without token) |
| Per Office app its own frontend, one backend | `zgw_office_addin/test_office_addin.py::test_manifest_points_to_an_https_host` (manifests for Office and Outlook) |
| The add-in connects to its own gemeente's PodiumD | same |
| Looking up a zaaknummer returns the zaak's data to verify | `zgw_office_addin/test_office_addin.py::test_user_looks_up_a_zaak` |
| A zaak that does not take documents gives "not possible" | `zgw_office_addin/test_office_addin.py::test_user_cannot_store_a_document_on_an_afgesloten_zaak` (zgw-office-addin-5) |
| The metadata choices depend on the zaaktype, from the backend | `zgw_office_addin/test_office_addin.py::test_user_looks_up_a_zaak` |
| Metadata: titel, informatieobjecttype, vertrouwelijkheid, status, creatiedatum, auteur | `zgw_office_addin/test_office_addin.py::test_user_stores_a_document_on_a_zaak`, `::test_user_stores_several_documents_at_once` |
| The logged-in user is passed to Open Zaak for audit | `zgw_office_addin/test_office_addin.py::test_user_stores_a_document_on_a_zaak` |
| The backend accepts an upload only when all required metadata is filled in | gap |
| Helm chart and deployment on AKS | `smoke/test_api_health.py` |
| SSO through Entra and Keycloak token exchange | not built (0.12.0 uses MSAL on-behalf-of for Graph only; the backend reads the user from an unverified token, zgw-office-addin-1) |
| Only the backend may call Open Zaak (firewall) | not built |
| An endpoint for the status of an upload | not built |
| Progress and result shown to the user; manuals; open source administration | not applicable |

### Gaps worth porting

1. The backend refuses an upload without required metadata (no informatieobjecttype, no auteur) and Open Zaak keeps
   no document: extend `zgw_office_addin/test_office_addin.py::test_user_cannot_store_a_refused_document` with a
   case per missing field. The backend passes the body to Open Zaak unchecked; a 500 would be a new known issue.
2. Every add-in document gets taal `dut`: add `taal` to the asserted fields of
   `zgw_office_addin/test_office_addin.py::test_user_stores_a_document_on_a_zaak`.
3. Low: the add-in backend's Open Zaak client has only the autorisaties it needs; a CSV of the submission
   (only if a gemeente uses it); ZAC's log line for a failing productaanvraag (needs a productaanvraag that fails,
   none known).

### Statements that disagree with the deployed platform

None contradicts what a test asserts as a pass; each is an outdated page or a feature not built.

- C. Office Add-in: a taal choice of five languages; 0.12.0 has no taal field and stores `dut`.
- C. Office Add-in: a configurable maximum file size (80 MB); 0.12.0 refuses every body over 1 MiB
  (zgw-office-addin-3, strict xfail).
- Voorstel: "no audit logging", "an auth layer that accepts every request" and "streamed" documents are superseded
  by 0.12.0, which the tests assert.
- ABC: destruction in other registers is listed as future work; Open Archiefbeheer 2.2.0 does it for Objecten and
  Open Klant.
- Taken: opmerkingen relate to the klantcontact; ITA 3.3.4's logboek relates to the internetaak.
- Productaanvraag flow: an "Open Zaak-consumer" picks the zaaktype; ZAC does.
- Foutafhandeling: ZAC logs the object UUID, not the formulierkenmerk, with a failed productaanvraag.

## Open Inwoner Mijn taken: sources that disagree with the decision

The integration team decided on 2026-12-10 that a done externe taak stays in Mijn taken and that the inwoner does
not see its verloopdatum. Open Inwoner 2.5.1 does both, and
`integration/test_portaal_taken.py::test_mijn_taken_shows_the_inwoners_externe_taak` asserts both. Two sources
describe something else:

| Source | Statement | Disagrees on |
| --- | --- | --- |
| PvD Werkgroep: refinement externe Taak, <https://platformvoordienstverlening.notion.site/1a178b5f40108010b86bfa36059eaf67> (read 2026-12-10), "Taak uitvoeren via portaal" | "De ontvanger logt in op het portaal (dat de Taken-API bevraagt), ziet de openstaande taak en voert de taak uit" | Only open taken are shown |
| VNG-Realisatie/mijn-services-documentatie `0df800e5`, `docs/mijn-services/aansluitprofielen/openvtb-taken-api/v0.1/arazzo.yaml` (workflow `openvtbTakenApi.zoekContextTaken`) | Maps `einddatumHandelingsTermijn` to the Mijn Taken field `taak.deadline`, and `uitgevoerd` and `verwerkt` to status `afgerond` | The portal shows a deadline; agrees that done taken are listed, as afgerond |

The PvD data model lists both `verloopdatum` and `deadline_verlengbaar` on the externe taak without saying which the
portal shows. The VNG profile is a draft (`x-mijnservices-status: ontwerp`) for Open VTB taken, which no PodiumD
portal reads yet. The PvD text describes the flow, not a requirement on the list.

## ZAC: where ZAC goes after completing a taak or deleting a document

Researched 2026-12-14, read-only, through the Confluence and Jira REST APIs; checked against ZAC `v5.13.0`
(podiumd 4.11.0).

| Page | Space, id | Version, last modified |
| --- | --- | --- |
| 20260722 - Uitzoeken user flows in ZAC (spike PZ-10711) | PZW 1145372675 | v3, 2026-07-22 |

The spike lists where a user expects to land after finishing something, by where the item was opened. ZAC built it
for taken and documents (PZ-7875, ZAC #7363, in 5.10.0; PZ-13375, ZAC #7910, in 5.13.0), not for zaken:

| Statement | ZAC 5.13.0 | podiumd-tests |
| --- | --- | --- |
| Completing a taak opened from the zaak, the dashboard or the takenwerkvoorraad returns there | built (#7363) | `zac/test_zac_navigatie.py::test_completing_a_taak_returns_to_where_it_was_opened` |
| Completing a taak opened from a direct link or search goes to the dashboard | built (#7363) | `zac/test_zac_navigatie.py::test_completing_a_taak_returns_to_where_it_was_opened` |
| Completing a taak opened from an e-mail goes to the dashboard | ZAC stays on the completed taak (#7363 and the user manual) | `zac/test_zac_navigatie.py::test_completing_a_taak_opened_from_its_mail_stays_on_the_taak` asserts ZAC's behaviour; the page's dashboard is a wish |
| Saving a taak (opslaan) returns to where it was opened | built (#7910, 5.13.0) | `zac/test_zac_navigatie.py::test_saving_a_taak_returns_to_where_it_was_opened` (CMMN Aanvullende informatie) |
| Deleting a document opened from Inbox documenten or Inbox productaanvragen returns to that inbox, not to Ontkoppelde documenten | built (#7363) | Inbox documenten: `zac/test_zac_navigatie.py::test_deleting_a_document_from_the_inbox_returns_to_the_inbox` (list: strict xfail zac-69) |
| Afhandelen of a zaak returns to where the zaak was opened | not built, no story found | not applicable |
| A zaakafhandelparameters screen has an Annuleren button and leaves after saving | not built, no story found | not applicable |

ZAC's own tests do not cover this: no feature in `src/e2e/features` and no frontend spec calls `findOrigin`.

### Ported

Both gaps are ported (the two tests above). Deleting a document showed zac-69: the inbox lists the deleted
document until a reload.
