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
