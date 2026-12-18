# Test flow

How a test run of a PodiumD environment goes, by hand or in a pipeline. podiumd-tests owns this flow: a pipeline
calls these commands in this order and keeps no rules of its own. A change to the flow is made here and in the code
first, then in the pipelines.

## Steps

| # | Step | Command | Exit codes |
|---|---|---|---|
| 1 | check-env | `podiumd-tests check-env --env <env>` | 0 healthy, 1 a finding, 5 orange with `--exit-5-on-findings` |
| 2 | smoke | `podiumd-tests run --env <env> --tier smoke` | 0 passed, 1 failed, 2 preflight failed |
| 3 | preflight | `podiumd-tests doctor --env <env> --tier <tier>` | 0 ready, 6 only bootstrap missing, 2 not ready or locked, 3 tier not allowed |
| 4 | bootstrap | `podiumd-tests bootstrap --env <env>` | 0 done, 2 a step failed, 3 not allowed |
| 5 | tier | `podiumd-tests run --env <env> --tier core\|full\|perf\|chaos` | 0 passed, 1 failed, 2 preflight failed, 4 locked |
| 6 | unbootstrap | `podiumd-tests unbootstrap --env <env>` | 0 done, 2 a step failed |

- Steps 3 to 6 only for a tier that changes the environment (core, full, perf, chaos), and only where the profile
  sets `bootstrap.allowed: true`. Elsewhere the tests that need a bootstrap skip.
- Bootstrap and unbootstrap are steps of their own; `run` does neither.
- Every bootstrap is followed by an unbootstrap, also after a failed or cancelled tier, before the environment's
  lock is released. A bootstrap never stays between runs.
- Exit 6 from step 3 is expected before step 4. Run step 3 again after step 4: it must exit 0 before step 5.
- A pipeline holds the environment's lock from step 4 to step 6.

## Results that still count (ExternalsPodiumD flow)

Every run keeps its tier's latest result in ConfigMap `podiumd-tests-results` of the environment. In the
ExternalsPodiumD flow a pipeline skips a step whose latest run still counts:

| Tier | Counts for | Only when |
|---|---|---|
| smoke | 30 hours | green, and no deploy since |
| full | 4 days | green, and no deploy since |
| check-env, core, perf, chaos | never | |

`podiumd-tests valid --env <env> --tier <tier>` exits 0 when the latest run counts, and 1 with the reason when the
tier must run. A deploy is any change of a Helm release's revision in the environment's namespaces.

By hand and on minikube and podiumd-infra (QA), every step runs.
