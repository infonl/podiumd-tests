# podiumd-tests and the Mastertestplan PodiumD

Dimpact's Mastertestplan PodiumD (MTP, version 1.3, August 2026) sets the test levels, the acceptance criteria and the
test focus for PodiumD releases. This page says where podiumd-tests fits in it. The MTP itself holds no test cases;
the regression sheet per release does (for 4.10: [research/regressietestscript-4.10.md](research/regressietestscript-4.10.md)).

## Where the suite fits

| MTP test | Who and where | podiumd-tests |
| --- | --- | --- |
| LST, leverancierssysteemtest | the supplier, on its own environments | not ours; upstream suites run there |
| CAT, componentacceptatietest | component PO with municipalities, Dimpact T | `tests/component`, one component's behaviour |
| IRT, integratieregressietest | productspecialisten, Dimpact A, every release | the `full` tier: `tests/component` plus `tests/integration` (chains across components) and the regression sheet of the release |
| Smoke test after a patch | productspecialisten, Dimpact A; a subset of the IRT | the `smoke` tier, about a minute |
| Integration test of the integratieteam | all koppelingen listed on the release page, ticked off as a checklist | `tests/integration` and the smoke checks that components reach each other |
| RAT, release-acceptatietest | lead municipalities, then all, on their A environment | not run by us on estates: the release gate checks an estate's upgrade hazards read-only ([release-gate.md](release-gate.md)) |
| Preproductietest | each municipality, under its own control | not ours |

One of the MTP's goals is: "Integratie regressie test binnen PodiumD is geautomatiseerd, en wordt bij elke nieuwe
release geactualiseerd". That is what the `full` tier does: each release's regression sheet is mapped to tests, and a
case without a test is listed with its reason.

## Test focus

The MTP gives four quality attributes extra attention. The suite covers them as follows:

| Attribute | In podiumd-tests |
| --- | --- |
| Functionality and usability | component and integration tests per regression sheet; WCAG scan of the portal, the forms, ZAC and KISS |
| Security | logins through Keycloak, refusal of anonymous and forged requests, admin IP allowlist and geoblock at the edge, secrets only from Secrets, upload virus scan, security headers |
| Integration | `tests/integration`: forms to zaken, portal to Open Klant, KISS to ITA, notifications, archiving to ZAC |
| Performance | the `perf` tier: Locust load with response-time thresholds, a ramp and a soak |

Attributes the MTP gives less attention get some anyway, because a failure in them shows up in the same runs:

- Continuity: the `chaos` tier stops components and SMTP, and checks that the rest keeps
  working and catches up.
- Manageability and efficiency: metrics per component (rate, errors, duration), unexpected error lines in the logs,
  probes, disruption budgets and memory limits.

## Findings

The MTP registers findings in Jira with the priorities Blokkerend, Hoog, Midden and Laag. podiumd-tests registers them
as known issues, each with an id that the test's xfail marker names, and rates each finding by the MTP's priorities:

| MTP priority | MTP meaning | Known-issue severity |
| --- | --- | --- |
| Blokkerend | the process stagnates, no workaround | Critical |
| Hoog | the process stagnates, a workaround exists | High |
| Midden | the process does not stagnate (disturbing) | Medium |
| Laag | cosmetic | Low, Info |

A finding with a workaround in place (mitigated) counts one priority lower. An issue can set its MTP priority itself
(`mtp:` in its header block) where the severity says otherwise. For each Hoog the report shows its next step and
whether a workaround exists.

The MTP's acceptance criteria for a release (no Blokkerend, at most 2 Hoog, at most 5 Midden open) are checked against
runs of the release candidate by `podiumd-tests release-criteria` ([README](../README.md#release-criteria)).

The severity states the impact and is never lowered to let a release pass. A decision to release with a Blokkerend or
Hoog finding open is recorded in the issue (`accepted:` with who, date, release and reason) and holds for that
release only; the report lists it as an accepted risk, so the release is a known risk, not a hidden one.
