# Handoff to helm-charts

Open items for the helm-charts session. Delete an item when it is done; delete the file when nothing is open.

## Known issues to fix in PodiumD 4.11.0 (integration team, 2026-11-17)

1. SD-10 (rest), Medium: `openinwoner.eck-elasticsearch.image` with digest
   (`docker.elastic.co/elasticsearch/elasticsearch:9.2.0@sha256:...`). Not in the 4.11.0 batch (integration team): first a release-tooling
   PR on main (one image string, the repository at 9.2.0 and 8.19.24, ACR mirror name elasticsearch/elasticsearch),
   then the pin; send podiumd-tests the PR number.

## Release note for PodiumD 4.11.0 (podiumd-tests, 2026-11-18)

1. ZAC 5.8.0 to 5.10 put completed taken of zaakspecifiek geautoriseerde zaken back in ZAC's Solr index, so they show
   in "Aan mij toegewezen taken", Mijn taken, the taken werkvoorraad and the taken search (PZ-13176, ZAC #6920). ZAC
   5.11.0 fixes the cause (#7595), but the stale taken stay until the taken are reindexed. An estate that ran
   PodiumD 4.10.x (ZAC 5.9.x) needs a reindex of the taken after the upgrade to 4.11.0 (ZAC 5.12.0); PZ-13189 holds
   Dimpact's instructions. The 4.11.0 release notes do not mention it yet. podiumd-tests covers the fix in
   `test_zac_zaakspecifiek.py::test_taak_of_a_marked_zaak_is_read_only_by_its_behandelaar` (dffe898).

## OMC's Documenten endpoint for the Berichtenbox (MOBB) scenario (integration team, 2026-11-19)

OMC downloads a bericht's bijlagen (the PDF of a brief) from the Documenten API at
`omc.settings.zgw.endpoint.documenten` (`ZGW_ENDPOINT_DOCUMENTEN`, notifynl-omc-nodep 0.17.8: "MOBB fetches real
attachment content from here"). The podiumd chart sets no default, and no environment sets it (minikube, podiumd-infra (QA),
every ExternalsPodiumD gemeente at 8fb69ad). OMC then logs "0 usable attachment(s)" and offers the bericht to the
Berichtenbox without its PDF. podiumd-tests `test_berichtenbox_bericht_is_offered_to_the_berichtenbox` (IN-3532 item 1)
fails on it on minikube.

1. A default in the podiumd chart for `omc.settings.zgw.endpoint.documenten`. Suggestion: derive it from
   `endpoint.openZaak` (its `/zaken/api/v1` replaced by `/documenten/api/v1`) when unset, so every estate that sets
   `openZaak` gets it; your call how.
2. If applicable, the 4.11.0 values-deltas.md in `charts/podiumd/docs/_UPGRADE_PATHS/`: the per-environment keys and
   values an estate needs to turn the MOBB scenario on, e.g. `endpoint.openVtb`, `auth.key.openvtb`,
   `endpoint.documenten` (unless derived), `whitelist.vtbMessage.types`, the `NOTIFY_TEMPLATEID_*_MESSAGEBOX` templates,
   `openvtb.celery.enabled` (#746), Open VTB's Open Notificaties wiring, and the Open Notificaties abonnement for OMC
   with `sendCloudevents` and typeSubstring `nl.overheid.berichten.` (podiumd-tests' bootstrap makes it on its
   environments; estates make it by hand).

Tell podiumd-tests the PR; it reruns the IN-3532 tests on minikube once podiumd-minikube deploys it.

## Automatic failover for redis-ha (podiumd-chart-24; integration team, 2026-11-23)

Gemeenten still report admin 500s and 504s on the Maykin apps (IN-2869, IN-3210: Objecten `/admin/login/`, Taiga issue
611). PRs #634 and #681 shortened the window; redis-ha still promotes no replica, so Redis is down until the old
master pod is back: seconds after a pod deletion, several minutes after a node failure (5 min toleration plus zonal disk
reattach). Background and the operator analysis: podiumd-known-issues `issues/podiumd-chart-24-*.md`
(§ "Analysis of a Sentinel fix"). Target: `feature/podiumd-4.11.0`. The design is yours; the analysis's Sentinel plus
labeller design meets these requirements if its blockers are handled.

Requirements:

1. Takeover: when the master pod or its node goes, a replica becomes master and `redis-ha-master` points at it within
   30 s, without waiting for the old pod to come back.
2. One master: `redis-ha-master` never has more than one ready endpoint, and its endpoint always reports
   `role:master`, during and after a failover. The returning old master rejoins as a replica; nothing (operator, label
   CronJob, labeller) labels it master while another pod is master.
3. Apps unchanged: apps keep connecting to `redis-ha-master:6379/<db>`; no app needs a Sentinel-aware client or new
   settings. Connections to the old master are closed once it is a replica (#681 stays).
4. Losing a sentinel with the master: the takeover also works when the failed node held one sentinel (quorum of the
   remaining two). Sentinels spread over nodes, with a PodDisruptionBudget.
5. Data: keys on the replicas at failover time survive; document the loss window of asynchronous replication.
6. One pod: redis-ha with 1 pod (minikube scaled down) renders as today, without sentinels or labeller.
7. Hosting standards as the other workloads: image in the images manifest with digest and ACR mirror, runAsNonRoot
   (#648), `automountServiceAccountToken` only where RBAC is needed (#735), emptyDir `sizeLimit` (#730), requests and
   limits, probes.
8. Upgrade: in place from 4.10.x without data loss; upgrade notes name the redis-ha restart and its duration.
9. Docs: correct `redis-ha.md` "Failover safeguards" and the "brief sentinel failover" in the 4.7.8-to-4.8.0 guide;
   state the expected outage per failure (pod, node, partition).
10. Visible: each master change shows in a log line or metric (which pod, when).

Verification by podiumd-tests (tier chaos; minikube has one node, so node tests run on podiumd-infra (QA)):

- `test_redis_ha_master_recovers_when_the_master_pod_is_deleted` changes to expect a takeover: a replica (not the
  recreated pod) is master behind `redis-ha-master` within 30 s and holds the key; sampled every second, never two
  endpoints and never an endpoint that reports `role:slave`; the old pod rejoins as a replica.
- New: the master's node is drained (podiumd-infra (QA)): takeover within 30 s.
- New: the master pod and one sentinel are deleted together: takeover within 30 s.
- `test_continuiteit_opslag.py` (Redis master restart under load): the apps' outage stays under 30 s, no READONLY
  error count on the replicas afterwards and no app connection on them; `/admin/login/` of every Maykin app answers
  without 500 or 504 after the failover (the IN-3210 symptom).
- Existing: `test_redis_ha_master_service_points_at_the_master` (#634) keeps passing.

Tell podiumd-tests the PR; it runs these tests on minikube and podiumd-infra (QA) before the merge.

## Worker liveness probes that kill working Celery workers after a Redis restart (maykin-common-1; integration team, 2026-11-23)

maykin-common's `EventLoopProbe` (0.22.0; 0.23.0 has the same code) touches the event-loop liveness file from a timer
entry of the Celery worker. When the worker loses its broker connection, Celery's `Consumer.on_close` calls
`timer.clear()`, which drops that entry; the probe is a worker bootstep and is not started again when the consumer
reconnects. The workers reconnect and keep processing tasks, but the file stays stale and the liveness probe kills
them 3 to 6 minutes after every Redis restart or failover. Seen on minikube 2026-11-23 (run 26112313161cce) for the
workers of Open Zaak, Open Klant, Open VTB and Open Inwoner. Objecten and Open Notificaties use `celery inspect ...
active` and are not affected. Details: podiumd-known-issues `issues/maykin-common-1-*.md`.

Interim fix until maykin-common starts the probe again with the consumer (the integration team reports upstream):

1. The liveness probes of `openzaak-worker`, `openklant-worker`, `openvtb-worker` and `openinwoner-worker` stop
   relying on the event-loop file, e.g. `maykin-common worker-health-check --skip-event-loop-liveness --no-skip-ping
   --broker=$CELERY_BROKER_URL` (the ping round trip checks the broker connection), or the `celery inspect ... active`
   command Objecten and Open Notificaties use. Keep thresholds that outlast a Redis failover (at least 2 minutes).
2. Remove the override once a maykin-common release with the fix is in these images; podiumd-tests reports it.

Verification by podiumd-tests: `test_no_other_container_restarts_when_redis_restarts` (tier chaos, 420 s of load after
the Redis restart) no longer lists these four workers.

Tell podiumd-tests the PR; it runs the test on minikube.

## Chart-rendered gateway routes with an admin allowlist (integration team, 2026-12-02)

Every environment now runs NGINX Gateway Fabric (Gateway API) at the edge: the SSC estates, podiumd-infra (QA) (`edge: ngf`;
Traefik is being phased out) and minikube. Each environment writes its own HTTPRoutes and its own IP allowlist for the
admin paths (an NGF `SnippetsFilter` with `allow`/`deny`, ExtensionRef'd from an `/admin` rule). A list kept by hand per
environment misses components; the chart is the only place that knows every component and its admin path.

Proposal (opt-in, for example `gateway.routes.enabled`):

1. The chart renders one HTTPRoute per enabled component: `parentRefs` from values (the environment's Gateway, e.g.
   `public-gateway` in `ingress-basic`), hostnames from the values the chart already has, backend the component's
   service (its nginx where it has one), and the `X-Forwarded-*` request headers the environments set today.
2. Each component's admin path gets its own rule with the allowlist filter; the rest of the host gets none.
3. The chart renders the `SnippetsFilter` from `gateway.adminAllowlist` (CIDRs; empty means `deny all`), in the routes'
   namespace (NGF resolves an ExtensionRef in the route's own namespace).
4. Optional, also from values: a geoblock `SnippetsPolicy` on the Gateway, with exceptions for ACME HTTP-01 and internal
   ranges, as the SSC estates do.
5. podiumd-tests checks the result per environment: `test_public_surface.py` reads the HTTPRoutes and fails when a rule
   that serves an admin path lacks the filter (profile setting `admin_allowlist_filter`).

Admin paths (to confirm per component):

| Component | Admin path |
| --- | --- |
| Open Zaak, Open Notificaties, Objecten, Objecttypen, Open Klant, Open Formulieren, Open Inwoner, Open Archiefbeheer, Open Beheer, Referentielijsten, OMC, PABC | `/admin` (Django admin; PABC and OMC: check) |
| Keycloak | `/admin` on the public host; the whole keycloak-admin host |
| Grafana | the whole host |
| ZAC | none (its beheer is in the app behind Keycloak roles) |

Open points:

- Route namespace: the chart's release namespace with the Gateway's `allowedRoutes` opened for it, or render into the
  edge namespace (needs RBAC there).
- NGF snippets must be enabled (`nginxGateway.snippetsFilters.enable` or the NGF version's equivalent); minikube may not have it.
- Source address (integration team, 2026-12-02): today the path is client -> Application Gateway/WAF -> NGF -> component, so NGF
  sees the Application Gateway's address. The allowlist needs the client address it forwards (`X-Forwarded-For`), trusted
  only from the Application Gateway subnet (`real_ip_header` with `set_real_ip_from` limited to that subnet). The future
  path, not 4.11, puts Frank!Gateway between WAF and NGF: then trust only Frank!Gateway, or move the allowlist there.
- Migration for environments that keep their own routes today: two routes for one hostname conflict; the upgrade guide
  needs a step that removes the environment's routes when `gateway.routes.enabled` is turned on.

Tell podiumd-tests the PR; it checks the routes on minikube and podiumd-infra (QA) once they deploy it.

## BRP mock: mask the API key in its request log (integration team, 2026-12-07)

podiumd-tests checks the BRP protocollering headers KISS and ZAC send by reading the BRP mock's log. The mock
(personen-mock 2.7.0) writes one ECS JSON line per request to stdout, with the received request headers in
`metadata["request.headers"]` (`Ecs:Path` is on by default; the `/var/log` file is not writable, stdout is). That
needs no chart change, but the line shows every header in clear, also `X-API-KEY` and `Authorization` when a
component sends them. The mock masks the properties named in `SensitiveProperties` (array, case-insensitive, also
inside `request.headers`): with `SensitiveProperties__0=X-API-KEY` the line shows `"X-API-KEY": "***MASKED***"`
(checked on a local 2.7.0 container).

1. In the brp-personen-mock chart: set `SensitiveProperties__0=X-API-KEY` and `SensitiveProperties__1=Authorization`
   by default, through a dedicated value (e.g. `brppersonenmock.maskedHeaders`, default those two) or `extraEnvVars`.
2. Do not switch on `Ecs__SecuredPath` for this: the secure logger adds request bodies (BSNs) and writes a second
   stdout line without masking.

Tell podiumd-tests the PR; until it is deployed, the test compares only the protocollering headers and never prints
the others.

## Chart fixes for open known issues (integration team, 2026-12-09)

Each is still open on `feature/podiumd-4.11.0` (checked 2026-12-09). Details, measurements and suggested fixes are in
podiumd-known-issues `issues/<id>-*.md`. The design is yours.

1. podiumd-chart-56 (Medium): the Maykin apps answer 502 during a rolling restart. Give the app containers a
   `preStop` wait until the pod is out of the endpoints (e.g. `sleep 10`) and a `terminationGracePeriodSeconds` above
   it plus the longest request; set it in the podiumd chart where a sub-chart has no `lifecycle` value. Check whether
   uWSGI finishes requests in progress on SIGTERM.
2. podiumd-chart-44 (Medium): Open Notificaties has no abonnement on kanaal `autorisaties`, so it does not hear of
   changed autorisaties (its view-config check fails on minikube and podiumd-infra (QA)). The estates that set the
   abonnement by hand get it refused by Open Notificaties' own callback (403, externalspodiumd-6); find that cause
   first, or the chart's abonnement fails the same way.
3. podiumd-chart-48 (Low): readiness probes for the nginx Deployments of the Maykin apps and ZAC, liveness and
   readiness for the office converter (Gotenberg `GET /health`) (COMP014.2).
4. podiumd-chart-61 (Low): monitoring-logging defines the Grafana provider `frankgateway-alerts` by default without
   its ConfigMap; Grafana logs "Cannot read directory" every scan. Render the provider only with the ConfigMap.
5. podiumd-chart-5 (Medium): the admin login on the old objecttypen hostname gets 400 from Keycloak (client
   `objecten` lacks that `redirect_uri`). Either the upgrade guide says admins log in on the objecten hostname, or an
   optional extra redirect URI for environments that still route the old host.
6. SD-10 (rest) above: the Elasticsearch image of Open Inwoner by digest, after the release-tooling PR.

Verification by podiumd-tests: 1 with the rolling-restart test on minikube and podiumd-infra (QA); 2 with
`test_view_config_checks_pass[opennotificaties]`; 3 with `podiumd-tests standards`; 4 with the log check; 5 with an
admin login on the old host. Tell podiumd-tests each PR.
