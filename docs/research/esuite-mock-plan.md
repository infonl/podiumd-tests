# eSuite mock: plan

A mock of the eSuite (Exxellence's mid-office) that lets the suite run the tests of PodiumD's own side of the eSuite
koppeling: Open Inwoner, KISS and Open Formulieren talking to an eSuite. Today 60 scenarios of the regressietestscript
4.10 and 61 rows of the draaiboek are "not feasible" for one reason: no test environment of ours has an eSuite. This
document is the plan; the implementation follows later, in the phases below.

What the mock proves: PodiumD's components send the requests the eSuite's contract asks for, and show and use the
eSuite's answers correctly, including the eSuite's known deviations from the ZGW standards. What it does not prove:
that a real eSuite processes those requests the same way. That stays with the estates' acceptance, and with the
contract runs against a real eSuite (phase 5).

## Sources

| Source | What it gives | Where |
| --- | --- | --- |
| The eSuite's own OpenAPI specs | Zaken (title "E-Suite implementatie van een deel van de ZGW Zaken API versie 1.0.2", release 1.6.0, 13 paths), Catalogi (1.3.0, 16 paths, read only), Documenten (1.1.1, 5 paths), Autorisaties (1.1.0, 3 paths) | [`esuite-specs/`](esuite-specs/), fetched without credentials from `<host>/zgw-apis-provider/{zrc,ztc,drc,ac}/api/v1/schema/openapi.yaml` of test-dimp's eSuite on 2026-12-21; ontw-dimp's eSuite serves the identical Zaken spec |
| VNG Klanten API 1.0 and Contactmomenten API 1.0 | The contract of the eSuite's `klanten-api-provider` and `contactmomenten-api-provider`, which publish no spec | VNG-Realisatie's published specs (to vendor in phase 2) |
| Open Inwoner 2.5.1 source and tests | The calls and fields it uses; the eSuite quirks it works around; example eSuite bodies | `src/open_inwoner/openklant/{services,clients}.py`, `openzaak/clients.py`; fixtures `openzaak/tests/files/submissions-esuite.yaml` (the OAS of `formulieren-provider`'s openstaande inzendingen), `openzaak/tests/mocks.py` (`ESuiteSubmissionData`, `ESuiteTaskData`), `openklant/tests/data.py` (klant, contactmoment, klantcontactmoment and objectcontactmoment bodies) |
| KISS (KISS-frontend) source | The `OpenKlant1` register: its routes, fields and quirks | `src/services/openklant1/service.ts`, `src/services/contactmomenten/service.ts`, `src/features/zaaksysteem/service.ts`, `Kiss.Bff/Extern/RegistryConfigExtensions.cs`, `docs/decision-record/contactmomenten/` |
| Open Formulieren 4.0.9 source | The ZGW APIs and Objects API registrations' calls on a ZGW zaaksysteem | `registrations/contrib/zgw_apis/plugin.py`, `contrib/zgw/clients/{catalogi,zaken,documenten}.py` |
| podiumd-adapter 0.6.7 (ICATT, in PodiumD) | KISS reaches the eSuite through it: URL rewriting for Zaken, Catalogi, Documenten, Klanten and Contactmomenten; KISS's interne taak (`/api/v2/objects`) becomes an eSuite contactmoment of a type in `CONTACTVERZOEK_TYPES`; its tests show the eSuite paths it calls | github.com/ICATT-Menselijk-Digitaal/podiumd-adapter, `src/PodiumdAdapter.Web/Endpoints/`, `test/PodiumdAdapter.Web.Test/` |
| Dimpact Confluence | How an estate connects PodiumD and the eSuite; the rights of Open Inwoner's eSuite client (Klanten: `klanten.lezen`, `klanten.bijwerken`; Contactmomenten: `contactmomenten.lezen`, `contactmomenten.aanmaken`); the eSuite's Contactmomenten API is "op maat gemaakt voor KISS" | "Keten configuratie", "Volledige ketenconfiguratie", "Koppeling PodiumD Contact > e-Suite", "PodiumD Contact Architectuur". The attachment "Mapping eSuite - PodiumD" maps the eSuite's database to the ZGW APIs for the data migration tool, not the API providers |
| ExternalsPodiumD environments with an eSuite | Real eSuites to check the mock against | test-dimp, ontw-icat, ontw-info (and ontw-dimp, which shares ontw-icat's eSuite host); see "Validation against a real eSuite" |

## What PodiumD asks of the eSuite

The eSuite is a server for four API families and a client of one:

| Interface | Used by | Calls (relative to the API root) |
| --- | --- | --- |
| ZGW Zaken, Catalogi, Documenten (`zgw-apis-provider/{zrc,ztc,drc}/api/v1/`) | Open Inwoner (Mijn zaken, status, documents, upload), KISS (zaak by zaaknummer, its documents), Open Formulieren (registration of a zaak, documents) | `zaken` GET (by rol BSN, KvK/innNnpId, vestigingsnummer, identificatie) and POST, `zaken/{uuid}` GET/PATCH, `statussen`, `rollen`, `resultaten`, `zaakinformatieobjecten`, `zaakobjecten`, `zaken/{uuid}/zaakeigenschappen`; Catalogi GET of zaaktypen, statustypen, roltypen, resultaattypen, eigenschappen, informatieobjecttypen, catalogussen; `enkelvoudiginformatieobjecten` GET, POST, download |
| Klanten API 1.0 (`klanten-api-provider/api/v1/`) | Open Inwoner (profile), KISS (person and company search, new klant) | `klanten` GET by `subjectNatuurlijkPersoon__inpBsn`, `subjectNietNatuurlijkPersoon__innNnpId`, `subjectVestiging__vestigingsNummer`; POST; PATCH of e-mail, telefoonnummer and `toestemmingZaakNotificatiesAlleenDigitaal` |
| Contactmomenten API 1.0 (`contactmomenten-api-provider/...`) | Open Inwoner (contact form, questions on a zaak, Mijn contactmomenten), KISS (contactmoment, contactverzoek, history) | `contactmomenten` GET (`klant`, `ordering`, `expand=objectcontactmomenten`) and POST, `contactmomenten/{uuid}`, `klantcontactmomenten` GET/POST, `objectcontactmomenten` GET/POST |
| Formulieren (`formulieren-provider/api/v1/`) | Open Inwoner (open forms and tasks) | `openstaande-inzendingen?bsn=` or `?kvk=[&vestigingsnummer=]`, `openstaande-taken?bsn=` |
| Objecten consumer (the eSuite as client) | Open Formulieren's productaanvraag objects become eSuite zaken; the eSuite writes afdelingen, groepen and medewerkers into Objecten for KISS and ITA | Polling or a notification; out of the mock's server part, see phase 4 |

### The eSuite's deviations the mock must reproduce

The value of the mock lies here: a mock that answers like Open Zaak would not run the components' eSuite branches.

| Deviation | Component that handles it |
| --- | --- |
| `rollen` ignores its filters (`betrokkeneIdentificatie__...`); the client filters | Open Inwoner |
| `statussen?zaak=` lists `results` without pagination and can miss the zaak's current status | Open Inwoner |
| `zaakinformatieobjecten` answers a plain list | Open Inwoner |
| Statussen have no time of day; statustypen may lack `volgnummer` and several may have `isEindstatus` | Open Inwoner; Open Formulieren needs `volgnummer` |
| Identificatie in the form `0014ESUITE66392022` | Open Inwoner (shows `6639-2022`) |
| Plain `GET catalogussen` answers 500 | Open Inwoner; Open Formulieren's `domein`/`rsin` search: not verified |
| Catalogi sends the `API-version` header | Open Formulieren refuses a Catalogi API without it |
| A contactmoment holds one answer, in `antwoord` | Open Inwoner |
| `objectcontactmomenten` only on contactmoment list items, not on a single one; no `objectType` filter | KISS, Open Inwoner |
| A single contactmoment the user may not see answers 403 though the list shows it | KISS |
| Contactmoment URLs have the path `/contactmomenten/api/v1/contactmomenten/{uuid}` | KISS maps them to its proxy by path |
| No contactverzoek object: its data travels in the contactmoment POST (`status`, `actor`, `betrokkene`) | KISS |
| A klant carries only the vestigingsnummer, not the KvK number; a medewerker may have only `volledigeNaam` | KISS |
| ZGW JWT with `user_id` and `user_representation`; the eSuite authorises per user | KISS |
| Formulieren pages may lack `next` and `previous` | Open Inwoner |

## Design

### The mock

A stateful mock server in Python, deployed by bootstrap as `ptest-bootstrap-esuite-mock` in the environment's
namespace, next to the existing mock server (`infra/mock-server/`), from `infra/esuite-mock/` with the same pattern
(ConfigMap with the code, `python:3.13-alpine`, a Service, an emptyDir for its state). One process serves all four
API families under the eSuite's own paths, so components get eSuite-shaped URLs:

```text
/zgw-apis-provider/{zrc,ztc,drc}/api/v1/...
/klanten-api-provider/api/v1/klanten...
/contactmomenten-api-provider/contactmomenten/api/v1/...
/formulieren-provider/api/v1/openstaande-{inzendingen,taken}
```

Why its own server and not a second Open Zaak and an Open Klant 1: the deviations above are the point, and Open Zaak
and Open Klant behave like the standard. The eSuite implements only part of each API, so the mock is smaller than a
full ZGW implementation: about 40 operations.

Parts:

- **Store**: objects per collection, with eSuite-style URLs and identificaties; filters as the specs list them, and
  the deviations from the table switched on by default.
- **Auth**: ZGW JWT (HS256) with client ids and secrets the bootstrap step creates; `user_id` is recorded with each
  request. Refusals: 401 for a missing or wrong token, 403 for a contactmoment the user may not see.
- **Test API** under `/_mock/` (not reachable through any route): `POST /_mock/seed` (zaaktypen, zaken for a BSN or
  KvK number, statussen, documents, klanten, contactmomenten, openstaande inzendingen and taken), `GET
  /_mock/requests` (journal of requests with body and `user_id`, filterable, as the existing mock server does for
  notifications), `POST /_mock/reset?run_tag=` (drops a run's data), `POST /_mock/quirks` (switch a deviation off for
  a test that needs the standard behaviour).
- **Contract**: unit tests validate every answer of the mock against the vendored specs (`esuite-specs/` and the VNG
  Klanten and Contactmomenten 1.0 specs; for Formulieren, Open Inwoner's `submissions-esuite.yaml`), and every request
  the components are known to send against the same specs.

The code is a package under `src/podiumd_tests/esuite_mock/` with unit tests (one concept, one place), shipped into
the ConfigMap by the bootstrap step, as the existing mock server's `server.py` is.

### Wiring the components to the mock

Bootstrap step `esuite-mock` (opt-in, profile setting `esuite_mock`) deploys the mock and records and restores what
it changes. It changes the components' configuration, so podiumd-minikube agrees before it is first applied on
minikube, and the integration team before podiumd-infra (QA). Never on an ExternalsPodiumD environment: those either
have a real eSuite or none.

| Component | Wiring | Conflicts with other tests? |
| --- | --- | --- |
| Open Inwoner, zaken | An extra ZGW API group "eSuite (mock)" with the eSuite flags (`fetch_eherkenning_zaken_with_rsin` off, `fetch_rollen_with_betrokkene_type`, `reformat_esuite_zaak_identificatie`, `order_statuses_by_date_set`), next to the Open Zaak group | No: Mijn zaken lists both groups |
| Open Inwoner, open forms | The `orc` Service `formulieren-provider` of the mock in its open-forms configuration | No: unset today |
| Open Inwoner, klanten and contactmomenten | `KlantenSysteemConfig.primary_backend = esuite` with `ESuiteKlantConfig` on the mock's Klanten and Contactmomenten Services | **Yes**: one backend at a time, and the suite's Open Klant 2 tests (wiring W6, W8) need `openklant2`. See "The klantensysteem switch" |
| Open Formulieren | Run-tagged forms whose ZGW APIs registration uses a ZGW API group on the mock, and an Objects API group whose Documenten and Catalogi are the mock's | No: per form |
| podiumd-adapter | `ESUITE_BASE_URL` on the mock (today `http://esuite.invalid` on minikube), `ESUITE_CLIENT_ID`/`_SECRET` from the bootstrap step; so the adapter's translations are tested too | No: unused today. It is the adapter's ConfigMap and Secret, set by the deploy |
| KISS | A second register `REGISTRY_VERSION=OpenKlant1` (not the default) on podiumd-adapter, as on an estate; tests select it with the `systemIdentifier` header (`kcc.kiss_register` gets a parameter for the version) | No. But `REGISTERS__N__*` are KISS environment variables, set by the deploy: podiumd-minikube's and podiumd-infra's values, through their handoff files |

#### The klantensysteem switch

Open Inwoner keeps contact data and contactmomenten in one klantensysteem at a time:
`KlantenSysteemConfig.primary_backend` is `openklant2` or `esuite`, for the whole installation. Bootstrap sets
`openklant2` today (wiring W6 and W8, bootstrap step `openinwoner-openklant`), and the tests of the profile, the
contact form, questions on a zaak, Mijn contactmomenten and e-mail verification depend on it (in
`test_portaal_openklant.py`, and parts of `test_portaal_zaken.py`, `test_portaal_inwoner.py`, `test_portaal_login.py`,
`test_portaal_zichtbaarheid.py` and `test_continuiteit.py`). The eSuite cases of the same scenarios need `esuite`.

The suite runs tests in parallel (8 workers). If one test switched the setting while another ran, the other would
read or write the wrong system and fail at random. Three ways out:

| Option | How | Cost |
| --- | --- | --- |
| A: second session (chosen) | The tests that need the eSuite klantensysteem get marker `oi_klantensysteem("esuite")` and are left out of the tier's main session. After it, the CLI switches Open Inwoner to the mock (substep `openinwoner-esuite-klanten`), runs only those tests (about 15, in parallel among themselves), and switches back. Both sessions write into one run: one `junit.xml`, one `report.html`, one verdict | The run takes a few minutes longer; the switch is recorded and restored like every bootstrap change, also when the second session fails |
| B: a tier of its own | Same marker, but the tests run only with `podiumd-tests run --tier esuite`, by hand or in a pipeline step | Easy to forget: the eSuite cases would not be in the full tier's result |
| C: one serial group | All tests that touch Open Inwoner's klantensysteem, both values, in one xdist group that switches per test | Those tests run one after another instead of in parallel; every switch empties Open Inwoner's caches and makes failures harder to read |

Proposed: A. The integration team decides.

## Porting the tests

Rule: extend the existing test of the same behaviour with an eSuite case (a parameter for the backend), and write a
new test only where no test checks that behaviour yet. Sources: the regressietestscript 4.10 scenario lines (Gherkin
first) and the draaiboek ids; each test gets both as `source` markers and `tc` markers where the draaiboek id fits.

| Scenarios (regressietestscript line; draaiboek) | Test | Phase |
| --- | --- | --- |
| 630, 720, 1001 (OI-002, OI-013, OI-067): status and data in the portal match the eSuite | extend `int/test_portaal_zaken.py`: parameter `zaaksysteem` (`openzaak`, `esuite`) on the Mijn zaken list and detail tests; an eSuite zaak with several statussen, missing `volgnummer` and the `0014ESUITE...` identificatie | 1 |
| 710, 991 (OI-011, OI-065): the zaak's documents are visible | extend the document tests of `int/test_portaal_zaken.py` with the `esuite` parameter | 1 |
| 693, 975 (OI-008, OI-062): upload from the portal | extend the upload test: the mock's journal shows `enkelvoudiginformatieobjecten` POST and `zaakinformatieobjecten` POST with the right fields | 1 |
| 660, 665, 675 (OI-052, OI-053): open and unfinished forms | new `int/test_portaal_openstaande_formulieren.py`: seeded openstaande inzendingen and taken show with their links; eHerkenning with KvK and vestigingsnummer | 1 |
| 1649, 1655 (KI-044, KI-045): zaak by zaaknummer, its document | extend `comp/kiss/test_kcc_session.py` zaak tests with the `OpenKlant1` register | 1 |
| 760, 772, 783, 795 (OI-020, OI-022, OI-024, OI-026): profile and contact data | extend `int/test_portaal_openklant.py` with parameter `klantensysteem` (`openklant2`, `esuite`): the PATCH in the journal; a change seeded in the mock shows in the profile | 2 |
| 801, 816 (OI-027, OI-030): contact form, contact visible | extend the contact form test of `int/test_portaal_openklant.py`: POST contactmomenten and klantcontactmomenten in the journal | 2 |
| 827 (OI-032): question from a zaak is linked to it | extend: objectcontactmoment with `objectType` zaak | 2 |
| 916 (OI-047): notification preference reaches the eSuite | extend: `toestemmingZaakNotificatiesAlleenDigitaal` in the PATCH | 2 |
| 929 (OI-049): historic contactmomenten | extend the Mijn contactmomenten test: seeded contactmomenten with `antwoord`, kanalen excluded by `exclude_contactmoment_kanalen` | 2 |
| 1641, 1663-1691 (KI-043, KI-047 to KI-052): contactmoment and contactverzoek for a person, a company, anonymous, linked to a zaak | extend `comp/kiss/test_kcc_session.py` (K1, K2 of the KISS plan) with the `OpenKlant1` register: the contactmoment POST with `medewerkerIdentificatie`, `klantcontactmomenten`, `objectcontactmomenten`; a person unknown in the eSuite gets a new klant | 2 |
| 1698-1708 (KI-053 to KI-055): kanaal Balie, Telefoon, Internet | parameter on the contactmoment test: `kanaal` in the POST | 2 |
| 1715-1740 (KI-056 to KI-061): contactverzoek to afdeling, groep, medewerker | extend the K2 contactverzoek tests: `actor` in the contactmoment POST for the eSuite register | 2 |
| 1760-1770 (KI-067 to KI-069): written to the eSuite by default, linked to an eSuite zaak | parameter: the eSuite register as default in a KISS test register set; contactverzoek with a zaak | 2 |
| 355-402, 446, 466, 494, 506, 554, 561 (OF-035 to OF-039, OF-042, OF-048, OF-051, OF-055, OF-057, OF-064, OF-065): a form becomes a zaak with data, documents, location, payment rule | extend `int/test_formulier_zaak.py` and the payment tests with parameter `zaaksysteem` (`openzaak`, `esuite`): the journal shows zaak, rollen (also for a company), statussen, zaakeigenschappen, zaakobjecten, documents (PDF and attachments); unpaid: no zaak | 3 |
| 437 (OF-047): co-signing | extend `int/test_formulier_medeondertekening.py` with the eSuite case | 3 |
| 1740, 1747, 1753 (KI-061 to KI-063): afdelingen and groepen of the eSuite in KISS | phase 4: the mock writes afdeling, groep and medewerker objects into Objecten as the eSuite's synchronisation does; KISS offers them | 4 |
| 474, 480 (OF-052, OF-053): eSuite workflow and its correction | not feasible: eSuite behaviour | - |
| 512 (OF-058): payment status visible in the eSuite | partly: the PATCH of `betalingsindicatie` in the journal; the eSuite screen stays out | 3 |
| 1510, 1516 (KI-021, KI-022): VAC and Kennisbank from the eSuite | question 8 | 0 |
| 2673 (FB-007), OF-070, OF-072: a form built for the eSuite | covered by phase 3's run-tagged forms; the beheer screens stay as they are | 3 |
| 3206 (INT-015): eSuite logging | not feasible: eSuite behaviour | - |

Expected: about 45 of the 60 scenarios move from "not feasible" to covered, 3 partly, 4 stay not feasible, the rest
depend on phase 0's checks. `docs/draaiboek-coverage.md`, `docs/research/regressietestscript-4.10.md` and `MIGRATION.md`
change with each phase.

## Phases

| Phase | Work | Tests | Days |
| --- | --- | --- | --- |
| 0 | Vendor the specs (done for ZGW, see `esuite-specs/`); vendor VNG Klanten 1.0 and Contactmomenten 1.0 and podiumd-adapter's eSuite paths; the questions below | - | 1 |
| 1 | Mock core: store, auth, test API, contract unit tests; ZGW read path and upload; Formulieren; bootstrap step without the klantensysteem switch; Open Inwoner zaken group; KISS register (handoff to podiumd-minikube) | Mijn zaken, documents, upload, open forms, KISS zaak | 6 |
| 2 | Klanten and Contactmomenten in the mock; the klantensysteem switch (CLI second session); KISS eSuite register in the contact tests | Open Inwoner profile, contact, questions, history; KISS contactmoment and contactverzoek | 7 |
| 3 | Open Formulieren: ZGW APIs registration and Objects API documents on the mock | form to zaak, documents, payment, co-signing, company | 4 |
| 4 | eSuite as client: productaanvraag object to eSuite zaak (the mock subscribes to Open Notificaties' objecten kanaal and creates the zaak); afdelingen, groepen and medewerkers into Objecten | productaanvraag chain, KISS afdelingen | 3 |
| 5 | Validation against a real eSuite (below) | the same tests, marker-selected, on an environment with a real eSuite | 2 |
| | **Total** | | **about 23 (4 to 5 weeks)** |

Each phase is one or more functionally atomic commits, with `run_python_checks` green, and ends with a full run on
minikube and podiumd-infra (QA).

## Validation against a real eSuite

The mock is only as good as its likeness to the eSuite. Three checks:

1. **Contract**: the mock's answers and the components' requests validate against the eSuite's own specs (unit
   tests, every commit).
2. **Recorded answers**: once, a read-only recording of real eSuite answers (zaken, statussen, documents, klanten,
   contactmomenten, openstaande inzendingen) for one test person on an environment with an eSuite; the mock's seed
   bodies are checked against them, and the differences become deviations in the table or fixes in the mock.
3. **Same tests, real eSuite, read only**: the read tests of phases 1 to 3 take their eSuite from a profile
   capability `esuite`: the mock where bootstrap deployed it, the real one on an ExternalsPodiumD environment that
   has an eSuite and a fixed test set (below). Write tests run only against the mock.

### Why write tests stay on the mock

Every test leaves no data behind after unbootstrap. A real eSuite does not allow that:

- Its Zaken API has no DELETE for zaken, statussen, zaakinformatieobjecten, zaakobjecten or resultaten (the spec in
  `esuite-specs/zrc.yaml`); only rollen and documents (`esuite-specs/drc.yaml`) can be deleted.
- Open Inwoner's eSuite client has no delete right on contactmomenten and no create right on klanten (Confluence
  "Keten configuratie"); klanten are made in the eSuite's own screens.

So a test that registers a form, adds a contactmoment or makes a klant in a real eSuite would leave data there.
Against the mock, unbootstrap removes the mock and all its data, and `/_mock/reset` drops a run's data before that.

For the read tests on a real eSuite, the eSuite's beheer makes a fixed test set once, through its screens: a test
person (a BSN of the BRP test set) and a test company (KvK and vestigingsnummer) as klanten, with contact data; a few
zaken of one zaaktype with statussen, a resultaat and documents; contactmomenten with an answer and one linked to a
zaak; an open form and an open task. The set stays; tests only read it, and their profile names its identifiers.

Today on the environments with an eSuite (measured 2026-12-21):

| Environment | eSuite reachable from the pods | From the suite (VPN) | Credentials |
| --- | --- | --- | --- |
| test-dimp | no (externalspodiumd-9) | yes, specs served without login | needed |
| ontw-icat, ontw-dimp (one eSuite) | ontw-dimp: yes, it refuses Open Inwoner's client (401, externalspodiumd-12) | no answer | Open Inwoner's client to renew |
| ontw-info | no (externalspodiumd-9) | no DNS entry | needed |

## Agreements

| Agreement | State |
| --- | --- |
| Integration team: the plan, with the mock on minikube and podiumd-infra (QA) | yes (2026-12-21) |
| Integration team: the klantensysteem switch, option A | open, see "The klantensysteem switch" |
| Integration team: write tests only against the mock; a real eSuite only read, on a fixed test set | follows from the clean-up rule (2026-12-21) |
| podiumd-minikube: the opt-in step `esuite-mock` and its wiring of Open Inwoner and Open Formulieren; podiumd-adapter's `ESUITE_BASE_URL` and the KISS register `OpenKlant1` in its values | to ask at the start of phase 1 |
| podiumd-infra (QA): the same adapter and KISS settings in its values; profile setting `esuite_mock` | to ask at the start of phase 1 |

## Questions for the integration team

Answers change the mock, the test set or the validation; none blocks phase 1.

1. Is there an OpenAPI spec or other description of the eSuite's `klanten-api-provider`,
   `contactmomenten-api-provider` (made for KISS, so not plain VNG Contactmomenten 1.0) and `formulieren-provider`?
   They publish none at `.../schema/openapi.yaml`, unlike `zgw-apis-provider`. Exxellence (or Atos) would have it.
2. Does the eSuite's Klanten API accept `POST /klanten`? Open Inwoner (at registration) and KISS (a person unknown in
   the eSuite) call it, while Open Inwoner's client on the estates has only `klanten.lezen` and `klanten.bijwerken`.
   What happens on an estate when that POST is refused?
3. Which deletes does the eSuite support for an API client: zaken, contactmomenten, klantcontactmomenten,
   objectcontactmomenten, klanten? Is there a purge or "test data" procedure in the eSuite's beheer?
4. Can the eSuite's beheer make the fixed test set (section "Why write tests stay on the mock") on one environment,
   and keep it? Which environment: test-dimp's eSuite answers from the suite over the VPN; ontw-icat's and
   ontw-info's do not.
5. A read-only client (an applicatie in "ZGW API's provider beheer" with only read rights) for podiumd-tests on that
   environment, and its secret in that environment's Key Vault.
6. On test-dimp, ontw-icat and ontw-info the pods cannot reach the eSuite (externalspodiumd-9). Needed only if the
   components themselves should read the real eSuite in a test; the suite's own contract check works without it.
7. On the estates: does KISS's `OpenKlant1` register point at podiumd-adapter, and where does
   `INTERNE_TAAK_BASE_URL` point (podiumd-adapter or Objecten)?
8. Do KI-021 and KI-022 ("Overnemen informatie uit VAC / Kennisbank") involve the eSuite, or KISS's own sources?
9. Which eSuite version runs on the estates, and do the deviations in the table still hold for it (spec release
   1.6.0 on test-dimp and ontw-dimp)?

## Risks

- The mock drifts from the eSuite as the eSuite changes: the recorded answers and the runs against a real eSuite
  (validation 2 and 3) are the guard; the specs are refetched on each check.
- A deviation unknown to us stays untested: the deviation table grows from Open Inwoner's and KISS's code and from the
  recording; each new one found on an estate becomes a mock switch and a test.
- The klantensysteem switch makes runs longer: the second session runs only the marked tests (about 15).
