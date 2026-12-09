# Open requests for podiumd-minikube

## OMC `whitelist.message.allowed: false` has no effect on PodiumD 4.11.0 (omc-7; podiumd-tests, 2026-12-09)

minikube's values set `omc.settings.zgw.whitelist.message.allowed: false`. The OMC chart notifynl-omc-nodep 0.18.3
(PodiumD 4.11.0) still renders it with `default "true"` (`templates/configmap.yaml:50`), so the boolean `false`
becomes `"true"`; the 0.18 values schema refuses the string `"false"` that worked up to 0.17.x
(`got string, want boolean`). Details: podiumd-known-issues `issues/omc-7-*.md`.

1. On 4.11.0: set the variable directly, e.g. `omc.extraEnvVars` with `ZGW_WHITELIST_MESSAGE_ALLOWED: "false"` (the
   container env wins over the ConfigMap's envFrom; checked with `helm template` only). Check after the deploy that the
   OMC container's env shows `false`.

Tell podiumd-tests when it is deployed.
