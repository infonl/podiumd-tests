# Release gate

Before a PodiumD release goes to an estate (an environment a customer or hosting party runs):

1. Does the estate have a setting that a known upgrade hazard needs? `estate-profile export` reads its settings
   read-only into a profile; `estate-profile check` evaluates the hazards; `report` does both for many estates.
2. Does the upgrade path work with those settings? The gate installs the estate's version on your own test
   environment, applies the profile's Keycloak settings, upgrades to the candidate and judges the result.

Whether the candidate meets the Mastertestplan limits is `release-criteria`
([README](../README.md#release-criteria)); whether an environment is healthy today is `check-env`
([README](../README.md#which-command-answers-what)).

## Rules

- Never write to an estate: `apply` and `restore` refuse anything but non-smoke-only minikube and podiumd-infra
  environments.
- Actions for an estate go to Kees; nothing goes to the estate's owner or hosting party.
- Estate profiles and estate environment profiles live only in podiumd-known-issues (`estate-profiles/<env>/`,
  `estate-envs/`), never here.
- Run the gate on your own test environment only, booked in the env ledger; the Release Gate workflow holds it itself.

## Prerequisites

- A smoke-only profile per estate with `estate: externals` in `../podiumd-known-issues/estate-envs/` (draft with
  `env init`), passed with `--envs-dir`; a profile for your test environment in `envs/podiumd-infra/`.
- Read-only kubectl access per estate; a read RBAC forbids becomes `unknown` with its reason.
- The VPN, with the estates' API servers routed through it:
  `podiumd-tests --envs-dir ../podiumd-known-issues/estate-envs env routes | sudo sh`.
- An estate in another tenant: `az login --tenant <id>`, `az aks get-credentials ... --file ~/.kube/<estate>.kubeconfig`,
  `kubelogin convert-kubeconfig -l azurecli --tenant-id <id> --kubeconfig <that file>`, and add it to `KUBECONFIG`.
- Optional: secrets `keycloak_admin_username` and `keycloak_admin_password` let export read Keycloak's master realm;
  without them it uses the Keycloak log.

## Folder of an estate

`../podiumd-known-issues/estate-profiles/<env>/`:

| File | Written by | Read by |
| --- | --- | --- |
| `profile.yaml` | `export` (or by hand, `source: manual`) | `check`, `apply` |
| `actions.md` | `check` | Kees |
| `infra.yaml` | by hand: the estate's deploy flags; every test-environment workaround it lacks set to `false` | Release Gate workflow |
| `podiumd-overlay.yaml` | by hand: chart values that differ from the defaults, no hosts or secrets | Release Gate workflow |

A profile holds no secrets, hosts, URLs or user names. Any value can be `unknown`, with the reason under its
section's `reasons`. Sections: `chart`, `cluster`, `keycloak`, `keycloak_master` (OTP on password grants, operator
client, required actions, OTP policy), `signals` (log counts over `--since`), `openformulieren`.

## Findings

| Finding | Action needed when |
| --- | --- |
| `keycloak-operator-client-under-master-otp` (podiumd-chart-55) | master requires OTP on password grants and has no keycloak-operator client |
| `openformulieren-customer-interactions-service` (IN-3198, from 4.9.2) | the setup configuration lacks the service the customer-interactions Job expects |

## Exit codes

| Command | 0 | 1 | 2 | 3 | 4 |
| --- | --- | --- | --- | --- | --- |
| `export` | written | | profile or cluster error | | |
| `check`, `report` | no action | action needed or unknown | invalid input, or an environment failed | | |
| `apply` | applied | | invalid profile, refused environment, state file exists, lock held | Keycloak admin failed | |
| `restore` | restored | | refused environment, lock held | Keycloak admin failed | state file missing or wrong |

## A. One estate

```bash
P=../podiumd-known-issues/estate-profiles/<env>
podiumd-tests --envs-dir ../podiumd-known-issues/estate-envs estate-profile export --env <env> --since 24h \
    --out $P/profile.yaml
podiumd-tests estate-profile check --profile $P/profile.yaml --target <candidate> > $P/actions.md
```

Take a `--since` that covers the estate's last deploy.

## B. Many estates

```bash
podiumd-tests --envs-dir ../podiumd-known-issues/estate-envs estate-profile report --estate externals \
    --target <candidate> --out ../podiumd-known-issues/estate-profiles
```

`--envs a,b` limits it to named profiles. `README.md` gets one row per estate; one that cannot be read gets its error.

## C. The gate: Release Gate workflow

Run podiumd-infra's Release Gate with `test_environment_name` (yours, `allowReset: true`), `from-version` (the
profile's `chart.podiumd`), `estate` and `candidate`. It holds the test environment's lock and runs: install
`from-version`, `estate-profile apply`, upgrade to `candidate`, the verdict
(`run --tier smoke --skip-doctor -- tests/smoke/test_cluster.py`), `estate-profile restore`, then bootstrap,
doctor and smoke for information.

## D. The gate by hand

1. Book `<test-env>` as disruptive; deploy `from-version` as podiumd-infra does.
2. `podiumd-tests estate-profile apply --env <test-env> --profile <profile> --state ~/gate-<estate>.json`
3. Upgrade to `candidate` and wait for the deploy to end.
4. Verdict, exit 0 passes: `podiumd-tests run --env <test-env> --tier smoke --skip-doctor -- tests/smoke/test_cluster.py`
5. Always restore: `podiumd-tests estate-profile restore --env <test-env> --state ~/gate-<estate>.json`. The state
   file holds client secrets; delete it if restore cannot run.
6. Close the booking.

## Reading the results

- `action needed`: send the action and estate to Kees. `unknown`: get read access and export again, or ask Kees.
- A failing gate on a profile that needs an action reproduces the hazard; the action is the workaround until a fixed
  chart is released.
- Commit the passing profile and `actions.md` to the estate's folder, with the gate run's link.
- Drift: export again to a temporary file and `diff` it with the passing profile; a change in `chart`, `keycloak` or
  `keycloak_master` needs a new check.
