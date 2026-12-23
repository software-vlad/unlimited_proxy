# Proxy source provenance — what works, what doesn't

Tested 2026-12-20 against `http://example.com` (plain HTTP only; free public proxies do **not** terminate TLS, so `https://` targets fail through all of them).

## Sources that produced working US/CA proxies

### geonode API — WORKS (the only one)
`https://proxylist.geonode.com/api/proxy-list?limit=500&page=N&sort_by=lastChecked&sort_type=desc&protocols=http,socks4,socks5`

- Pages 1–8 scraped (page 9 returned empty = source exhausted)
- 490 unique US/CA candidates → **69 working at ≤5 s**, **76 working at ≤8 s** (HTTP only)
- Fastest: `socks5://159.203.61.169:1080` (0.21 s @5s / 0.25 s @8s)
- Full verified lists saved to `/tmp/working_us_ca.json` (5 s) and `/tmp/working_us_ca_8s.json` (8 s)

## Sources that returned ZERO working US/CA proxies

### proxyscrape
- `https://api.proxyscrape.com/v3/free-proxy-list/get?request=displayproxies&country=US&proxy_format=ipport&format=text&timeout=5000` → 303 candidates, 0 working
- `https://api.proxyscrape.com/v4/free-proxy-list/get?request=display_proxies&country=US&proxy_format=protocolipport&format=text` → 273 candidates, 0 working

### GitHub raw lists
- `TheSpeedX/PROXY-List` (http/socks4/socks5) → ~7,662 candidates, 0 working
- `shiftytr/proxy-list` → 823 candidates, 0 working
- `clarketm/proxy-list` → 400 candidates, 0 working
- `roosterkid/openproxylist` HTTPS_RAW → 75 candidates, 0 working

### Web UI
- `free-proxy-list.net/us-proxy.html` → 638 listed, JS-rendered table; the 16 shown on the page did not produce any verified <5 s US proxies

## Bottom line
- Free public US/CA proxies <5 s **cap out around 60–90**; geonode is the only source that yielded any. Do not expect 100+ from free lists.
- All working proxies are **HTTP-only** (no HTTPS termination). Free public proxies cannot reach `https://` targets.
- Free proxies rot in minutes; for 100+ reliable proxies use paid/residential.

## Running unlim-proxy
- Entry point: `venv/bin/unlimproxy` → listens on `:7200`
- Health: `curl http://127.0.0.1:7200/healthz`
- Get a proxy: `curl "http://127.0.0.1:7200/v1/proxy?google_clean=true"`
- The pool continuously re-validates against Google; it does **not** need manual proxy feeding.
- Tests: `venv/bin/python -m pytest -q` (104 pass)
