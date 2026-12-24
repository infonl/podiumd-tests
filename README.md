# podiumd-tests

Pytest suite that checks whether a PodiumD environment works: components up, wired to each other, and the user
flows across them (zaak, form submission, contactverzoek KISS to ITA, notifications, Keycloak logins). It runs from
your console or a pipeline against one environment: minikube, a podiumd-infra AKS environment (`<name>00`) or an
SSC Twente ExternalsPodiumD environment (ontw-*, test-*).

## Setup

Needs Python 3.12+, `kubectl` with a context for the environment, and for AKS `az` (logged in) and `kubelogin`.
ExternalsPodiumD and admin pages behind an IP allowlist need the VPN. `podiumd-tests env routes` prints the route
commands for those addresses of every profile (`--env <name>` for one, `--device` when the VPN is not the tun device
that routes the admin allowlist); pipe them to `sudo sh` (Linux, macOS), again after each VPN reconnect or rebuilt
environment. When the allowlist does not admit the VPN's IPv6 source, doctor warns and the run uses IPv4
(Linux; `PODIUMD_TESTS_IPV4_ONLY=1` forces it). The veraPDF tests need `verapdf` or Docker, else they skip.

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/playwright install chromium   # UI tests only
```

Or the container image (`docker build -t podiumd-tests .`; the `Dockerfile` shows how to run it).

## Quick start

```bash
podiumd-tests env list                        # profiles: allowed tiers, mock server, wiring
podiumd-tests doctor --env <name>             # can a run work here?
podiumd-tests bootstrap --env <name>          # once per install
podiumd-tests run --env <name> --tier smoke   # results in results/<YYYY-MM>/<run>/
```

`<qa-env>` stands for a podiumd-infra (QA) environment profile in `envs/podiumd-infra/`.

Extra pytest arguments go after `--`: `podiumd-tests run --env <name> --tier full -- tests/integration/test_sso.py`.
Each run writes `summary.md`, `report.html`, `junit.xml` and `run.json`; outcomes: [results/README.md](results/README.md).

Exit codes: 0 pass, 1 test failures (check-env: a finding; release-criteria: not met), 2 configuration or preflight
error, 3 tier not allowed, 4 environment locked, 6 (`doctor`) only bootstrap missing. `run` and `check-env` with `--exit-5-on-findings` exit 5 when the
outcome is orange.

Each run has one outcome, in `run.json` and `summary.md`: green (passed, also with known defects that have a report id; `summary.md`
lists them), orange (passed with a known-defect result that names no report id, or check-env findings that do not
block) or red (failed; an unreachable component; a check-env finding that blocks: a
failed doctor check, workloads not ready, unhealthy pods, failed Jobs; a deploy during the run, exit 1).
`run.json` lists the Helm releases of the environment's namespaces (`kube.namespace` and
`kube.monitoring_namespace` of the profile) at the start and the end of the run, as `helm list` names them:
`helm.start`, `helm.end` and `helm_changed_during_run`.

`junit.xml` is written for a test viewer that shows no properties: the message of a known defect starts with
"known defect: ", and each testcase's `system-out` gives the skip reason or known defect, then the scenario, the
sources and the check-env fix. `junit-executed.xml` beside it holds only the tests that ran: publish that one to a
viewer that counts skipped tests against the pass percentage (Azure DevOps' Tests tab).

## Which command answers what

| Command | Question | Writes |
|---|---|---|
| `env list`, `show`, `init`, `routes` | Profiles; `init` drafts one from the cluster; `routes` prints the VPN routes | no |
| `doctor` | Can podiumd-tests run here: kube access, URLs, secrets, test users? With `--tier`: can that tier start (allowed; for a writing tier the lock free and bootstrap in place)? | no |
| `check-env` | Is the environment healthy and set up right? | no |
| `standards` | Does each workload meet the hosting standards? | no |
| `release-criteria RUN…` | Do a candidate's runs meet the Mastertestplan criteria? | no |
| `estate-profile export`, `check`, `report` | Does an estate need an action for a known upgrade hazard? | no |
| `estate-profile apply`, `restore` | Put an estate's Keycloak master settings on a test environment, and undo it | yes |
| `lock status`, `break` | Who holds the environment's lock; `break` removes a crashed podiumd-tests hold | `break` |
| `bootstrap`, `unbootstrap` | Create or remove the test users, clients and wiring | yes |
| `seed-volume`, `unseed-volume` | Top up or delete the perf tier's volume data | yes |
| `run --tier <tier>` | Run a tier | yes, except `smoke` |
| `sweep` | Delete run-tagged data that crashed runs left | yes |

### run and its tiers

`allowed_tiers` in the profile limits the tiers. `run` runs `doctor` first unless `--skip-doctor`. A failed check
stops the run, except a URL check of a component other than Keycloak: the tests that require that component skip with
doctor's reason, its `test_root_answers` fails, and the run exits non-zero. Every tier except
`smoke` needs `bootstrap`. `smoke`, `core`, `full`, `chaos` and `check-env` run on pytest-xdist workers (half the
CPUs, at most 8, and at least 4 when the cluster is not on this machine; profile setting `pytest_workers`). `perf`
runs serially: parallel tests would change the response times it measures.

| Tier | Runs |
|---|---|
| `smoke` | `tests/smoke`: components answer, logins redirect to Keycloak, components reach each other. Read-only, about a minute. |
| `core` | smoke plus the key user flows (marker `core`). |
| `full` | smoke, `tests/component` and `tests/integration`, except destructive tests. |
| `perf` | `tests/perf`: Locust load and a hot zaak against the thresholds in `perf.yaml`; `--perf-ramp 2,4,8`, `--perf-soak 60m`. |
| `chaos` | only `destructive` tests: stopped components and recovery, global setting changes. Disrupts other users. |

Tests delete the data they create, pass or fail; its names carry the run tag, so `sweep` finds what a crash left.

```bash
podiumd-tests run --env <qa-env> --tier full                                  # whole tier
podiumd-tests run --env <qa-env> --tier full -- tests/integration/test_sso.py # one file
podiumd-tests run --env <qa-env> --tier full -- -k admin_logout               # tests by name
podiumd-tests run --env <qa-env> --tier full -- --component omc              # every test that needs OMC
podiumd-tests run --env minikube --tier perf -- --perf-ramp 2,4,8             # load ramp
podiumd-tests run --env minikube --tier full --extra-tests <dir>              # plus the tier's tests in <dir>
```

`--extra-tests` (repeatable) runs test files kept outside this repository with the suite's fixtures and markers;
give them file names no test here uses.

`--component` (repeatable) selects by the tests' `requires` markers, in every test directory: OMC's own tests in
`tests/component/omc/` are 2 scenarios, the chains through OMC in `tests/integration/` and `tests/smoke/` many more.
`docs/test-overview.md` counts them per component. In the perf tier it also limits the API load to those components' endpoints.

### check-env

Runs the tests marked `@pytest.mark.check_env(group, fix)` and doctor's checks in about five minutes, without
bootstrap or lock, so also on smoke-only estates. Findings go to `findings.md` per owner: platform, security and
outbound links, wiring, configuration data, test prerequisites. A component doctor cannot reach is one finding
(`url <component>`); the checks that require it skip.

```bash
podiumd-tests check-env --env test-dimp   # prints the findings; results/<YYYY-MM>/<run>/findings.md
```

A tier that follows a check-env of the same build leaves those tests out with `run --without-check-env`.

### standards

Prints the workloads against the hosting standard checks (COMP numbers); `--output <file>` writes Markdown. The
standards and results per component live in podiumd-known-issues, `hosting-standards/`.

```bash
podiumd-tests standards --env <qa-env> --output /tmp/<qa-env>-standards.md
```

### release-criteria

`release-criteria RUN…` (a results folder, its name or run id) applies the Mastertestplan PodiumD v1.3 ch. 4 limits:
no open Blokkerend, at most 2 Hoog, at most 5 Midden. Findings are the known-issue ids the runs xfail, ranked by
their severity in podiumd-known-issues (one lower when Mitigated; `mtp:` in the issue file's first line overrides).
A finding whose issue file has `accepted: <who>, <YYYY-MM-DD>, <release>: <reason>` for the runs' chart version is
listed as an accepted risk and not counted; the verdict then reads "meets, with accepted risks" (exit 0).
Undecided (exit 2) when the counts cannot tell: an unknown id, a failure without id, runs of different chart
versions. `--format md` writes a release note section.

Pass the full and chaos runs of the candidate, by folder or run id; podiumd-known-issues is read from
`../podiumd-known-issues` unless `--known-issues` says otherwise:

```bash
podiumd-tests release-criteria 2612030845ec48 26120312346a76            # run ids under results/
podiumd-tests release-criteria results/2026-12/20261203-084545_kees00_full_2612030845ec48 \
    results/2026-12/20261203-123449_kees00_chaos_26120312346a76 --format md > release-note.md
