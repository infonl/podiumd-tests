# Open requests for podiumd-infra

## kees00 on podiumd 4.11.0: ZaakBrug routes and the bericht CloudEvents abonnement (2026-12-28)

Found on podiumd-infra (QA) after the upgrade 4.10.5 to combined 4.11.0 09d0ec80 (smoke run
20261228-112111_kees00_smoke_2612281121a210).

1. ZaakBrug has no host from podiumd 4.11.0 (helm-charts #851): the NetworkPolicy `podiumd-zaakbrug` admits only
   Frank!Gateway, so the HTTPRoutes `hr-zaakbrug` and `hr-zaakbrug-admin` (namespace ingress-basic) time out.
   Remove both in the 4.11.0 values, and route ZaakBrug's SOAP paths through the inway as #851 describes (route
   `zaakbrug-soap`, consumer partner-a). podiumd-tests then reaches ZaakBrug through the inway (profile setting
   `zaakbrug_gateway: inway`); doctor and bootstrap refuse while the dead host is still listed.
2. Upgrade guide 4.10.3-to-4.11.0 step C4 is missing: Open Notificaties has no abonnement that sends Open VTB's
   bericht CloudEvents (`nl.overheid.berichten.bericht-gepubliceerd`) to OMC's `/Events/Listen`. The fresh 4.11.0
   install had it; the upgrade from 4.10.5 did not add it. Add it as an upgrade step of the 4.11.0 values.

## Open Inwoner configuration as on ExternalsPodiumD (integration team, 2026-12-07)

The integration team wants Open Inwoner on minikube and podiumd-infra (QA) configured like ExternalsPodiumD's test-dimp, and, for Open Klant 2 as
klanten backend, like ontw-dim2 (both Open Inwoner 2.5.1, read read-only on 2026-12-07). On the estates an admin sets
these by hand; their values hold only `oidc_db_config_admin_auth`, `zgw_consumers` and `sites_config`. Open Inwoner's
setup configuration has steps for most of them (`objects_api_config`, `openzaak_config`, `site_config`,
`klantensysteem_config`); how you set them is your call. podiumd-tests' bootstrap keeps setting the test wiring only:
the DigiD and eHerkenning mock logins (and adds eIDAS, `loa_settings` and eHerkenning's `acting_subject_claim_path`,
as on test-dimp: the same OIDC clients), CMS pages, Open Klant 2 as klanten backend and the Mijn zaken values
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

Not copied: test-dimp's eSuite klanten and zaken services (Dimpact's eSuite, out of reach), branding (colours, logo,
images), CMS pages and zaaktype configurations (content), and test-dimp's request logging to the database (ontw-dim2
keeps the default).

For podiumd-infra (QA): as a post-deploy step, like the Open Inwoner abonnement on kanaal zaken; podiumd-minikube does the same for minikube.

## ZAC BRP protocollering as on the iConnect estates (integration team, 2026-12-07)

On the estates that switch it on, ZAC sends BRP protocollering headers (doelbinding, verwerking, gebruiker,
toepassing) to the BRP; the api-proxy passes them on unchanged. The fullest variant is the iConnect pattern of
ExternalsPodiumD's asse/accp (also asse, gron, geme and laar). podiumd-tests' tests
`test_zac_brp_protocollering.py` skip until ZAC sends the headers; they read them from the BRP mock's log. Please set
in the podiumd values, with the BRP target unchanged (the BRP mock ignores the headers):

```yaml
zac:
  brpApi:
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

## KISS BRP protocollering as on the iConnect estates (integration team, 2026-12-07)

On 10 estates KISS sends BRP protocollering headers with each BRP call; the iConnect pattern of ExternalsPodiumD's
asse/accp (also geme and laar) has x-doelbinding, x-verwerking, x-gebruiker and x-origin-oin. KISS 3.2.2 sends
`userHeaderName` with the medewerker (the `medewerkerIdentificatie` claim) and each `customHeaders` entry as is, or per
zoektype. podiumd-tests' test reads the headers from the BRP mock's log, which shows the headers of each request it
receives; no logging change in KISS. Please set in the podiumd values, with the BRP target unchanged (the BRP mock
ignores the headers):

```yaml
kiss:
  settings:
    haalCentraal:
      userHeaderName: "x-gebruiker"
      customHeaders:
        x-origin-oin: "00000001234567890000"   # dummy OIN, as for ZAC
        x-verwerking: "DigitaleDienstverlening"
        x-doelbinding:                         # per zoektype; the chart requires all three
          RaadpleegMetBurgerservicenummer: "BRPACT-Totaal"
          ZoekMetGeslachtsnaamEnGeboortedatum: "BRPACT-ZoekenAlgemeen"
          ZoekMetPostcodeEnHuisnummer: "BRPACT-ZoekenAlgemeen"
```

## kees00: DNS, API server and Azure PostgreSQL unreachable for 3 minutes outside any booking (integration team, 2026-12-07)

On 2026-12-07 from 12:19:20 to 12:21:56 UTC kees00 had no disruptive booking, and every app lost its dependencies at
once:

- `Temporary failure in name resolution` for `podiumd-kees00-pg.postgres.database.azure.com` (Open Formulieren, Open
  Notificaties, Open Zaak, Objecten, Open VTB, Open Beheer); OpenBao lost its PostgreSQL lock and restarted.
- API server timeouts (`10.98.0.1:443 Read timed out` in Grafana's sidecars), `leader election lost` in redis-operator
  and solr-operator; cilium-operator, vpa-recommender and vpa-updater restarted at 12:20:41-12:20:57.
- CoreDNS pod `coredns-5bf45f87d-24ghn` was created at 12:20:51 on vmss000001; Elasticsearch could not read its data
  path at 12:19:47; redis-ha failed over (workers exited with `ReadOnlyError`).
- Keycloak-0 rejected its health checks (`SRHCK01000 ... No executor queue space remaining`) until 12:35:21, when a
  database connection stuck in validation closed.

Please find the cause (AKS control plane or node event, CoreDNS, Azure PostgreSQL network) in the cluster's Azure
activity log and events of that day; the cluster is rebuilt nightly, so it may come back. podiumd-tests' log check
reports these lines as unexpected on purpose.
