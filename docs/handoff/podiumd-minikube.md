# Open requests for podiumd-minikube

## Open Archiefbeheer 2.2.0 (helm-charts #794)

Seen on minikube 2026-12-02 (podiumd revision 12, helm-charts combined 011f7229). It makes no test fail.

1. Open Archiefbeheer 2.2.0 starts OpenTelemetry and warns "No OTEL_SERVICE_NAME environment variable set" (config
   Job, every `manage.py`). Set `OTEL_SERVICE_NAME` per workload (web, worker, beat), or `OTEL_SDK_DISABLED=true`,
   whichever ExternalsPodiumD will use.

## Open Inwoner configuration as on ExternalsPodiumD (integration team, 2026-12-07)

The integration team wants Open Inwoner on minikube and podiumd-infra (QA) configured like ExternalsPodiumD's test-dimp, and, for Open Klant 2 as
klanten backend, like ontw-dim2 (both Open Inwoner 2.5.1, read read-only on 2026-12-07). On the estates an admin sets
these by hand; their values hold only `oidc_db_config_admin_auth`, `zgw_consumers` and `sites_config`. Open Inwoner's
setup configuration has steps for most of them (`objects_api_config`, `openzaak_config`, `site_config`,
`klantensysteem_config`); how you set them is your call. podiumd-tests' bootstrap keeps setting the test wiring only:
the DigiD and eHerkenning mock logins, CMS pages, Open Klant 2 as klanten backend and the Mijn zaken values
(zaken filter off, no zaken without status, openbaar only, as on both estates).

1. Objects API connection, used by the Mijn taken block: zgw_consumers services for Objecten (`/api/v2/`) and
   Objecttypen (`/api/v2/`), `api_type` orc, auth `api_key` with a token of each API; `ObjectsAPIServiceConfiguration`
   (setup step `objects_api_config`: `objects_api_identifier`, `objecttypes_api_identifier`) pointing at them.
   test-dimp has both; no Mijn taken block on any page.
2. `NotificationsConfig.notifications_api_service`: the existing Open Notificaties service (`notificaties-api`).
   Every estate defines that service in values; test-dimp selects it.
3. Open Formulieren link (`openformsclient` Configuration): `api_root` Open Formulieren's `/api/v2/` and an API token
   of an Open Formulieren user for Open Inwoner. test-dimp has it; empty today.
4. Admin login group sync: the `admin-oidc` client's `groups_settings` with `sync_pattern: "*"` and
   `default_groups: []`, as in every estate's `oidc_db_config_admin_auth` except four. Missing today.
5. eIDAS login client `oidc-eidas`: an OIDC provider plus `identity_settings` (company name, legal entity and legal
   subject claim paths) and `loa_settings` (`claim_path: ["acr"]`), as on test-dimp and ontw-dim2. No provider today.
   The DigiD and eHerkenning clients there also have `loa_settings` (`claim_path` null) and eHerkenning
   `acting_subject_claim_path: ["urn:etoegang:core:ActingSubjectID"]`.

Not copied: test-dimp's eSuite klanten and zaken services (Dimpact's eSuite, out of reach), branding (colours, logo,
images), CMS pages and zaaktype configurations (content), and test-dimp's request logging to the database (ontw-dim2
keeps the default).

For minikube; podiumd-infra does the same for podiumd-infra (QA).

## ZAC BRP protocollering as on the iConnect estates (integration team, 2026-12-07)

On the estates that switch it on, ZAC sends BRP protocollering headers (doelbinding, verwerking, gebruiker,
toepassing) to the BRP; the api-proxy passes them on unchanged. The fullest variant is the iConnect pattern of
ExternalsPodiumD's asse/accp (also asse, gron, geme and laar). podiumd-tests' tests
`test_zac_brp_protocollering.py` skip until ZAC sends and logs the headers. Please set in the podiumd values, with the
BRP target unchanged (the BRP mock ignores the headers):

```yaml
zac:
  brpApi:
    logLevel: "INFO"              # ZAC logs the headers it sends
    protocollering:
      enabled: true
      systemUser: "SystemUser"
      originOin:
        oin: "00000001234567890000"   # dummy OIN
        header: "x-origin-oin"
      doelbinding:
        perZaaktype: true
        header: "x-doelbinding"
        zoekmet: "BRPACT-ZoekenAlgemeen"
        raadpleegmet: "BRPACT-ZacPersoonBasis"
      verwerking:
        header: "x-verwerking"
        register: "DigitaleDienstverlening"
        extendWithZaaktype: true
      gebruiker:
        header: "x-gebruiker"
      toepassing:
        header: "x-toepassing"
        value: "ZAC"
```
