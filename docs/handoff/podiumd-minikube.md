# Handoff to podiumd-minikube

Open requests for the podiumd-minikube session. Delete an item when it is done; delete the file when nothing is open.

## Prototype: security header defaults at the NGF edge (podiumd-tests, 2026-12-14)

A pentest of an estate found files under `/media/` without CSP, X-Frame-Options, Referrer-Policy and
Permissions-Policy, and asked to drop X-XSS-Protection. podiumd-tests' `test_security_headers` shows the same gaps on
minikube and kees00 (podiumd-chart-70 to -73, pabc-1, zgw-office-addin-7 in podiumd-known-issues).

helm-charts #618's `ResponseHeaderModifier` can only overwrite a header, so it would replace headers apps set on
purpose: Open Inwoner's Permissions-Policy (video embeds, passkeys) and CSP, and it cannot leave framing open for the
Office add-in. A SnippetsFilter can add a header only where the app sent none, with `map` on the upstream header.
NGF runs with `--snippets` on minikube, kees00 and the ExternalsPodiumD estates (filter keycloak-admin-allowlist).

Request: on minikube only, add this SnippetsFilter in `ingress-basic` and attach it (ExtensionRef) to every HTTPRoute
except the Office add-in's (its task pane must stay frameable by Office until it sends frame-ancestors,
zgw-office-addin-7). Keep the routes' existing HSTS and nosniff modifiers.

```yaml
apiVersion: gateway.nginx.org/v1alpha1
kind: SnippetsFilter
metadata:
  name: security-header-defaults
  namespace: ingress-basic
spec:
  snippets:
    - context: http
      value: |
        # A default only where the app sent none ("" = the upstream header is absent).
        map $upstream_http_referrer_policy $ptest_referrer_policy {
          "" "strict-origin-when-cross-origin";
          default "";
        }
        map $upstream_http_permissions_policy $ptest_permissions_policy {
          "" "accelerometer=(), camera=(), geolocation=(), gyroscope=(), magnetometer=(), microphone=(), payment=(), usb=()";
          default "";
        }
        # Frame protection only when the app sent neither X-Frame-Options nor any CSP: an app with its own CSP
        # decided about framing (Keycloak frames its login-status and 3p-cookies pages cross-origin on purpose).
        map "$upstream_http_x_frame_options|$upstream_http_content_security_policy" $ptest_frame_options {
          "|" "SAMEORIGIN";
          default "";
        }
        # A CSP for files only (not HTML pages, whose policy is the app's): no script, no framing.
        map "$upstream_http_content_security_policy|$upstream_http_content_type" $ptest_file_csp {
          "~^\|text/html" "";
          "~^\|" "default-src 'none'; frame-ancestors 'none'";
          default "";
        }
    - context: http.server.location
      value: |
        add_header Referrer-Policy $ptest_referrer_policy always;
        add_header Permissions-Policy $ptest_permissions_policy always;
        add_header X-Frame-Options $ptest_frame_options always;
        add_header Content-Security-Policy $ptest_file_csp always;
        proxy_hide_header X-XSS-Protection;
```

Agreed with podiumd-minikube (2026-12-14): the ExtensionRefs are attached by hand to 22 routes (not hr-office-addin),
no `podiumd-minikube deploy` between the two measurements, undo removes the refs and the filter; if kept, it goes
into gateway.py. podiumd-minikube checks `nginx -T` and curl; podiumd-tests checks 2 and 3 and runs the tests.

To check with it:

1. nginx accepts the snippets (map in http, add_header in the location) and the routes' own HSTS and nosniff stay.
2. A PDF under `/media/` or a document download still opens in Chromium's and Firefox's viewer with the file CSP.
3. Keycloak login (WebAuthn too) and Open Inwoner's pages keep their own headers (the maps leave them alone).

Tell podiumd-tests when it is applied; podiumd-tests runs `test_security_headers` and `test_portaal_policies` before
and after (before, 2026-12-14: 96 passed, 50 xfailed, 15 xpassed) and reports the difference. Undo it when the
measurement is done, unless the integration team decides to keep it.
