# Open requests for podiumd-minikube

## Open Archiefbeheer 2.2.0 (helm-charts #794)

Seen on minikube 2026-12-02 (podiumd revision 12, helm-charts combined 011f7229). None of these makes a test fail.

1. `openarchiefbeheer`, `-worker` and `-beat` still set `PYTHONPATH=/opt/podiumd-patches` and mount the volume
   `podiumd-patches` (ConfigMap `openarchiefbeheer-patches`, optional, now absent). #794 removed the patch: drop both
   from the minikube values.
2. Open Archiefbeheer 2.2.0 starts OpenTelemetry and warns "No OTEL_SERVICE_NAME environment variable set" (config
   Job, every `manage.py`). Set `OTEL_SERVICE_NAME` per workload (web, worker, beat), or `OTEL_SDK_DISABLED=true`, whichever
   ExternalsPodiumD will use.