```

### estate-profile

The release gate: [docs/release-gate.md](docs/release-gate.md).

```bash
podiumd-tests --envs-dir ../podiumd-known-issues/estate-envs estate-profile export --env <estate> --out profile.yaml
podiumd-tests estate-profile check --profile profile.yaml --target 4.11.0
```

### lock

`bootstrap`, `unbootstrap` and every tier except `smoke` hold the environment's lock: a Lease in the cluster, plus
a lock file and an env ledger booking where the profile sets `lock_file` and `env_ledger`. A conflicting booking
refuses the run (exit 4), except the booking `PODIUMD_TESTS_BOOKING` names: one made by hand for this work, which the
run joins.

```bash
podiumd-tests lock --env <qa-env>       # who holds the lock
podiumd-tests lock break --env <qa-env> # remove a hold a crashed podiumd-tests run left
```

## Bootstrap

`bootstrap` creates what the tests need and an install lacks, and records who ran it, when and with which steps in
ConfigMap `podiumd-tests-bootstrap` (`kubectl get configmap podiumd-tests-bootstrap -o yaml`; `doctor --tier` prints
it; `unbootstrap` removes it); steps are idempotent (`--step` runs one, `--rotate`
renews credentials). A test whose step is missing fails and names it; one whose step the profile does not allow
skips.

Bootstrap runs only where the profile sets `bootstrap.allowed: true`; elsewhere it is refused and tests that need it
skip. Bootstrap and unbootstrap are steps of their own, and every bootstrap is followed by an unbootstrap: see
[docs/test-flow.md](docs/test-flow.md).

- Test objects: API clients and tokens, a test catalogus and zaaktype, test forms, test users, the mock server in
  `infra/`. All named `ptest-bootstrap-*`; credentials in the Secret `podiumd-tests-credentials`. Profile setting
  `mock_server: "false"` leaves the mock server out; the tests that need it skip.
- Wiring, only with `bootstrap.wiring: true` (minikube, podiumd-infra): DigiD, eHerkenning and eIDAS through a mock,
  Open Inwoner's CMS pages and settings, Open Notificaties and KISS kanalen. Each step stores the old state;
  `unbootstrap` restores it.

```bash
podiumd-tests bootstrap --env minikube                             # all steps
podiumd-tests bootstrap --env <qa-env> --step openzaak-client      # one step
podiumd-tests sweep --env <qa-env> --older-than 6h --dry-run       # what crashed runs left
podiumd-tests seed-volume --env <qa-env> --scale perf              # perf tier volume data
podiumd-tests unbootstrap --env minikube                           # remove everything bootstrap made
```

## Environment profiles

`envs/**/<name>.yaml`: kube context and namespace, allowed tiers, where each secret is read, `settings`, and the URLs
that differ from the cluster's: a run adds the URL of each deployed component from the cluster's Ingresses and
HTTPRoutes; a deployed component without a host of its own gets the URL of the component its setting
`<component>_gateway` names (`zaakbrug_gateway: inway`: podiumd 4.11.0 serves ZaakBrug's SOAP paths only through
Frank!Gateway). Secrets are never stored there; a missing one skips its tests; `PODIUMD_TESTS_SECRET_<NAME>` overrides
one. `env show <name>` prints a profile with each secret's source.

```bash
podiumd-tests env show <qa-env>                                     # URLs, settings, secret sources
podiumd-tests env init ontw-new --estate externals --context aks-blue-ontw-new   # draft a profile
podiumd-tests env routes | sudo sh                                  # VPN routes (Linux, macOS)
```

Settings for the admin IP allowlist test:

| Setting | Effect | Default |
| --- | --- | --- |
| `admin_allowlist_filter` | NGF SnippetsFilter every admin route must apply | none: skip |
| `admin_probe_address` | Address outside the allowlist, sent as `X-Forwarded-For` from the ZAC pod; each admin answers 403 | none: skip |
| `edge_namespace` | Namespace of the edge's HTTPRoutes | `ingress-basic` |
| `edge_service` | The edge's data plane Service | `public-gateway-nginx` |

## PodiumD versions

No supported-version list: tests follow what an environment has (`@pytest.mark.requires`), so a missing component
skips. A known product bug is a strict xfail; once a release fixes it the test fails and the xfail goes, or applies
only below the fixed version. Each run records the chart version and image tags.

## Pipelines

Options can be set as `PODIUMD_TESTS_ENV`, `PODIUMD_TESTS_TIER`, ...; on GitHub Actions and Azure DevOps a run
folds its log and publishes `summary.md`. Other repositories call `.github/workflows/run.yml` (see its header).

## Development

```bash
./run_python_checks                   # all linters, type checks and the unit tests
git config core.hooksPath .githooks   # once per clone: commits run the checks first
```

A bare `pytest` runs the offline `unit_tests/`. Logic lives in `src/podiumd_tests/`, environment tests in `tests/`,
profiles in `envs/`, the mock server in `infra/`.

## Further documentation

- [results/README.md](results/README.md): run storage and outcomes.
- [docs/release-gate.md](docs/release-gate.md): estate profiles and the release gate.
- [docs/test-overview.md](docs/test-overview.md), [docs/flows.md](docs/flows.md),
  [docs/draaiboek-coverage.md](docs/draaiboek-coverage.md), [docs/mastertestplan.md](docs/mastertestplan.md).
- [MIGRATION.md](MIGRATION.md): where each test of the older suites went.
- `docs/handoff/`: open requests to other repositories; `docs/research/`: background.
