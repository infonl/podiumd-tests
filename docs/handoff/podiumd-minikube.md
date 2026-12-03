# Open requests for podiumd-minikube

## Open Archiefbeheer 2.2.0 (helm-charts #794)

Seen on minikube 2026-12-02 (podiumd revision 12, helm-charts combined 011f7229). It makes no test fail.

1. Open Archiefbeheer 2.2.0 starts OpenTelemetry and warns "No OTEL_SERVICE_NAME environment variable set" (config
   Job, every `manage.py`). Set `OTEL_SERVICE_NAME` per workload (web, worker, beat), or `OTEL_SDK_DISABLED=true`,
   whichever ExternalsPodiumD will use.

## Open Inwoner's abonnement on kanaal zaken

Since 2026-12-03 ~20:00 Open Notificaties on minikube has no abonnement that calls Open Inwoner's webhook
(`/api/openzaak/notifications/webhook/zaken`) on kanaal zaken; kees00 has one (podiumd-infra). Without it Open Inwoner
learns of no zaak change. `test_component_is_subscribed_to_the_kanalen_it_acts_on[openinwoner]` fails (runs
2612032012f5be, 2612032020f242). Possibly lost with rollback F's database restore. Restore it as the deploy creates it
on podiumd-infra.
