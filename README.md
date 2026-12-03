# podiumd-tests

## Introduction

podiumd-tests checks whether a PodiumD environment works: are the components
up, are they wired to each other, and do the user flows across them work
(a zaak, a form submission, a contactverzoek from KISS to ITA, notifications,
logins through Keycloak). It is one Python/pytest suite that runs from your
console, or from a pipeline, against one environment at a time:

- minikube (podiumd-minikube);
- the ICATT podiumd-infra AKS environments (`<name>00`, one per person);
- the SSC Twente ExternalsPodiumD environments (ontw-*, test-*).

The suite runs against any PodiumD release; see [PodiumD versions](#podiumd-versions).

## Prerequisites and setup

You need:

- Python 3.12 or newer;
- `kubectl` with a context for the environment;
- for AKS environments: `az` (logged in) and `kubelogin`, to get and use the
  kube context; with the profile's `kube.aks`, doctor rewrites the context
  when the cluster's API address changed;
- network access to the environment's URLs (for ExternalsPodiumD: the VPN, and
  `KUBECONFIG` including the cluster's kubeconfig); `podiumd-tests env routes | sudo sh`
  routes the addresses that admit only the VPN through it: ExternalsPodiumD's API servers
  and the edge of an environment with an admin IP allowlist;
- for the veraPDF tests of generated PDFs: `verapdf` on `PATH`, or Docker,
  which runs the image `verapdf/cli`; without either these tests skip. The
  container image has neither.

Install:

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/playwright install chromium   # only for UI tests
```

`pip install -e` is an editable install: a change in `src/` takes effect at
once. Rerun it after changing `pyproject.toml`; `./run_python_checks` does
this itself.

Or use the container image, which has all of it (`kubectl`, `kubelogin`, `az`,
Chromium); the `Dockerfile` shows how to run it with your kubeconfig:

```bash
docker build -t podiumd-tests .
```

## Quick start

```bash
podiumd-tests env list                        # known environments
podiumd-tests doctor --env <name>             # can a run work right now?
podiumd-tests check-env --env <name>          # is the environment healthy and set up right?
podiumd-tests bootstrap --env <name>          # once per install
podiumd-tests run --env <name> --tier smoke   # results in results/<YYYY-MM>/<run>/
```

## Workflow

1. **Profile.** An environment needs a profile in `envs/`. For a new one,
   `podiumd-tests env init <name> --estate <estate> --context <kube context>`
   drafts it from the cluster's ingresses and HTTPRoutes; review the URLs and
   secret sources (see [Environment profiles](#environment-profiles)).
2. **Doctor.** `podiumd-tests doctor --env <name>` checks read-only that the
   cluster, every URL and every secret are reachable. `run` and `bootstrap` run
   it first themselves (`--skip-doctor` skips it).
3. **Bootstrap.** After an install or reinstall, run
   `podiumd-tests bootstrap --env <name>` once. It adds test users, API
   clients, a test catalogus and test forms to the environment, and on
   minikube and podiumd-infra also wires test logins (DigiD and eHerkenning
   through a mock) into the platform's configuration. All of it stays until
   `unbootstrap` (see [Bootstrap and cleanup](#bootstrap-and-cleanup)).
4. **Run.** `podiumd-tests run --env <name> --tier <tier>`; start with `smoke`,
   then `core` or `full` (see [run and its tiers](#run-and-its-tiers)). Extra pytest arguments go after
   `--`, e.g. one file:
   `podiumd-tests run --env <name> --tier full -- tests/integration/test_sso.py`.
5. **Read the results.** Each run writes `summary.md`, `report.html`,
   `junit.xml` and `run.json` to `results/<YYYY-MM>/<timestamp>_<env>_<tier>_<runid>/`.
   What each outcome means: [results/README.md](results/README.md).
6. **Clean up.** A run deletes the data it created. After a crashed run,
   `podiumd-tests sweep --env <name>` deletes what it left behind. When an
   environment no longer needs testing, `podiumd-tests unbootstrap --env <name>`.

Exit codes: 0 pass, 1 test failures (check-env: a finding; release-criteria: not met), 2 configuration or
preflight error, 3 tier not allowed for the environment, 4 environment locked by another run.

## Which command answers what

In the order of a first run against an environment:

| Command | Question | Changes the environment |
|---|---|---|
| `env list`, `show`, `init` | Which profiles exist, what does one hold; `init` drafts a profile from the cluster's ingresses and HTTPRoutes. | no |
| `doctor --env <name>` | Can podiumd-tests run here: kube access, every URL and secret, the bootstrapped test users? | no |
| `check-env --env <name>` | Is the environment healthy and set up right? See [check-env](#check-env). | no |
| `standards --env <name>` | Does each workload meet the PodiumD hosting standards? See [standards](#standards). | no |
| `release-criteria RUN…` | Do a release candidate's runs meet the Mastertestplan's acceptance criteria? See [release-criteria](#release-criteria). | no |
| `estate-profile export`, `check`, `report` | Does an estate have a setting that a known upgrade hazard needs? See [estate-profile](#estate-profile). | no |
| `estate-profile apply`, `restore` | Give a test environment an estate profile's Keycloak master settings, and undo it. | yes: Keycloak master realm |
| `lock status`, `break` | Who holds the environment's lock; `break` removes a podiumd-tests hold. See [lock](#lock). | `break`: the lock |
| `bootstrap --env <name>` | Create the test users, clients and wiring the tests need. See [Bootstrap and cleanup](#bootstrap-and-cleanup). | yes |
| `seed-volume --env <name>` | Top up the perf tier's volume data, tagged `ptest-volume`. | yes |
| `run --env <name> --tier <tier>` | Run a tier. See [run and its tiers](#run-and-its-tiers). | yes, except `smoke` |
| `sweep --env <name>` | Delete run-tagged objects that interrupted runs left behind. See [Bootstrap and cleanup](#bootstrap-and-cleanup). | yes |
| `unseed-volume --env <name>` | Delete all volume data. | yes |
| `unbootstrap --env <name>` | Remove everything bootstrap created. See [Bootstrap and cleanup](#bootstrap-and-cleanup). | yes |

### check-env

Needs first: a profile (`env init`). No bootstrap: it runs doctor's checks itself.

`check-env` runs the tests marked `@pytest.mark.check_env(group, fix)` and doctor's checks, in about five minutes.
It needs no bootstrap and takes no lock, so it runs on every profile, smoke-only estates included; without kube access
the checks that need the cluster skip with one reason. Each finding names its check, the fact and the fix, grouped
by owner:

| Group | Checks | Owner |
|---|---|---|
| Platform | workloads, Helm replicas, pods, Jobs, resource requests, Cilium, metrics and logs, operator CRDs | hosting/platform |
| Certificates and outbound links | gateway CA bundles, security headers, cookies, CORS, certificate expiry, TLS, the apps' Service certificates, Frank!Gateway routes | hosting/platform |
| Wiring | the apps' Services and their credentials, OIDC, mail routes, API health, ZGW tokens | functioneel beheer / platform |
| Configuration data | Open Formulieren's broken-form checks | functioneel beheer |
| Test prerequisites | doctor's URLs, secrets and ZAC test users | podiumd-tests setup |

The findings go to `findings.md` in the run's results folder, next to `summary.md`. A new check gets the marker with
its group (`check_env.GROUPS`) and a fix; a check that needs bootstrap cannot have it.

### standards

Needs first: a profile with kube access (`env init`).

`standards --env <name>` prints a matrix of the environment's workloads against the hosting standard checks, each
with its COMP number: no literal secrets, probes, a startup probe, memory limits, non-root, drop ALL, a read-only
filesystem, 2 or more replicas, a PodDisruptionBudget, spread over nodes and an autoscaler. `--output <file>` writes
it to a Markdown file. The standards and the results per component live in the private podiumd-known-issues
repository, `hosting-standards/`.

### release-criteria

Needs first: the candidate's results folders and a checkout of podiumd-known-issues (default
`../podiumd-known-issues`).

`release-criteria RUN [RUN…]` tells whether runs of a release candidate meet the acceptance criteria of Dimpact's
Mastertestplan PodiumD (v1.3, ch. 4): no open finding Blokkerend, at most 2 Hoog, at most 5 Midden. A finding is open
when a run xfails with its known-issue id, also when the index has it under Fixed or Won't fix; Fixed, not released and
Fixed upstream, needs an upgrade are open sections. Its priority comes from the severity in the index (Critical
Blokkerend, High Hoog, Medium Midden, Low and Info Laag), one lower in the section Mitigated, unless the issue file's
line-1 comment sets `mtp: Blokkerend|Hoog|Midden|Laag`. For each Hoog the output shows the index's "Fix or next
step" and whether a workaround exists: the issue is in Mitigated, or its file has a Workaround or Fix or workaround
section with text. RUN is a results folder, its name or its run id; `--format md` writes Markdown for a release note.

The verdict is undecided when the counts cannot tell: an xfailed id the index lacks, a failure or error that is no
XPASS (listed as unexplained failures to investigate), a run without tests, an id in two index sections, or runs of
different chart versions. Each run shows its tier, with a warning when none is a full run. The output also lists the
ids that did not show, the index's findings without an id and its open ids that no run tested; none of them counts.
Exit 0 meets, 1 does not meet, 2 undecided or a file that cannot be read.

### estate-profile

Needs first: a smoke-only profile of the estate (`env init`, kept in podiumd-known-issues and passed with
`--envs-dir`). `check` reads what `export` wrote; `apply` needs an exported profile and your own test environment;
`restore` undoes an `apply`.

The release gate, before a PodiumD release goes to an estate: `export` reads an estate's settings read-only into a
profile, `check` lists the actions a known upgrade hazard needs (exit 1 when any), and `report` does both for many
estates into one folder. `apply` and `restore` set a profile's Keycloak master settings on your own test environment,
so the upgrade path can be tried there, and undo it. Rules and steps: [Release gate](docs/release-gate.md).

### lock

Needs first: a profile (`env init`).

`bootstrap`, `unbootstrap` and every tier except `smoke` hold the environment's lock while they run: a Lease in the
cluster and, where the profile sets `lock_file`, a lock file; where it sets `env_ledger` they also book the env
ledger. `lock --env <name>` shows the holders; `lock break --env <name>` removes the holds of podiumd-tests that a
crashed run left, never another owner's.

### run and its tiers

Needs first: a profile (`env init`) and, except for `smoke`, `bootstrap`; `smoke` needs it only for the DigiD and
eHerkenning login checks. `run` runs `doctor` itself unless `--skip-doctor`. For `perf`, `seed-volume` first gives
runs with the same volume data, so they compare.

A profile's `allowed_tiers` limits which tiers may run against that
environment. `core`, `full` and `chaos` run on pytest-xdist workers, half the machine's CPUs and at most 8; profile
setting `pytest_workers` changes that (1 runs serially).

| Tier | Runs | Changes the environment |
|---|---|---|
| `smoke` | `tests/smoke`: every component answers, logins redirect to Keycloak, components reach each other, secrets resolve. About a minute. | no |
| `core` | smoke plus the tests marked `core`: the key user flows (create a zaak, submit a form, a contactverzoek from KISS to ITA, notifications). | yes: creates test data tagged with the run and deletes it at the end |
| `full` | smoke, `tests/component` (one component's behaviour) and `tests/integration` (chains across components), except destructive tests. | yes: as `core` |
| `perf` | `tests/perf`: Locust load (API reads and writes, searches, Keycloak logins and tokens, zaken and uploads in ZAC) and a hot zaak (documents linked to one zaak at the same time), with the response-time thresholds and availability limits (no restart, roots healthy, memory below its limit) of `perf.yaml`. `--perf-ramp 2,4,8,16` adds a ramp that reports the users at which a call first passes its threshold; `--perf-soak 60m` a soak that fails when a container's RSS keeps growing. | yes: load, and test data tagged with the run that it deletes |
| `chaos` | only tests marked `destructive`: a component or SMTP stopped and recovery, changes to global settings (Open Archiefbeheer), and on a profile with setting `replicas_command` the tests that need several pods (fixture `several_replicas` switches them on once per run). Opt-in. | yes: disrupts other users meanwhile |

### Bootstrap and cleanup

Needs first: a profile (`env init`); `bootstrap` runs `doctor` itself unless `--skip-doctor`. `seed-volume` needs
`bootstrap`'s clients. `sweep` is for after a crashed `run`; `unseed-volume` and `unbootstrap` undo `seed-volume` and
`bootstrap`.

`podiumd-tests bootstrap --env <name>` creates what the tests need and a PodiumD
install lacks. Run it once after an install or reinstall, before `core`;
`smoke` needs it only for the DigiD and eHerkenning login checks. A test whose
bootstrap step is missing skips and names the step. Each step is idempotent,
so rerunning it is safe; `--step` runs one step, `--rotate` renews the
credentials.

- **Test objects** (always): API clients and tokens (Open Zaak, Open
  Notificaties, Open Klant, Objecten, Objecttypen), a test catalogus and
  zaaktype, Open Formulieren test forms, test users in Keycloak, Open
  Archiefbeheer, Open Formulieren and Open Inwoner, and the mock server in
  `infra/` (webhooks, NotifyNL, Worldline). All named `ptest-bootstrap-*`.
- **Wiring** (only with `bootstrap.wiring: true` in the profile: minikube and
  podiumd-infra): changes to the platform's own configuration, such as
  DigiD and eHerkenning through Keycloak's mock in Open Inwoner and Open
  Formulieren, Open Inwoner's CMS pages, connections and admin settings (as on
  Dimpact's acceptance: status filter, zaken without status and up to beperkt
  openbaar, registration, BRP), Open Notificaties and KISS kanalen. Each step
  stores the old state first.

Credentials go to the Secret `podiumd-tests-credentials` in the environment's
namespace.

Cleanup has two layers:

- **Bootstrap data stays** between runs, so runs reuse the users and clients.
  `podiumd-tests unbootstrap --env <name>` removes the test objects and the
  Secret, and restores the wiring.
- **Data a test creates** (zaken, partijen, submissions, ...) is deleted by
  that test at its end, pass or fail. Its name carries the run's tag, so
  `podiumd-tests sweep --env <name>` finds what a crashed run left behind.
  Sweep never touches `ptest-bootstrap-*` objects.

## Environment profiles

`envs/**/<name>.yaml` holds everything non-secret about an environment: kube
context and namespace, the base URL per component, where each secret comes
from, and the allowed tiers. Secrets are never stored here.

### Secrets

You set no secret by hand: the profile names where each one is read, and a
test whose secret is missing skips. Bootstrap's own credentials come from the
Secret `podiumd-tests-credentials`. To override a secret (e.g. in a pipeline
without cluster access), set `PODIUMD_TESTS_SECRET_<NAME>`.

- **minikube:** all from the cluster (Keycloak admin, Open Zaak's ZGW
  secret, PABC API key, KISS logboek token, OMC JWT secret); Django admin
  `admin`/`admin`.
- **podiumd-infra:** Keycloak admin and OMC JWT secret from the cluster, Open
  Zaak's ZGW secret from its database; on kees00 also Grafana's admin.
  Django admins log in through SSO.
- **ExternalsPodiumD:** only the PABC API key, read from the cluster (ontw-*
  and test-dimp, except ontw-dim2 and ontw-dim3).
  Without the Keycloak admin, bootstrap and the Keycloak and SSO tests do
  not run.

`podiumd-tests env show <name>` prints a profile, with the source of each
secret (never its value).

### Settings

`settings` holds non-secret values per environment. Those for the admin IP allowlist:

| Setting | Effect | Default |
| --- | --- | --- |
| `admin_allowlist_filter` | Name of the NGF SnippetsFilter that limits the admins to an IP allowlist; the route test checks that every Django and Keycloak `/admin`, keycloak-admin and Grafana route applies it. | none: the test skips |
| `edge_namespace` | Namespace of the edge's HTTPRoutes. | `ingress-basic` |
| `admin_probe_address` | An EER address outside the allowlist; sent as `X-Forwarded-For` from the ZAC pod to the edge Service, each admin must answer 403. Needs an edge that trusts that header from pods. | none: the test skips |
| `edge_service` | The edge's data plane Service in `edge_namespace`. | `public-gateway-nginx` |

## PodiumD versions

There is no list of supported versions and no test branches on a version
number. Tests depend on what an environment has (`@pytest.mark.requires`,
detection of each component's layout), so a missing component skips its tests
and an unknown layout fails a test. A known product bug is a strict xfail: a
release that fixes it fails the test, and the xfail is removed. Only when the
fix's component version is known does the xfail apply below that version
(`expect_ita_group_access_bug`). Each run records the chart version and image
tags read from the cluster.

## Pipelines

`--env`, `--tier`, `--results-dir` and `--envs-dir` can also be set as
`PODIUMD_TESTS_ENV`, `PODIUMD_TESTS_TIER`, ...; secrets as
`PODIUMD_TESTS_SECRET_<NAME>`. On GitHub Actions and Azure DevOps a run folds
its log into sections and publishes `summary.md` on the job page.

From another repository's GitHub Actions (e.g. podiumd-infra), call the reusable
workflow `.github/workflows/run.yml`; its header shows how. Without pipeline
rights (SCC Twente), run the container image from a machine that has access.

## Development

```bash
./run_python_checks   # ruff, shellcheck, actionlint, flake8 (wemake, plugins), yamllint, jscpd, pymarkdown, vulture, deptry, bandit, pylint, basedpyright, pytest, test overview and flows, pip-audit
git config core.hooksPath .githooks   # once per clone: commits run the checks first
```

A bare `pytest` runs only the offline unit tests in `unit_tests/`. The
environment tests in `tests/` run through `podiumd-tests run`.

Layout: `src/podiumd_tests/` holds the logic (clients, bootstrap, seeding,
CLI), `tests/` the environment tests per tier, `envs/` the profiles, `infra/`
the mock server's manifests.

## Further documentation

- [results/README.md](results/README.md): where runs are stored, what each outcome means, how to view a run.
- [MIGRATION.md](MIGRATION.md): where each test of the older suites went.
- [docs/release-gate.md](docs/release-gate.md): estate profiles, the upgrade actions an estate needs, and the
  release gate on a test environment.
- [docs/test-overview.md](docs/test-overview.md): how many tests per tier, area, source and known issue.
- [docs/flows.md](docs/flows.md): the chains across components, their steps and the tests that follow each.
- [docs/draaiboek-coverage.md](docs/draaiboek-coverage.md): which draaiboek case which test covers.
- [docs/mastertestplan.md](docs/mastertestplan.md): where the suite fits in Dimpact's Mastertestplan PodiumD, and its test focus.
- [docs/handoff/notices/README.md](docs/handoff/notices/README.md): freeze notices for the older suites' owners.
- `docs/handoff/`: open requests to other repositories; `docs/research/`: background research.
