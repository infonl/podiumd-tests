# Open requests for podiumd-minikube

## Open Archiefbeheer 2.2.0 (helm-charts #794)

Seen on minikube 2026-12-02 (podiumd revision 12, helm-charts combined 011f7229). It makes no test fail.

1. Open Archiefbeheer 2.2.0 starts OpenTelemetry and warns "No OTEL_SERVICE_NAME environment variable set" (config
   Job, every `manage.py`). Set `OTEL_SERVICE_NAME` per workload (web, worker, beat), or `OTEL_SDK_DISABLED=true`,
   whichever ExternalsPodiumD will use.

## KISS BRP protocollering as on the iConnect estates (integration team, 2026-12-07)

On 10 estates KISS sends BRP protocollering headers with each BRP call; the iConnect pattern of ExternalsPodiumD's
asse/accp (also geme and laar) has x-doelbinding, x-verwerking, x-gebruiker and x-origin-oin. KISS 3.2.2 sends
`userHeaderName` with the medewerker (the `medewerkerIdentificatie` claim) and each `customHeaders` entry as is, or per
zoektype. KISS logs no header values by default: its BRP calls use the HttpClient `default`, whose request headers
.NET 8 logs at Verbose, unredacted. podiumd-tests' test reads KISS's log and compares only the protocollering headers;
that log line also holds KISS's BRP API key and the tokens of its other proxied calls, so this logger stays off on the
estates. Please set in the podiumd values, with the BRP target unchanged (the BRP mock ignores the headers):

```yaml
kiss:
  extraEnvVars:
    # KISS logs the request headers of its BRP calls
    - name: Serilog__MinimumLevel__Override__System.Net.Http.HttpClient.default.LogicalHandler
      value: "Verbose"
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
