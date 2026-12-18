# Release gate

The release gate answers two questions before a PodiumD release candidate goes to an estate (an environment that a
gemeente or the hosting party runs, such as `accp-example`):

1. **Does the estate need an action before the upgrade?** Some known upgrade hazards only bite with a certain estate
   setting. The gate reads the estate's settings, without changing anything, and lists the actions.
2. **Does the upgrade work with the estate's settings?** The gate copies those settings onto a test environment of
   our own, upgrades that environment from the estate's version to the candidate, and judges the result.

Whether the candidate as a whole meets the Mastertestplan limits is a different command, `release-criteria`
([README](../README.md#release-criteria)). Whether an environment is healthy today is `check-env`.

## The workflow at a glance

| Step | Command | Where it runs | Changes anything? | Result |
| --- | --- | --- | --- | --- |
| 0. Prepare | `env init`, `env routes` | your machine | no | an estate environment profile, VPN routes |
| 1. Export | `estate-profile export` | the estate | no (read-only) | `profile.yaml` |
| 2. Check | `estate-profile check` | your machine | no | `actions.md` |
| 3. Gate | Release Gate workflow, or by hand | the test environment | yes, only the test environment | pass or fail |
| 4. Record | `git commit` in podiumd-known-issues | your machine | no | the passed profile and its actions |

Steps 1 and 2 are enough to know which estates need an action. Step 3 proves that the upgrade works for an estate's
settings; run it for each distinct combination of findings, not for every estate.

The examples below use the estate `accp-example`, the candidate `4.11.0`, an estate on `4.10.3`, and `<qa-env>`, a
podiumd-infra (QA) environment profile of your own.

## Rules

- Never write to an estate. `estate-profile apply` and `restore` refuse every environment except minikube and
  podiumd-infra (QA) environments that are not smoke-only.
- Actions for an estate go to the integration team; nothing goes to the estate's owner or hosting party.
- Estate profiles and estate environment profiles live only in podiumd-known-issues (`estate-profiles/<env>/` and
  `estate-envs/`), never in this repository.
- Run the gate only on your own test environment, booked in the env ledger. The Release Gate workflow takes the
  environment's lock itself.

## Step 0: prepare (once per estate)

1. An estate environment profile in `../podiumd-known-issues/estate-envs/`. It is smoke-only and read-only; draft it
   with `env init` and keep `estate: externals`:

   ```bash
   podiumd-tests --envs-dir ../podiumd-known-issues/estate-envs \
       env init accp-example --estate externals --context aks-blue-accp-example
   ```

   The result looks like this:

   ```yaml
   # aks-blue-accp-example (SSC). Read-only: smoke only, and only estate-profile export through the VPN.
   estate: externals
   allowed_tiers: [smoke]
   kube:
     context: aks-blue-accp-example
     namespace: podiumd
     monitoring_namespace: monitoring
   urls: {}
   secrets: {}
   ```

2. Read-only kubectl access to the estate. Where the estate's RBAC forbids a read, that value becomes `unknown` with
   the reason; nothing fails.
3. The VPN, with the estates' API servers routed through it:

   ```bash
   podiumd-tests --envs-dir ../podiumd-known-issues/estate-envs env routes | sudo sh
   ```

4. An estate in another Azure tenant: log in to that tenant and add its kubeconfig:

   ```bash
   az login --tenant <tenant-id>
   az aks get-credentials --resource-group <rg> --name <cluster> --file ~/.kube/accp-example.kubeconfig
   kubelogin convert-kubeconfig -l azurecli --tenant-id <tenant-id> --kubeconfig ~/.kube/accp-example.kubeconfig
   export KUBECONFIG=$KUBECONFIG:~/.kube/accp-example.kubeconfig
   ```

5. Optional: the secrets `keycloak_admin_username` and `keycloak_admin_password` in the estate environment profile.
   With them, export reads Keycloak's master realm; without them it reads only Keycloak's log, and the master realm
   values become `unknown`.

## Step 1: export the estate's settings (read-only)

```bash
P=../podiumd-known-issues/estate-profiles/accp-example
podiumd-tests --envs-dir ../podiumd-known-issues/estate-envs estate-profile export \
    --env accp-example --since 24h --out $P/profile.yaml
```

Take a `--since` that covers the estate's last deploy: the log counts under `signals` look back that far.

The profile holds no secrets, hosts, URLs or user names. An excerpt:

```yaml
estate: externals
env: accp-example
exported_at: '2026-11-24T12:28:26+00:00'
source: kubectl                 # or manual, for a profile written by hand
chart:
  podiumd: 4.10.3               # the estate's version: the gate starts from it
  components: {openzaak: 1.14.2, zac: 1.0.355, ...}
cluster:
  kubernetes: v1.36.2
  nodes: unknown
  reasons:
    nodes: 'nodes is forbidden: User <reader> cannot list resource "nodes" ...'
keycloak:
  replicas: 2
  version: 26.8.1
keycloak_master:                # OTP on password grants, operator client, required actions, OTP policy
  operator_client: unknown
  direct_grant_otp: unknown
  reasons:
    operator_client: no Keycloak admin credentials in the profile
signals:                        # log counts over --since
  since: 24h
  operator_client_not_found: 0
  otp_flow_errors: 0
openformulieren:
  customer_interactions_service: openklant-api
  service_defined: present
```

## Step 2: check the profile against the candidate

```bash
podiumd-tests estate-profile check --profile $P/profile.yaml --target 4.11.0 > $P/actions.md
```

`actions.md` lists each known upgrade hazard with its status for this estate:

```markdown
# Upgrade actions: accp-example

Profile of 2026-11-24T12:28:26+00:00, podiumd chart 4.10.3, target 4.11.0.

| finding | known issue | status | action |
| --- | --- | --- | --- |
| keycloak-operator-client-under-master-otp | podiumd-chart-55 | unknown | check master's direct grant flow and whether the keycloak-operator client exists |
| openformulieren-customer-interactions-service | Jira IN-3198 | ok | none |
```

The hazards it checks:

| Finding | Action needed when |
| --- | --- |
| `keycloak-operator-client-under-master-otp` (podiumd-chart-55) | master requires OTP on password grants and has no keycloak-operator client |
| `openformulieren-customer-interactions-service` (IN-3198, from 4.9.2) | the setup configuration lacks the service the customer-interactions Job expects |

The status per finding:

- `ok`: no action.
- `action needed`: send the finding and the estate to the integration team.
- `unknown`: a value the finding needs could not be read. Get read access (or the Keycloak admin secrets) and export
  again, or ask the integration team.

### Many estates at once

`report` runs export and check for every estate profile and writes one folder per estate plus an overview:

```bash
podiumd-tests --envs-dir ../podiumd-known-issues/estate-envs estate-profile report --estate externals \
    --target 4.11.0 --out ../podiumd-known-issues/estate-profiles
```

`--envs accp-example,accp-other` limits it to those estates. `estate-profiles/README.md` then has one row per
estate; an estate that could not be read shows its error:

```markdown
| env | podiumd chart | actions needed |
| --- | --- | --- |
| accp-example | 4.10.3 | podiumd-chart-55 (unknown) |
| accp-other | 4.9.6 | podiumd-chart-55 (action needed), Jira IN-3198 (unknown) |
```

## Step 3: run the gate on your test environment

The gate needs two more files in the estate's folder, written by hand once:

| File | Holds |
| --- | --- |
| `infra.yaml` | the estate's deploy flags; every test-environment workaround the estate lacks set to `false` |
| `podiumd-overlay.yaml` | the chart values in which the estate differs from the chart defaults, without hosts or secrets |

### 3a. With podiumd-infra's Release Gate workflow (preferred)

Start podiumd-infra's Release Gate workflow with:

| Input | Example | Meaning |
| --- | --- | --- |
| `test_environment_name` | `<qa-env>` | your podiumd-infra (QA) environment; its profile needs `allowReset: true` |
| `from-version` | `4.10.3` | the profile's `chart.podiumd` |
| `estate` | `accp-example` | the folder in `estate-profiles/` |
| `candidate` | `4.11.0` | the release candidate |

The workflow holds the test environment's lock and runs, in this order:

1. Install `from-version` on the test environment, with the estate's `infra.yaml` and `podiumd-overlay.yaml`.
2. `estate-profile apply`: copy the profile's Keycloak master settings onto the test environment.
3. Upgrade the test environment to `candidate`.
4. The verdict: `podiumd-tests run --tier smoke --skip-doctor -- tests/smoke/test_cluster.py`. Exit 0 passes.
5. `estate-profile restore`: undo step 2.
6. For information only: `bootstrap`, `doctor` and the smoke tier.

### 3b. By hand

Use this when the workflow is not available, or to repeat one step.

1. Book `<qa-env>` as disruptive in the env ledger, and deploy `4.10.3` as podiumd-infra does.
2. Copy the estate's Keycloak master settings onto it. The state file keeps the old values for step 5:

   ```bash
   podiumd-tests estate-profile apply --env <qa-env> --profile $P/profile.yaml --state ~/gate-accp-example.json
   ```

3. Upgrade `<qa-env>` to `4.11.0` and wait until the deploy ends.
4. The verdict; exit 0 passes:

   ```bash
   podiumd-tests run --env <qa-env> --tier smoke --skip-doctor -- tests/smoke/test_cluster.py
   ```

5. Always restore, also after a failed step 3 or 4:

   ```bash
   podiumd-tests estate-profile restore --env <qa-env> --state ~/gate-accp-example.json
   ```

   The state file holds client secrets: delete it if restore cannot run.
6. Close the booking.

## Step 4: read and record the result

- **Pass:** commit the profile and `actions.md` in the estate's folder in podiumd-known-issues, with a link to the
  gate run.
- **Fail, for a profile with `action needed`:** the gate has reproduced the hazard. The action in `actions.md` is the
  workaround for this estate until a chart with the fix is released.
- **Fail, without an action:** a new upgrade problem; investigate it as a test failure.

Later, to see whether an estate changed since its passed profile (drift), export to a temporary file and compare:

```bash
podiumd-tests --envs-dir ../podiumd-known-issues/estate-envs estate-profile export \
    --env accp-example --since 24h --out /tmp/accp-example.yaml
diff $P/profile.yaml /tmp/accp-example.yaml
```

A change under `chart`, `keycloak` or `keycloak_master` needs a new check (step 2).

## Exit codes

| Command | 0 | 1 | 2 | 3 | 4 |
| --- | --- | --- | --- | --- | --- |
| `export` | written | | profile or cluster error | | |
| `check`, `report` | no action | action needed or unknown | invalid input, or an environment failed | | |
| `apply` | applied | | invalid profile, refused environment, state file exists, lock held | Keycloak admin failed | |
| `restore` | restored | | refused environment, lock held | Keycloak admin failed | state file missing or wrong |
