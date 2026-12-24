# Open requests for podiumd-minikube

## Run Kibana (KISS's eck-kibana) again

Requested 2026-12-24 by the integration team: minikube runs every component of PodiumD.

- `values.yaml` sets `podiumd.kiss-eck.eck-kibana.enabled: false` since b3aaf64 (2026-10-08), on the grounds that no
  test used Kibana.
- That no longer holds. podiumd-tests' `tests/component/kiss/test_kibana.py::test_kibana_is_available` (since
  2026-10-27) skips on minikube ("no Service kiss-kb-http"), and the known issue kiss-9 (Kibana task manager log
  errors) cannot be rechecked on Kibana 8.19.27 while minikube runs no Kibana.
- Asked: `eck-kibana.enabled: true` as on ExternalsPodiumD and podiumd-infra (QA). If memory is short, scale down
  elsewhere, not by leaving out a component.
- Afterwards podiumd-tests runs `test_kibana_is_available` and the log check for kiss-9 on minikube.
