---
name: coordination-podiumd-minikube
description: Coordinate with the podiumd-minikube agent before disruptive actions on the shared live minikube
metadata:
  type: feedback
---

# Coordination with podiumd-minikube

The podiumd-minikube agent works on the same live minikube at the same time: it changes its chart and redeploys, and keeps the configuration as close as possible to ExternalsPodiumD and podiumd-infra. The user asked to coordinate so the two agents do not interfere (2026-10-07).

**Why:** its deploys deleted podiumd-tests' credentials Secret twice, and its restarts and configuration changes broke running tests; podiumd-tests' bootstrap changes shared configuration it also manages.

**How to apply:**

- Book every use of kees00 or minikube beyond smoke and single reruns in the env ledger first (Kees, 2026-11-18):
  `E=../podiumd-local-review/.claude/skills/env-ledger/env-ledger.py`; `$E check ENV --for 45m [--resets]
  [--disruptive]`, then `$E book ENV --agent podiumd-tests --what ... --for ... --start`, `heartbeat` during long
  runs, `done` afterwards (SKILL.md there). The locks below stay. The CLI books, beats and closes its own disruptive
  booking wherever it takes the lock (profile setting `env_ledger`); book by hand only for other work.
  - Book by hand as soon as the work is planned, also when the CLI will book the run itself: when asking another
    agent for a rebuild or deploy, book the slot after its booking in the same step (Kees, 2026-11-24, after a
    rebuild of kees00 for helm-charts #754 was requested without a podiumd-tests booking). The CLI's booking starts only with the run.
    A run joins a hand booking only when `PODIUMD_TESTS_BOOKING` names its id; any other conflicting booking,
    also another podiumd-tests session's, refuses it.
- Where to run: chart and deploy tests, unmerged branches, fresh installs and resets on minikube; estate-like full
  tiers, load, chaos and hosting-standards checks on kees00; smoke and single reruns on either. Spread own full
  tiers over both.
- Disruptive actions take the lock file `.minikube-lock` in the folder that holds podiumd-tests (one line: who, what, start time) and release it afterwards; if another agent holds it, wait or message it. podiumd-tests' CLI does this itself for `bootstrap`, `unbootstrap` and non-smoke runs when the profile sets `settings.lock_file`.
- Disruptive for podiumd-tests: bootstrap, unbootstrap, `--rotate`, write-heavy test runs. Not disruptive: read-only checks and smoke tests.
- Send the podiumd-minikube session a short message (SendMessage) before and after a disruptive action, and before changing anything it might also configure.
- Ownership (user, 2026-10-07): anything for setup and deploys belongs to podiumd-minikube (what QA/podiumd-infra and ExternalsPodiumD deploy); anything for testing, including seeding and test cleanup, belongs to podiumd-tests (what TA and ExternalsPodiumD's testing do, e.g. `seed-omgeving.sh`, `seed-identities.sh`). podiumd-tests owns `ptest-bootstrap-*` objects, the Secret `podiumd-tests-credentials` and its PLAN.md §4 A2 wiring, which never overrides an environment owner's configuration.
  - podiumd-minikube provides: the components, their links to each other, ingress, the Keycloak clients and client roles of the podiumd chart's realm config (`charts/podiumd/templates/keycloak-podiumd-realm-config.yaml` in helm-charts), the Open Notificaties kanalen and filters of ExternalsPodiumD and podiumd-infra (`notifications_kanalen_config`, re-applied on every deploy), and Frank!Gateway with OpenBao (opt-in profile `frankgateway`).
  - podiumd-tests' bootstrap adds and removes: test users, test clients and tokens, realm roles, the DigiD/eHerkenning OIDC configuration, OI CMS pages and contact form, Open Formulieren test forms, KISS kanalen. It may add Open Notificaties kanalen beyond podiumd-minikube's, and never removes those. podiumd-tests deploys the mock server (webhook callbacks, NotifyNL, Worldline) from its own `infra/`.
  - Neither: eSuite (external), Alertmanager routes.
- A new opt-in bootstrap step that changes a component's configuration on minikube (e.g. linking a service in an app's
  admin settings) gets podiumd-minikube's yes before it is first applied, even when it records and restores (podiumd-minikube,
  2026-11-14).
- Findings in podiumd-minikube go into the handoff file, never as direct changes to that repository or its live configuration.

Related: [[feedback-handoff-docs]], [[reuse-existing-logic]].
