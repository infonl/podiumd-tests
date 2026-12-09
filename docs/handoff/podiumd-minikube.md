# Open requests for podiumd-minikube

## Loki times out on the log check after a full tier (podiumd-tests, 2026-12-09)

After the full tier on combined b8ad6b41 (run 20261209-100044_minikube_full_26120910001e1a), every run of
`tests/smoke/test_metrics.py::test_logs_have_no_unexpected_errors` failed: Loki needs more than the edge's 60 s for one
15-minute slice of the error-line query, and `grafana.local` answers 504. The previous version of the query fails the same
way, so the cause is not a query change. Loki (`monitoring-logging-loki-0`) has a limit of 1 CPU and 1Gi; its log
shows `latency=slow` queries of 30 to 60 s. kees00 answers the same query within the timeout.

1. Give minikube's Loki enough to answer a 15-minute error-line query within 60 s after a full tier, for example a
   higher CPU limit for the loki container, or a longer proxy timeout for Grafana's Loki datasource; your call.

Tell podiumd-tests when it is deployed; it reruns the log check.
