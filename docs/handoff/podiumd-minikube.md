# Open requests for podiumd-minikube

## Plain http and the Server header on minikube's edge (2026-12-16)

The smoke tests `test_plain_http_goes_to_https` and `test_headers_name_no_versions` in
`tests/smoke/test_web_security.py` fail on every public host of minikube; both come from the edge (`ingress-basic/waf`),
not from the apps:

1. Plain http on port 80 serves the app itself (`GET http://openinwoner.local/` answers 200 with the session cookie).
   Wanted: a 301 or 308 to the same URL over https, without a cookie; or no listener on port 80.
2. Every response carries `Server: nginx/1.30.6`. Wanted: no version (`server_tokens off`).

Check first how ExternalsPodiumD's edge answers both (read-only, over the VPN), and copy that; the tests accept either
form of item 1.
