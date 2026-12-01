# Handoff to helm-charts

Open items for the helm-charts session. Delete an item when it is done; delete the file when nothing is open.

## Known issues to fix in PodiumD 4.11.0 (Kees, 2026-11-17)

1. SD-10 (rest), Medium: `openinwoner.eck-elasticsearch.image` with digest
   (`docker.elastic.co/elasticsearch/elasticsearch:9.2.0@sha256:...`). Not in the 4.11.0 batch (Kees): first a release-tooling
   PR on main (one image string, the repository at 9.2.0 and 8.19.24, ACR mirror name elasticsearch/elasticsearch),
   then the pin; send podiumd-tests the PR number.

## Release note for PodiumD 4.11.0 (podiumd-tests, 2026-11-18)

1. ZAC 5.8.0 to 5.10 put completed taken of zaakspecifiek geautoriseerde zaken back in ZAC's Solr index, so they show
   in "Aan mij toegewezen taken", Mijn taken, the taken werkvoorraad and the taken search (PZ-13176, ZAC #6920). ZAC
   5.11.0 fixes the cause (#7595), but the stale taken stay until the taken are reindexed. An estate that ran
   PodiumD 4.10.x (ZAC 5.9.x) needs a reindex of the taken after the upgrade to 4.11.0 (ZAC 5.12.0); PZ-13189 holds
   Dimpact's instructions. The 4.11.0 release notes do not mention it yet. podiumd-tests covers the fix in
   `test_zac_zaakspecifiek.py::test_taak_of_a_marked_zaak_is_read_only_by_its_behandelaar` (dffe898).

## OMC's Documenten endpoint for the Berichtenbox (MOBB) scenario (Kees, 2026-11-19)

OMC downloads a bericht's bijlagen (the PDF of a brief) from the Documenten API at
`omc.settings.zgw.endpoint.documenten` (`ZGW_ENDPOINT_DOCUMENTEN`, notifynl-omc-nodep 0.17.8: "MOBB fetches real
attachment content from here"). The podiumd chart sets no default, and no environment sets it (minikube, kees00,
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

## Automatic failover for redis-ha (podiumd-chart-24; Kees, 2026-11-23)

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

Verification by podiumd-tests (tier chaos; minikube has one node, so node tests run on kees00):

- `test_redis_ha_master_recovers_when_the_master_pod_is_deleted` changes to expect a takeover: a replica (not the
  recreated pod) is master behind `redis-ha-master` within 30 s and holds the key; sampled every second, never two
  endpoints and never an endpoint that reports `role:slave`; the old pod rejoins as a replica.
- New: the master's node is drained (kees00): takeover within 30 s.
- New: the master pod and one sentinel are deleted together: takeover within 30 s.
- `test_continuiteit_opslag.py` (Redis master restart under load): the apps' outage stays under 30 s, no READONLY
  error count on the replicas afterwards and no app connection on them; `/admin/login/` of every Maykin app answers
  without 500 or 504 after the failover (the IN-3210 symptom).
- Existing: `test_redis_ha_master_service_points_at_the_master` (#634) keeps passing.

Tell podiumd-tests the PR; it runs these tests on minikube and kees00 before the merge.

## Worker liveness probes that kill working Celery workers after a Redis restart (maykin-common-1; Kees, 2026-11-23)

maykin-common's `EventLoopProbe` (0.22.0; 0.23.0 has the same code) touches the event-loop liveness file from a timer
entry of the Celery worker. When the worker loses its broker connection, Celery's `Consumer.on_close` calls
`timer.clear()`, which drops that entry; the probe is a worker bootstep and is not started again when the consumer
reconnects. The workers reconnect and keep processing tasks, but the file stays stale and the liveness probe kills
them 3 to 6 minutes after every Redis restart or failover. Seen on minikube 2026-11-23 (run 26112313161cce) for the
workers of Open Zaak, Open Klant, Open VTB and Open Inwoner. Objecten and Open Notificaties use `celery inspect ...
active` and are not affected. Details: podiumd-known-issues `issues/maykin-common-1-*.md`.

Interim fix until maykin-common starts the probe again with the consumer (Kees reports upstream):

1. The liveness probes of `openzaak-worker`, `openklant-worker`, `openvtb-worker` and `openinwoner-worker` stop
   relying on the event-loop file, e.g. `maykin-common worker-health-check --skip-event-loop-liveness --no-skip-ping
   --broker=$CELERY_BROKER_URL` (the ping round trip checks the broker connection), or the `celery inspect ... active`
   command Objecten and Open Notificaties use. Keep thresholds that outlast a Redis failover (at least 2 minutes).
2. Remove the override once a maykin-common release with the fix is in these images; podiumd-tests reports it.

Verification by podiumd-tests: `test_no_other_container_restarts_when_redis_restarts` (tier chaos, 420 s of load after
the Redis restart) no longer lists these four workers.

Tell podiumd-tests the PR; it runs the test on minikube.

## Warn about a required objecttype whose published schema differs from the chart's (podiumd-chart-42; Kees, 2026-12-01)

#729 gives Productaanvraag-Dimpact `anyOf`, but only a new install gets it: an upgraded estate keeps its published
version with `oneOf` unless it lists the type in `objecten.create_required_objecttypen_job.updateExistingVersions`
(4.10.3-to-4.11.0 guide, step C2, optional). Without it, Objecten keeps refusing a productaanvraag for a vestiging.
minikube (upgraded) showed this on 2026-12-01, kees00 on 2026-11-30 (4.10.2 upgraded to 4.11.0); podiumd-minikube's opt-in published version 2 ("schema changed").
Helm cannot see Objecten's published versions, but the `create-required-objecttypen` Job can, and it runs on every
deploy.

1. In the Job: for each required objecttype whose latest published version's schema differs from the chart's and that
   is not in `updateExistingVersions`, log one WARNING line naming the type, its UUID and the fix ("add it to
   objecten.create_required_objecttypen_job.updateExistingVersions; upgrade guide C2"). The Job stays green.
2. Mention the warning in step C2 of the upgrade guide.

podiumd-tests' `check-env` reports the same mismatch for Productaanvraag-Dimpact
(`test_productaanvraag_schema_is_the_charts`). Tell podiumd-tests the PR; it verifies the warning on an estate upgraded
from 4.10.x without the opt-in (kees00 built as 4.10.2, then upgraded).
