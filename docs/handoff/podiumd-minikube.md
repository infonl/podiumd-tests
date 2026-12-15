# Handoff to podiumd-minikube

Open requests for the podiumd-minikube session. Delete an item when it is done; delete the file when nothing is open.

## Security header defaults: keep the NGF filter, move it into gateway.py (podiumd-tests, 2026-12-15)

The integration team keeps the `security-header-defaults` SnippetsFilter that is hand-patched on minikube since
2026-12-14 (24 routes, not hr-office-addin). Its definition and the measurement are in podiumd-tests'
`docs/handoff/helm-charts.md` ("Security header defaults at NGF"); helm-charts ships it with the chart.

Request: put the filter and its ExtensionRefs in `gateway.py`, so a `podiumd-minikube deploy` keeps them, until the
chart renders them. Keep hr-office-addin without the filter (zgw-office-addin-7). Tell podiumd-tests when it is
deployed; it reruns `test_security_headers`.
