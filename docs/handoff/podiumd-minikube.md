# Open requests for podiumd-minikube

## Open Archiefbeheer 2.2.0 (helm-charts #794)

Seen on minikube 2026-12-02 (podiumd revision 12, helm-charts combined 011f7229). It makes no test fail.

1. Open Archiefbeheer 2.2.0 starts OpenTelemetry and warns "No OTEL_SERVICE_NAME environment variable set" (config
   Job, every `manage.py`). Set `OTEL_SERVICE_NAME` per workload (web, worker, beat), or `OTEL_SDK_DISABLED=true`,
   whichever ExternalsPodiumD will use.

## BAG mock answers like the real BAG on Accept-Crs (open-zaak-23)

Open Zaak 1.31.1 validates a zaakobject's pand URL with a plain GET; the real LVBAG answers 412 "Gewenste
coördinatenstelsel voor geometrie moet worden opgegeven" without `Accept-Crs`, so ZAC cannot link a pand on kees00 and
the estates. minikube's `bag-mock` answers 200 without the header and hides it.

1. Let `bag-mock` answer 412 to a request for a resource with a geometry (panden, verblijfsobjecten, ...) without
   `Accept-Crs`, as the LVBAG does.
2. No route workaround in minikube's values: Kees wants a generic fix in the podiumd chart (asked from helm-charts);
   minikube gets it with the chart.

With 1, `test_bag_object_is_linked_once_and_unlinked[PAND]` shows the defect on minikube until the chart fix is deployed.
