# Open requests for podiumd-minikube

## Open Archiefbeheer 2.2.0 (helm-charts #794)

Seen on minikube 2026-12-02 (podiumd revision 12, helm-charts combined 011f7229). It makes no test fail.

1. Open Archiefbeheer 2.2.0 starts OpenTelemetry and warns "No OTEL_SERVICE_NAME environment variable set" (config
   Job, every `manage.py`). Set `OTEL_SERVICE_NAME` per workload (web, worker, beat), or `OTEL_SDK_DISABLED=true`,
   whichever ExternalsPodiumD will use.

## Open Inwoner: site name empty

Seen on minikube 2026-12-02 (Open Inwoner 2.5.1). `SiteConfiguration.name` (required, "The name of the
municipality") is empty and no logo is set, so the header's logo link renders without text (`aria-label=""`). axe-core
reports `link-name` (serious) on the portal homepage and on Mijn zaken:
`test_page_has_no_critical_wcag_violation[openinwoner]` and `[mijn-zaken]` fail (run
20261202-182401_minikube_full_26120218247af9). The estates set the name in the admin. Set a gemeente name (and
optionally a logo with alt text) in minikube's Open Inwoner configuration, the way ExternalsPodiumD's environments
have one.
