# Open requests for podiumd-minikube

## Open Archiefbeheer 2.2.0 (helm-charts #794)

Seen on minikube 2026-12-02 (podiumd revision 12, helm-charts combined 011f7229). It makes no test fail.

1. Open Archiefbeheer 2.2.0 starts OpenTelemetry and warns "No OTEL_SERVICE_NAME environment variable set" (config
   Job, every `manage.py`). Set `OTEL_SERVICE_NAME` per workload (web, worker, beat), or `OTEL_SDK_DISABLED=true`,
   whichever ExternalsPodiumD will use.

## OMC letter without oplegbrief, as on ontw-dimp (Kees, 2026-12-03)

Set `omc.settings.notify.messageBoxLetter.withoutCoverLetter: true` (OMC env `BERICHTENBOX_BRIEF_ZONDER_OPLEGBRIEF`;
chart value new in podiumd 4.11.0, default `false`). ontw-dimp, where Dimpact runs its "Testplan Centraal Verzenden",
has it `true`; ontw-icat and kees00 leave the default. With it OMC's letter fallback sends the bericht's bijlage as the
letter, without oplegbrief and without BRP, so `test_berichtenbox_failure_falls_back_to_a_letter` (testplan T08b-T10)
runs on minikube instead of skipping.
