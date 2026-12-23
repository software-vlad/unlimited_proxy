"""
hot_proxy_cycle.py — round-robin cycler over unlim-proxy (:7200) + auth keys.

Every request draws the NEXT hot proxy AND the NEXT auth key in strict
round-robin order (used items go to the back of their queue). So each
request uses a fresh proxy + fresh key pair, cycled evenly, never random.

Use it for any arbitrary request — LLM OpenAI-completions, web fetches, etc.

Auth keys file: one key per line, blank lines and surrounding whitespace
are ignored.  Lines starting with `#` are treated as comments.

Supported header styles (auto-detected from the key):
  - ``sk-...``              ->  Authorization: Bearer <key>
  - anything else           ->  X-API-Key: <key>

You can force a style by prefixing the line with ``bearer:`` or ``apikey:``.
"""

from __future__ import annotations

import json
import threading
from collections import deque
from pathlib import Path
from urllib import request as urlrequest

import httpx


class _Cycler:
    """Generic strict round-robin queue: pop front, push back."""

    def __init__(self, items: list[str]) -> None:
        self._items = deque(items)
        self._lock = threading.Lock()

    def next(self) -> str | None:
        with self._lock:
            if not self._items:
                return None
            item = self._items.popleft()
            self._items.append(item)
            return item

    def size(self) -> int:
        with self._lock:
            return len(self._items)


def _load_keys(path: str | Path) -> list[str]:
    """Read one auth key per line from a .txt file."""
    out: list[str] = []
    text = Path(path).read_text(encoding="utf-8")
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        # allow inline style override: bearer:sk-...  or  apikey:abc123
        if line.startswith("bearer:"):
            out.append(("bearer", line[len("bearer:"):].strip()))
        elif line.startswith("apikey:"):
            out.append(("apikey", line[len("apikey:"):].strip()))
        else:
            key = line
            style = "bearer" if key.startswith("sk-") else "apikey"
            out.append((style, key))
    return out


class HotProxyCycler:
    """Round-robin over unlim-proxy's google-clean pool + auth keys.

    Parameters
    ----------
    base_url : str
        unlim-proxy API base (default http://127.0.0.1:7200).
    keys_file : str | Path | None
        Path to a .txt file with one auth key per line.  If omitted, no
        Authorization header is sent.
    """

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:7200",
        keys_file: str | Path | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._proxies = _Cycler(self._fetch_proxies())
        self._keys = _Cycler(_load_keys(keys_file)) if keys_file else None
        self._lock = threading.Lock()

    # ── fetching ──────────────────────────────────────────────────────

    def _fetch_proxies(self) -> list[str]:
        """Return google-clean proxy URLs from the API, best-score first."""
        url = f"{self.base_url}/v1/proxies?google_clean=true&limit=500"
        with urlrequest.urlopen(url, timeout=10) as resp:
            data = json.loads(resp.read().decode())
        return [p["proxy"] for p in data.get("proxies", [])]

    def _next_proxy(self) -> str:
        with self._lock:
            proxy = self._proxies.next()
            if proxy is None:
                proxy = self._proxies.next()  # refresh inside _Cycler? (empty)
            return proxy  # type: ignore[return-value]

    def _next_key(self) -> tuple[str, str] | None:
        """Return (style, key) or None if no keys file configured."""
        if self._keys is None:
            return None
        with self._lock:
            return self._keys.next()

    # ── header building ───────────────────────────────────────────────

    def _auth_header(self, style: str, key: str) -> dict[str, str]:
        if style == "bearer":
            return {"Authorization": f"Bearer {key}"}
        return {"X-API-Key": key}

    # ── request helpers ───────────────────────────────────────────────

    def _next_pair(self) -> tuple[str, dict[str, str] | None]:
        """Return (proxy_url, headers) for the next request."""
        proxy = self._next_proxy()
        headers: dict[str, str] | None = None
        key_pair = self._next_key()
        if key_pair is not None:
            style, key = key_pair
            headers = self._auth_header(style, key)
        return proxy, headers

    def get(
        self,
        url: str,
        *,
        timeout: float = 15.0,
        max_retries: int = 3,
        extra_headers: dict | None = None,
    ) -> httpx.Response:
        """GET `url` through the next hot proxy + next auth key."""
        last_err: Exception | None = None
        for _ in range(max_retries):
            proxy, headers = self._next_pair()
            if proxy is None:
                raise RuntimeError(
                    "unlim-proxy pool is empty — no hot proxies available"
                )
            if extra_headers:
                headers = {**(headers or {}), **extra_headers}
            try:
                return httpx.get(
                    url,
                    proxy=proxy,
                    headers=headers,
                    timeout=timeout,
                    follow_redirects=True,
                )
            except Exception as exc:  # dead/slow proxy — rotate and retry
                last_err = exc
                continue
        raise RuntimeError(
            f"all {max_retries} hot proxies failed; last error: {last_err}"
        )

    def post_json(
        self,
        url: str,
        payload: dict,
        *,
        timeout: float = 60.0,
        max_retries: int = 3,
        extra_headers: dict | None = None,
    ) -> httpx.Response:
        """POST JSON through the next hot proxy + next auth key."""
        last_err: Exception | None = None
        hdrs = {"Content-Type": "application/json", **(extra_headers or {})}
        for _ in range(max_retries):
            proxy, auth_headers = self._next_pair()
            if proxy is None:
                raise RuntimeError(
                    "unlim-proxy pool is empty — no hot proxies available"
                )
            if auth_headers:
                hdrs = {**hdrs, **auth_headers}
            try:
                return httpx.post(
                    url,
                    json=payload,
                    proxy=proxy,
                    headers=hdrs,
                    timeout=timeout,
                    follow_redirects=True,
                )
            except Exception as exc:
                last_err = exc
                continue
        raise RuntimeError(
            f"all {max_retries} hot proxies failed; last error: {last_err}"
        )

    # ── inspection ────────────────────────────────────────────────────

    def proxy_size(self) -> int:
        return self._proxies.size()

    def key_size(self) -> int | None:
        return self._keys.size() if self._keys is not None else None


# ── quick self-test ──────────────────────────────────────────────────

if __name__ == "__main__":
    import time

    cycler = HotProxyCycler()
    print(f"hot proxies in queue: {cycler.proxy_size()}")

    # Test: hit a random URL through the cycling proxy pool
    test_url = "https://example.com"
    t0 = time.monotonic()
    try:
        resp = cycler.get(test_url, timeout=10)
        dt = time.monotonic() - t0
        print(f"GET {test_url} -> HTTP {resp.status_code} in {dt:.2f}s")
    except Exception as exc:
        print(f"GET failed: {exc}")

    # Test: strict round-robin — draw N+1 should equal draw 1
    print()
    print("round-robin order (draw N+1 == draw 1 means strict cycle):")
    n = cycler.proxy_size()
    seen = [cycler._next_proxy() for _ in range(n)]
    for i, p in enumerate(seen, 1):
        print(f"  draw {i}: {p}")
    wrap = cycler._next_proxy()
    print(f"  draw {n+1}: {wrap}")
    assert wrap == seen[0], "round-robin broken!"
    assert len(set(seen)) == n, "proxy repeated before full cycle!"
    print()
    print("OK — strict round-robin confirmed.")
